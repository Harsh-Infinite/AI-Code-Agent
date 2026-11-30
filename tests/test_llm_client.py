import httpx
import pytest
from openai import APIConnectionError, BadRequestError, InternalServerError, RateLimitError
from types import SimpleNamespace as NS

from client.llm_client import LLMClient
from client.response import StreamEventType

REQ = httpx.Request("POST", "https://example.test/v1/chat/completions")


def http_error(cls, status):
    return cls("boom", response=httpx.Response(status, request=REQ), body=None)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr("client.llm_client.asyncio.sleep", instant)


async def collect(gen):
    return [e async for e in gen]


async def test_tool_call_arguments_split_across_chunks_are_reassembled(config, helpers):
    h = helpers
    chunks = [
        h.chunk(tool_calls=[h.tc_delta(0, id="call_1", name="read_file", args='{"pa')]),
        h.chunk(tool_calls=[h.tc_delta(0, args='th": "main')]),
        h.chunk(tool_calls=[h.tc_delta(0, args='.py"}')], finish="tool_calls"),
    ]

    async def create(**kw):
        return h.FakeStream(chunks)

    events = await collect(LLMClient(config)._stream_response(h.fake_openai(create), {}))
    calls = [e.tool_call for e in events if e.type == StreamEventType.TOOL_CALL_COMPLETE]
    assert len(calls) == 1
    assert (calls[0].call_id, calls[0].name) == ("call_1", "read_file")
    assert calls[0].arguments == {"path": "main.py"}


async def test_two_parallel_tool_calls_interleaved(config, helpers):
    h = helpers
    chunks = [
        h.chunk(tool_calls=[h.tc_delta(0, id="a", name="read_file", args='{"path":')]),
        h.chunk(tool_calls=[h.tc_delta(1, id="b", name="list_dir", args='{"path":')]),
        h.chunk(tool_calls=[h.tc_delta(0, args=' "x.py"}'), h.tc_delta(1, args=' "."}')]),
    ]

    async def create(**kw):
        return h.FakeStream(chunks)

    events = await collect(LLMClient(config)._stream_response(h.fake_openai(create), {}))
    calls = [e.tool_call for e in events if e.tool_call]
    assert [c.call_id for c in calls] == ["a", "b"]
    assert calls[0].arguments == {"path": "x.py"} and calls[1].arguments == {"path": "."}


async def test_text_deltas_and_usage_without_prompt_details(config, helpers):
    h = helpers
    chunks = [h.chunk(content="Hel"), h.chunk(content="lo", finish="stop", usage=h.usage(details=None))]

    async def create(**kw):
        return h.FakeStream(chunks)

    events = await collect(LLMClient(config)._stream_response(h.fake_openai(create), {}))
    text = "".join(e.text_delta.content for e in events if e.type == StreamEventType.TEXT_DELTA)
    done = events[-1]
    assert text == "Hello"
    assert done.type == StreamEventType.MESSAGE_COMPLETE
    assert done.usage.total_tokens == 15 and done.usage.cached_tokens == 0


async def test_request_includes_usage_option_temperature_and_tools(config, helpers):
    h = helpers
    seen = {}

    async def create(**kw):
        seen.update(kw)
        return h.FakeStream([h.chunk(content="x", finish="stop")])

    client = LLMClient(config)
    client._client = h.fake_openai(create)
    tools = [{"name": "t", "description": "d", "parameters": {"type": "object", "properties": {}}}]
    await collect(client.chat_completion([{"role": "user", "content": "hi"}], tools=tools))
    assert seen["stream_options"] == {"include_usage": True}
    assert seen["temperature"] == config.temperature
    assert seen["tools"][0]["function"]["name"] == "t"
    assert seen["tool_choice"] == "auto"


async def test_non_streaming_response_keeps_tool_calls(config, helpers):
    message = NS(
        content=None,
        tool_calls=[NS(id="c9", function=NS(name="grep", arguments='{"pattern": "x"}'))],
    )
    response = NS(choices=[NS(message=message, finish_reason="tool_calls")], usage=None)

    async def create(**kw):
        return response

    client = LLMClient(config)
    client._client = helpers.fake_openai(create)
    events = await collect(client.chat_completion([{"role": "user", "content": "hi"}], stream=False))
    calls = [e.tool_call for e in events if e.type == StreamEventType.TOOL_CALL_COMPLETE]
    assert calls and calls[0].arguments == {"pattern": "x"}
    assert events[-1].type == StreamEventType.MESSAGE_COMPLETE


@pytest.mark.parametrize(
    "error",
    [http_error(RateLimitError, 429), http_error(InternalServerError, 503), APIConnectionError(request=REQ)],
    ids=["429", "503", "connection"],
)
async def test_transient_errors_are_retried_then_succeed(config, helpers, error):
    h = helpers
    attempts = {"n": 0}

    async def create(**kw):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise error
        return h.FakeStream([h.chunk(content="ok", finish="stop")])

    client = LLMClient(config)
    client._client = h.fake_openai(create)
    events = await collect(client.chat_completion([{"role": "user", "content": "hi"}]))
    assert attempts["n"] == 3
    assert not any(e.type == StreamEventType.ERROR for e in events)


async def test_gives_up_after_max_retries(config, helpers):
    attempts = {"n": 0}

    async def create(**kw):
        attempts["n"] += 1
        raise http_error(RateLimitError, 429)

    client = LLMClient(config)
    client._client = helpers.fake_openai(create)
    events = await collect(client.chat_completion([{"role": "user", "content": "hi"}]))
    assert attempts["n"] == client._max_retries + 1
    assert events[-1].type == StreamEventType.ERROR and "Rate limit" in events[-1].error


async def test_no_retry_after_partial_output_to_avoid_duplicate_text(config, helpers):
    h = helpers
    attempts = {"n": 0}

    async def create(**kw):
        attempts["n"] += 1
        return h.FakeStream(
            [h.chunk(content="partial "), h.chunk(content="never")],
            fail_after=1,
            error=APIConnectionError(request=REQ),
        )

    client = LLMClient(config)
    client._client = h.fake_openai(create)
    events = await collect(client.chat_completion([{"role": "user", "content": "hi"}]))
    texts = [e.text_delta.content for e in events if e.type == StreamEventType.TEXT_DELTA]
    assert attempts["n"] == 1
    assert texts == ["partial "]
    assert events[-1].type == StreamEventType.ERROR


async def test_client_errors_are_not_retried(config, helpers):
    attempts = {"n": 0}

    async def create(**kw):
        attempts["n"] += 1
        raise http_error(BadRequestError, 400)

    client = LLMClient(config)
    client._client = helpers.fake_openai(create)
    events = await collect(client.chat_completion([{"role": "user", "content": "hi"}]))
    assert attempts["n"] == 1 and events[-1].type == StreamEventType.ERROR


def test_backoff_has_jitter_and_cap():
    for attempt in range(10):
        assert 0 <= LLMClient._backoff_delay(attempt) <= min(30.0, 2**attempt)


def test_no_hardcoded_api_keys_in_source():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for path in root.rglob("*.py"):
        if "tests" in path.parts or ".venv" in path.parts:
            continue
        assert "sk-or-v1-" not in path.read_text(encoding="utf-8"), path
