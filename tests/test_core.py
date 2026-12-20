from __future__ import annotations

from config.config import Config
from context.loop_detector import LoopDetector
from tools.base import ToolResult


def test_temperature_property_reads_and_writes_model_temperature():
    cfg = Config()
    cfg.model.temperature = 0.3
    assert cfg.temperature == 0.3
    cfg.temperature = 0.7
    assert cfg.model.temperature == 0.7
    assert cfg.model_name == cfg.model.name  # the setter no longer clobbers model_name


def test_tool_execution_defaults():
    policy = Config().tool_execution
    assert policy.max_retries == 2
    assert policy.timeout_sec > 0


def test_transient_error_flag():
    assert ToolResult.transient_error("503").is_transient
    assert not ToolResult.error_result("404").is_transient
    assert not ToolResult.success_result("ok").is_transient


def test_loop_detector_exact_repeat():
    detector = LoopDetector()
    for _ in range(3):
        detector.record_action("tool_call", tool_name="read_file", args={"path": "a.py"})
    assert "repeated 3 times" in detector.check_for_loop()


def test_loop_detector_cycle():
    detector = LoopDetector()
    for _ in range(3):
        detector.record_action("tool_call", tool_name="read_file", args={"path": "a.py"})
        detector.record_action("tool_call", tool_name="grep", args={"pattern": "x"})
    assert "cycle of length 2" in detector.check_for_loop()


def test_loop_detector_no_false_positive():
    detector = LoopDetector()
    for i in range(6):
        detector.record_action("tool_call", tool_name="read_file", args={"path": f"{i}.py"})
    assert detector.check_for_loop() is None
