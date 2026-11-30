from client.response import TokenUsage
from context.loop_detector import LoopDetector
from context.manager import ContextManager


def make_cm(config):
    return ContextManager(config=config, user_memory=None, tools=[])


def test_messages_start_with_system_prompt(config):
    cm = make_cm(config)
    cm.add_user_message("hi")
    msgs = cm.get_messages()
    assert msgs[0]["role"] == "system" and msgs[1] == {"role": "user", "content": "hi"}


def test_needs_compression_at_80_percent(config):
    config.model.context_window = 1000
    cm = make_cm(config)
    cm.set_latest_usage(TokenUsage(total_tokens=800))
    assert not cm.needs_compression()
    cm.set_latest_usage(TokenUsage(total_tokens=801))
    assert cm.needs_compression()


def test_old_tool_outputs_are_pruned_recent_ones_kept(config):
    cm = make_cm(config)
    cm.PRUNE_PROTECT_TOKENS = 10
    cm.PRUNE_MINIMUM_TOKENS = 5
    cm.add_user_message("first task")
    for i in range(4):
        cm.add_assistant_message("", [{"id": f"c{i}", "type": "function", "function": {"name": "x", "arguments": "{}"}}])
        cm.add_tool_result(f"c{i}", " ".join(["word"] * 8) + f" #{i}")
    cm.add_user_message("second task")

    assert cm.prune_tool_outputs() > 0
    tool_msgs = [m for m in cm.get_messages() if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "[Old tool result content cleared]"
    assert tool_msgs[-1]["content"].endswith("#3"), "newest output must survive"


def test_replace_with_summary_keeps_latest_user_request_verbatim(config):
    cm = make_cm(config)
    cm.add_user_message("rename getUser to fetchUser in api/users.ts")
    cm.add_user_message("LOOP BREAKER", from_user=False)
    cm.replace_with_summary("SUMMARY-TEXT")
    msgs = cm.get_messages()
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert "SUMMARY-TEXT" in msgs[1]["content"]
    assert "rename getUser to fetchUser in api/users.ts" in msgs[1]["content"]
    assert "LOOP BREAKER" not in msgs[1]["content"]


def test_estimated_tokens_grows_with_history(config):
    cm = make_cm(config)
    before = cm.estimated_tokens()
    cm.add_user_message("one two three four")
    assert cm.estimated_tokens() == before + 4


def test_loop_detector_exact_repeat_and_cycle():
    d = LoopDetector()
    for _ in range(3):
        d.record_action("tool_call", tool_name="read_file", args={"path": "a"})
    assert "3" in d.check_for_loop()

    d.clear()
    for _ in range(3):
        d.record_action("tool_call", tool_name="read_file", args={"path": "a"})
        d.record_action("tool_call", tool_name="read_file", args={"path": "b"})
    assert "cycle" in d.check_for_loop()

    d.clear()
    for p in "abcdef":
        d.record_action("tool_call", tool_name="read_file", args={"path": p})
    assert d.check_for_loop() is None


def test_loop_detector_ignores_argument_order():
    d = LoopDetector()
    d.record_action("tool_call", tool_name="t", args={"a": 1, "b": 2})
    d.record_action("tool_call", tool_name="t", args={"b": 2, "a": 1})
    d.record_action("tool_call", tool_name="t", args={"a": 1, "b": 2})
    assert d.check_for_loop() is not None
