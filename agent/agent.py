from __future__ import annotations

import asyncio
import json
from typing import AsyncGenerator, Callable

from agent.events import AgentEvent, AgentEventType
from agent.session import Session
from client.response import StreamEventType, TokenUsage, ToolCall, ToolResultMessage
from config.config import Config
from prompts.system import create_loop_breaker_prompt
from tools.base import ToolConfirmation, ToolKind, ToolResult


class Agent:
    def __init__(
        self,
        config: Config,
        confirmation_callback: Callable[[ToolConfirmation], bool] | None = None,
    ):
        self.config = config
        self.session: Session | None = Session(self.config)
        self.session.approval_manager.confirmation_callback = confirmation_callback

    async def run(self, message: str):
        await self.session.hook_system.trigger_before_agent(message)
        yield AgentEvent.agent_start(message)
        self.session.context_manager.add_user_message(message)

        final_response: str | None = None

        async for event in self._agentic_loop():
            yield event

            if event.type == AgentEventType.TEXT_COMPLETE:
                final_response = event.data.get("content")

        await self.session.hook_system.trigger_after_agent(message, final_response)
        self._auto_save()
        yield AgentEvent.agent_end(final_response)

    def _auto_save(self) -> None:
        """Persist the session after every run so a crash or Ctrl-C loses at most one run."""
        if not self.config.auto_save:
            return
        try:
            from agent.persistence import PersistenceManager

            PersistenceManager().save_session(self.session.to_snapshot())
        except Exception:
            pass  # saving is best effort; never break the conversation over it

    async def _maybe_compact(self) -> None:
        cm = self.session.context_manager
        if not cm.needs_compression():
            return
        summary, usage = await self.session.chat_compactor.compress(cm)
        if not summary:
            return
        cm.replace_with_summary(summary)
        cm.add_usage(usage)
        # The last reported usage described the old, long history. Replace it with a
        # local estimate so needs_compression() does not fire again on the next turn.
        cm.set_latest_usage(TokenUsage(total_tokens=cm.estimated_tokens()))

    def _is_read_only(self, tool_call: ToolCall) -> bool:
        tool = self.session.tool_registry.get(tool_call.name)
        return tool is not None and tool.kind == ToolKind.READ

    def _batches(self, tool_calls: list[ToolCall]) -> list[list[ToolCall]]:
        """Group consecutive read-only calls so they can run concurrently.

        Anything that may change state (writes, shell, MCP, memory) runs alone, in
        order, so a read that follows a write still sees the write's result.
        """
        if not self.config.parallel_tool_calls:
            return [[tc] for tc in tool_calls]
        batches: list[list[ToolCall]] = []
        for tc in tool_calls:
            if self._is_read_only(tc) and batches and self._is_read_only(batches[-1][0]):
                batches[-1].append(tc)
            else:
                batches.append([tc])
        return batches

    async def _invoke(self, tool_call: ToolCall) -> ToolResult:
        return await self.session.tool_registry.invoke(
            tool_call.name,
            tool_call.arguments,
            self.config.cwd,
            self.session.hook_system,
            self.session.approval_manager,
        )

    async def _agentic_loop(self) -> AsyncGenerator[AgentEvent, None]:
        max_turns = self.config.max_turns

        for _ in range(max_turns):
            self.session.increment_turn()
            response_text = ""

            await self._maybe_compact()

            tool_schemas = self.session.tool_registry.get_schemas()
            tool_calls: list[ToolCall] = []
            usage: TokenUsage | None = None

            async for event in self.session.client.chat_completion(
                self.session.context_manager.get_messages(),
                tools=tool_schemas if tool_schemas else None,
            ):
                if event.type == StreamEventType.TEXT_DELTA:
                    if event.text_delta:
                        content = event.text_delta.content
                        response_text += content
                        yield AgentEvent.text_delta(content)
                elif event.type == StreamEventType.TOOL_CALL_COMPLETE:
                    if event.tool_call:
                        tool_calls.append(event.tool_call)
                elif event.type == StreamEventType.ERROR:
                    yield AgentEvent.agent_error(
                        event.error or "Unknown error occurred.",
                    )
                elif event.type == StreamEventType.MESSAGE_COMPLETE:
                    usage = event.usage

            self.session.context_manager.add_assistant_message(
                response_text or None,
                (
                    [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                # Must be JSON: str(dict) produced Python repr ('single quotes'),
                                # which strict providers reject on the next request.
                                "arguments": json.dumps(tc.arguments),
                            },
                        }
                        for tc in tool_calls
                    ]
                    if tool_calls
                    else None
                ),
            )
            if response_text:
                yield AgentEvent.text_complete(response_text)
                self.session.loop_detector.record_action("response", text=response_text)

            if usage:
                self.session.context_manager.set_latest_usage(usage)
                self.session.context_manager.add_usage(usage)

            if not tool_calls:
                self.session.context_manager.prune_tool_outputs()
                return

            tool_call_results: list[ToolResultMessage] = []

            for batch in self._batches(tool_calls):
                for tool_call in batch:
                    yield AgentEvent.tool_call_start(
                        tool_call.call_id, tool_call.name, tool_call.arguments
                    )
                    self.session.loop_detector.record_action(
                        "tool_call", tool_name=tool_call.name, args=tool_call.arguments
                    )

                if len(batch) == 1:
                    results = [await self._invoke(batch[0])]
                else:
                    results = await asyncio.gather(*(self._invoke(tc) for tc in batch))

                for tool_call, result in zip(batch, results):
                    yield AgentEvent.tool_call_complete(tool_call.call_id, tool_call.name, result)
                    tool_call_results.append(
                        ToolResultMessage(
                            tool_call_id=tool_call.call_id,
                            content=result.to_model_output(),
                            is_error=not result.success,
                        )
                    )

            for tool_result in tool_call_results:
                self.session.context_manager.add_tool_result(
                    tool_result.tool_call_id,
                    tool_result.content,
                )

            loop_detection_error = self.session.loop_detector.check_for_loop()
            if loop_detection_error:
                loop_prompt = create_loop_breaker_prompt(loop_detection_error)
                self.session.context_manager.add_user_message(loop_prompt, from_user=False)

            self.session.context_manager.prune_tool_outputs()
        yield AgentEvent.agent_error(f"Maximum turns ({max_turns}) reached")

    async def __aenter__(self) -> Agent:
        await self.session.initialize()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self.session and self.session.client and self.session.mcp_manager:
            await self.session.client.close()
            await self.session.mcp_manager.shutdown()
            self.session = None
