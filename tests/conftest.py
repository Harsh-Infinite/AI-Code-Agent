"""Shared fixtures. Tests never touch the network or the user's real data directory."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("API_KEY", "test-key")

# tiktoken downloads its vocabulary on first use; keep tests offline and fast.
import tiktoken  # noqa: E402


class _WordEncoding:
    def encode(self, text: str) -> list[str]:
        return text.split()


tiktoken.encoding_for_model = lambda model: _WordEncoding()
tiktoken.get_encoding = lambda name: _WordEncoding()


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Point persistence and memory at a temp folder instead of ~/.local/share."""
    data = tmp_path / "data"
    import agent.persistence as persistence
    import agent.session as session
    import config.loader as loader

    for module in (loader, persistence, session):
        monkeypatch.setattr(module, "get_data_dir", lambda: data)
    return data


@pytest.fixture
def workdir(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    return d


@pytest.fixture
def config(workdir):
    from config.config import ApprovalPolicy, Config

    return Config(cwd=workdir, approval=ApprovalPolicy.AUTO)


# ---------- fake OpenAI streaming objects ----------

def chunk(content=None, tool_calls=None, finish=None, usage=None):
    delta = NS(content=content, tool_calls=tool_calls)
    return NS(choices=[NS(delta=delta, finish_reason=finish)], usage=usage)


def tc_delta(index, id=None, name=None, args=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=args))


def usage(prompt=10, completion=5, details=None):
    return NS(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
        prompt_tokens_details=details,
    )


class FakeStream:
    """Async-iterable stand-in for an OpenAI stream; can fail after N chunks."""

    def __init__(self, chunks, fail_after=None, error=None):
        self.chunks, self.fail_after, self.error = chunks, fail_after, error

    def __aiter__(self):
        async def gen():
            for i, c in enumerate(self.chunks):
                if self.fail_after is not None and i == self.fail_after:
                    raise self.error
                yield c

        return gen()


def fake_openai(create):
    return NS(chat=NS(completions=NS(create=create)))


@pytest.fixture
def helpers():
    return NS(chunk=chunk, tc_delta=tc_delta, usage=usage, FakeStream=FakeStream, fake_openai=fake_openai)


@pytest.fixture
def scripted_llm():
    """Build a fake Session.client.chat_completion from scripted turns.

    Each turn is a list of StreamEvents; the last turn repeats if the agent keeps
    going. Records the messages sent on every call in `.calls`.
    """
    from client.response import StreamEvent, StreamEventType, TextDelta, TokenUsage, ToolCall

    def build(turns, usage=None):
        calls = []

        async def chat_completion(messages, tools=None, stream=True):
            calls.append([dict(m) for m in messages])
            idx = min(len(calls) - 1, len(turns) - 1)
            for ev in turns[idx]:
                yield ev
            yield StreamEvent(type=StreamEventType.MESSAGE_COMPLETE, usage=usage)

        chat_completion.calls = calls
        return chat_completion

    build.text = lambda t: StreamEvent(type=StreamEventType.TEXT_DELTA, text_delta=TextDelta(t))
    build.tool = lambda cid, name, args: StreamEvent(
        type=StreamEventType.TOOL_CALL_COMPLETE,
        tool_call=ToolCall(call_id=cid, name=name, arguments=args),
    )
    build.usage = lambda total: TokenUsage(total_tokens=total)
    return build
