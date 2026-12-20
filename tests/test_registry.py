from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel

from tools.base import Tool, ToolResult
from tools.registry import ToolRegistry, create_default_registry


class NoParams(BaseModel):
    pass


class CountParams(BaseModel):
    n: int


class FlakyTool(Tool):
    """Fails transiently `failures` times, then succeeds."""

    name = "flaky"
    schema = NoParams
    retryable = True

    def __init__(self, config, failures: int) -> None:
        super().__init__(config)
        self.failures = failures
        self.calls = 0

    async def execute(self, invocation):
        self.calls += 1
        if self.calls <= self.failures:
            return ToolResult.transient_error("503 Service Unavailable")
        return ToolResult.success_result("done")


class PermanentErrorTool(FlakyTool):
    name = "permanent"

    async def execute(self, invocation):
        self.calls += 1
        return ToolResult.error_result("404 Not Found")


class NotRetryableTool(FlakyTool):
    name = "not_retryable"
    retryable = False


class CrashingTool(Tool):
    name = "crash"
    schema = NoParams

    async def execute(self, invocation):
        raise RuntimeError("boom")


class SlowTool(Tool):
    name = "slow"
    schema = NoParams

    async def execute(self, invocation):
        await asyncio.sleep(5)
        return ToolResult.success_result("too late")


class TypedTool(Tool):
    name = "typed"
    schema = CountParams

    async def execute(self, invocation):
        return ToolResult.success_result(str(invocation.params["n"] * 2))


async def run(registry, name, hooks, tmp_path, params=None):
    return await registry.invoke(name, params or {}, tmp_path, hooks)


@pytest.mark.asyncio
async def test_transient_failures_are_retried_until_success(config, hooks, tmp_path):
    registry = ToolRegistry(config)
    tool = FlakyTool(config, failures=2)
    registry.register(tool)

    result = await run(registry, "flaky", hooks, tmp_path)

    assert result.success
    assert tool.calls == 3
    assert result.metadata["attempts"] == 3


@pytest.mark.asyncio
async def test_retries_stop_at_max_retries(config, hooks, tmp_path):
    config.tool_execution.max_retries = 2
    registry = ToolRegistry(config)
    tool = FlakyTool(config, failures=10)
    registry.register(tool)

    result = await run(registry, "flaky", hooks, tmp_path)

    assert not result.success
    assert tool.calls == 3  # 1 attempt + 2 retries
    assert result.is_transient


@pytest.mark.asyncio
async def test_permanent_errors_are_not_retried(config, hooks, tmp_path):
    registry = ToolRegistry(config)
    tool = PermanentErrorTool(config, failures=0)
    registry.register(tool)

    result = await run(registry, "permanent", hooks, tmp_path)

    assert not result.success
    assert tool.calls == 1


@pytest.mark.asyncio
async def test_non_retryable_tools_run_once(config, hooks, tmp_path):
    registry = ToolRegistry(config)
    tool = NotRetryableTool(config, failures=1)
    registry.register(tool)

    result = await run(registry, "not_retryable", hooks, tmp_path)

    assert not result.success
    assert tool.calls == 1


@pytest.mark.asyncio
async def test_exception_becomes_error_result_and_never_raises(config, hooks, tmp_path):
    registry = ToolRegistry(config)
    registry.register(CrashingTool(config))

    result = await run(registry, "crash", hooks, tmp_path)

    assert not result.success
    assert "boom" in result.error
    assert result.metadata["tool_name"] == "crash"
    assert hooks.after == [("crash", False)]


@pytest.mark.asyncio
async def test_timeout_is_enforced(config, hooks, tmp_path):
    config.tool_execution.timeout_sec = 0.05
    registry = ToolRegistry(config)
    registry.register(SlowTool(config))

    result = await run(registry, "slow", hooks, tmp_path)

    assert not result.success
    assert "timed out" in result.error


@pytest.mark.asyncio
async def test_unknown_tool(config, hooks, tmp_path):
    result = await run(ToolRegistry(config), "nope", hooks, tmp_path)
    assert not result.success
    assert "Unknown tool" in result.error


@pytest.mark.asyncio
async def test_schema_validation_blocks_bad_params(config, hooks, tmp_path):
    registry = ToolRegistry(config)
    registry.register(TypedTool(config))

    bad = await run(registry, "typed", hooks, tmp_path, {"n": "not a number"})
    good = await run(registry, "typed", hooks, tmp_path, {"n": 21})

    assert not bad.success and "Parameter 'n'" in bad.error
    assert hooks.before == ["typed"]  # validation failure never reaches the tool
    assert good.success and good.output == "42"


def test_allowed_tools_filter(config):
    config.allowed_tools = ["read_file", "grep"]
    registry = create_default_registry(config)
    assert sorted(t.name for t in registry.get_tools()) == ["grep", "read_file"]


def test_every_builtin_tool_exports_an_openai_schema(config):
    for schema in create_default_registry(config).get_schemas():
        assert schema["name"]
        assert schema["parameters"]["type"] == "object"
