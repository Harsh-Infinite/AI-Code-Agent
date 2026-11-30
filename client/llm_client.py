import asyncio
import random
from typing import Any, AsyncGenerator

from openai import (
    APIConnectionError,
    APIError,
    AsyncOpenAI,
    InternalServerError,
    RateLimitError,
)

from client.response import (
    StreamEvent,
    StreamEventType,
    TextDelta,
    TokenUsage,
    ToolCall,
    ToolCallDelta,
    parse_tool_call_arguments,
)
from config.config import Config

RETRYABLE_ERRORS = (RateLimitError, APIConnectionError, InternalServerError)


def _usage_from(raw: Any) -> TokenUsage | None:
    """Convert an OpenAI usage object; some providers omit prompt_tokens_details."""
    if not raw:
        return None
    details = getattr(raw, "prompt_tokens_details", None)
    return TokenUsage(
        prompt_tokens=raw.prompt_tokens or 0,
        completion_tokens=raw.completion_tokens or 0,
        total_tokens=raw.total_tokens or 0,
        cached_tokens=getattr(details, "cached_tokens", 0) or 0,
    )


class LLMClient:
    def __init__(self, config: Config) -> None:
        self._client: AsyncOpenAI | None = None
        self._max_retries: int = 3
        self.config = config

    def get_client(self) -> AsyncOpenAI:
        if self._client is None:
            self._client = AsyncOpenAI(
                api_key=self.config.api_key,
                base_url=self.config.base_url,
            )
        return self._client

    async def close(self) -> None:
        if self._client:
            await self._client.close()
            self._client = None

    def _build_tools(self, tools: list[dict[str, Any]]):
        return [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool.get(
                        "parameters",
                        {"type": "object", "properties": {}},
                    ),
                },
            }
            for tool in tools
        ]

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        stream: bool = True,
    ) -> AsyncGenerator[StreamEvent, None]:
        client = self.get_client()

        kwargs: dict[str, Any] = {
            "model": self.config.model_name,
            "messages": messages,
            "stream": stream,
            "temperature": self.config.temperature,
        }
        if stream:
            # Without this, OpenAI sends no usage while streaming, and context
            # compaction (which relies on token usage) never triggers.
            kwargs["stream_options"] = {"include_usage": True}
        if tools:
            kwargs["tools"] = self._build_tools(tools)
            kwargs["tool_choice"] = "auto"

        for attempt in range(self._max_retries + 1):
            emitted = False  # once output reached the caller, a retry would duplicate it
            try:
                if stream:
                    async for event in self._stream_response(client, kwargs):
                        emitted = True
                        yield event
                else:
                    for event in await self._non_stream_response(client, kwargs):
                        yield event
                return
            except RETRYABLE_ERRORS as e:
                if emitted or attempt >= self._max_retries:
                    yield StreamEvent(
                        type=StreamEventType.ERROR,
                        error=f"{self._describe(e)} (after {attempt + 1} attempt(s)): {e}",
                    )
                    return
                await asyncio.sleep(self._backoff_delay(attempt))
            except APIError as e:  # 4xx and other non-retryable errors
                yield StreamEvent(type=StreamEventType.ERROR, error=f"API error: {e}")
                return

    @staticmethod
    def _backoff_delay(attempt: int, base: float = 1.0, cap: float = 30.0) -> float:
        """Exponential backoff with full jitter: random in [0, min(cap, base * 2^attempt)]."""
        return random.uniform(0, min(cap, base * (2**attempt)))

    @staticmethod
    def _describe(error: Exception) -> str:
        if isinstance(error, RateLimitError):
            return "Rate limit exceeded"
        if isinstance(error, APIConnectionError):
            return "Connection error"
        return "Server error"

    async def _stream_response(
        self,
        client: AsyncOpenAI,
        kwargs: dict[str, Any],
    ) -> AsyncGenerator[StreamEvent, None]:
        response = await client.chat.completions.create(**kwargs)

        finish_reason: str | None = None
        usage: TokenUsage | None = None
        tool_calls: dict[int, dict[str, Any]] = {}

        async for chunk in response:
            if getattr(chunk, "usage", None):
                usage = _usage_from(chunk.usage)

            if not chunk.choices:
                continue

            choice = chunk.choices[0]
            delta = choice.delta

            if choice.finish_reason:
                finish_reason = choice.finish_reason

            if delta.content:
                yield StreamEvent(
                    type=StreamEventType.TEXT_DELTA,
                    text_delta=TextDelta(delta.content),
                )

            # Tool calls arrive as fragments keyed by index: the first fragment
            # usually carries id + name, later ones append to the JSON arguments.
            for tc_delta in delta.tool_calls or []:
                idx = tc_delta.index
                entry = tool_calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                fn = tc_delta.function

                if tc_delta.id and not entry["id"]:
                    entry["id"] = tc_delta.id

                if fn and fn.name and not entry["name"]:
                    entry["name"] = fn.name
                    yield StreamEvent(
                        type=StreamEventType.TOOL_CALL_START,
                        tool_call_delta=ToolCallDelta(call_id=entry["id"], name=fn.name),
                    )

                if fn and fn.arguments:
                    entry["arguments"] += fn.arguments
                    yield StreamEvent(
                        type=StreamEventType.TOOL_CALL_DELTA,
                        tool_call_delta=ToolCallDelta(
                            call_id=entry["id"],
                            name=entry["name"],
                            arguments_delta=fn.arguments,
                        ),
                    )

        for idx in sorted(tool_calls):
            tc = tool_calls[idx]
            yield StreamEvent(
                type=StreamEventType.TOOL_CALL_COMPLETE,
                tool_call=ToolCall(
                    call_id=tc["id"],
                    name=tc["name"],
                    arguments=parse_tool_call_arguments(tc["arguments"]),
                ),
            )

        yield StreamEvent(
            type=StreamEventType.MESSAGE_COMPLETE,
            finish_reason=finish_reason,
            usage=usage,
        )

    async def _non_stream_response(
        self,
        client: AsyncOpenAI,
        kwargs: dict[str, Any],
    ) -> list[StreamEvent]:
        response = await client.chat.completions.create(**kwargs)
        choice = response.choices[0]
        message = choice.message

        events: list[StreamEvent] = []
        if message.content:
            events.append(
                StreamEvent(type=StreamEventType.TEXT_DELTA, text_delta=TextDelta(message.content))
            )

        # Tool calls used to be parsed and then dropped in non-streaming mode.
        for tc in message.tool_calls or []:
            events.append(
                StreamEvent(
                    type=StreamEventType.TOOL_CALL_COMPLETE,
                    tool_call=ToolCall(
                        call_id=tc.id,
                        name=tc.function.name,
                        arguments=parse_tool_call_arguments(tc.function.arguments),
                    ),
                )
            )

        events.append(
            StreamEvent(
                type=StreamEventType.MESSAGE_COMPLETE,
                text_delta=TextDelta(message.content) if message.content else None,
                finish_reason=choice.finish_reason,
                usage=_usage_from(response.usage),
            )
        )
        return events
