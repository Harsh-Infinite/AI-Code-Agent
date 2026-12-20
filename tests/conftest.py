from __future__ import annotations

from pathlib import Path

import pytest

from config.config import Config
from tools.base import ToolInvocation


class RecordingHooks:
    """Stand-in for HookSystem that records calls instead of running scripts."""

    def __init__(self) -> None:
        self.before: list[str] = []
        self.after: list[tuple[str, bool]] = []

    async def trigger_before_tool(self, name, params) -> None:
        self.before.append(name)

    async def trigger_after_tool(self, name, params, result) -> None:
        self.after.append((name, result.success))


@pytest.fixture
def config(tmp_path: Path) -> Config:
    cfg = Config(cwd=tmp_path)
    cfg.tool_execution.backoff_base_sec = 0.001  # keep retry tests fast
    cfg.tool_execution.backoff_max_sec = 0.002
    return cfg


@pytest.fixture
def hooks() -> RecordingHooks:
    return RecordingHooks()


@pytest.fixture
def invoke(tmp_path: Path):
    def make(params: dict) -> ToolInvocation:
        return ToolInvocation(params=params, cwd=tmp_path)

    return make
