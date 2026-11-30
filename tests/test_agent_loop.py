import asyncio
import json

from agent.agent import Agent
from agent.events import AgentEventType
from agent.persistence import PersistenceManager
from client.response import TokenUsage


async def run(agent, message):
    return [e async for e in agent.run(message)]


async def make_agent(config, llm):
    agent = Agent(config)
    await agent.session.initialize()
    agent.session.client.chat_completion = llm
    return agent


async def test_tool_call_then_answer(config, workdir, scripted_llm):
    (workdir / "hello.txt").write_text("hi there\n")
    llm = scripted_llm([
        [scripted_llm.tool("c1", "read_file", {"path": "hello.txt"})],
        [scripted_llm.text("The file says hi.")],
    ])
    agent = await make_agent(config, llm)
    events = await run(agent, "read hello.txt")

    types = [e.type for e in events]
    assert types[0] == AgentEventType.AGENT_START
    assert AgentEventType.TOOL_CALL_START in types
    done = next(e for e in events if e.type == AgentEventType.TOOL_CALL_COMPLETE)
    assert done.data["success"] is True and "hi there" in done.data["output"]
    assert events[-1].type == AgentEventType.AGENT_END
    assert events[-1].data["response"] == "The file says hi."

    # the second LLM call sees the assistant tool call (JSON args) and the tool result
    second = llm.calls[1]
    assistant = next(m for m in second if m.get("tool_calls"))
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"path": "hello.txt"}
    tool_msg = next(m for m in second if m["role"] == "tool")
    assert tool_msg["tool_call_id"] == "c1" and "hi there" in tool_msg["content"]


async def test_unknown_tool_is_reported_to_model_not_raised(config, scripted_llm):
    llm = scripted_llm([[scripted_llm.tool("c1", "does_not_exist", {})], [scripted_llm.text("sorry")]])
    agent = await make_agent(config, llm)
    events = await run(agent, "go")
    done = next(e for e in events if e.type == AgentEventType.TOOL_CALL_COMPLETE)
    assert done.data["success"] is False and "Unknown tool" in done.data["error"]
    assert events[-1].type == AgentEventType.AGENT_END


async def test_invalid_arguments_are_reported_to_model(config, scripted_llm):
    llm = scripted_llm([[scripted_llm.tool("c1", "read_file", {"offset": 0})], [scripted_llm.text("ok")]])
    agent = await make_agent(config, llm)
    events = await run(agent, "go")
    done = next(e for e in events if e.type == AgentEventType.TOOL_CALL_COMPLETE)
    assert done.data["success"] is False and "Invalid parameters" in done.data["error"]


async def test_max_turns_stops_a_runaway_agent(config, scripted_llm):
    config.max_turns = 3
    llm = scripted_llm([[scripted_llm.tool("c", "list_dir", {"path": "."})]])  # never stops
    agent = await make_agent(config, llm)
    events = await run(agent, "loop forever")
    errors = [e for e in events if e.type == AgentEventType.AGENT_ERROR]
    assert len(llm.calls) == 3
    assert errors and "Maximum turns" in errors[-1].data["error"]


async def test_loop_detector_injects_breaker_prompt(config, scripted_llm):
    config.max_turns = 5
    llm = scripted_llm([[scripted_llm.tool("c", "list_dir", {"path": "."})]])
    agent = await make_agent(config, llm)
    await run(agent, "go")
    user_msgs = [m["content"] for m in llm.calls[-1] if m["role"] == "user"]
    assert len(user_msgs) >= 2, "a loop-breaker user message should have been added"


async def test_write_tool_creates_file_in_auto_mode(config, workdir, scripted_llm):
    llm = scripted_llm([
        [scripted_llm.tool("c1", "write_file", {"path": "out/new.txt", "content": "abc"})],
        [scripted_llm.text("done")],
    ])
    agent = await make_agent(config, llm)
    await run(agent, "write a file")
    assert (workdir / "out" / "new.txt").read_text() == "abc"


async def test_consecutive_read_only_tools_run_concurrently(config, workdir, scripted_llm):
    for name in "abc":
        (workdir / f"{name}.txt").write_text(name)
    llm = scripted_llm([
        [scripted_llm.tool(f"c{n}", "read_file", {"path": f"{n}.txt"}) for n in "abc"],
        [scripted_llm.text("done")],
    ])
    agent = await make_agent(config, llm)

    active = {"now": 0, "peak": 0}
    original = agent.session.tool_registry.invoke

    async def tracking_invoke(*args, **kwargs):
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        await asyncio.sleep(0.05)
        try:
            return await original(*args, **kwargs)
        finally:
            active["now"] -= 1

    agent.session.tool_registry.invoke = tracking_invoke
    events = await run(agent, "read three files")
    assert active["peak"] == 3
    # results still come back to the model in the order the model asked for them
    completes = [e.data["call_id"] for e in events if e.type == AgentEventType.TOOL_CALL_COMPLETE]
    assert completes == ["ca", "cb", "cc"]
    tool_ids = [m["tool_call_id"] for m in llm.calls[1] if m["role"] == "tool"]
    assert tool_ids == ["ca", "cb", "cc"]


async def test_writes_are_never_parallelised(config, scripted_llm):
    llm = scripted_llm([[]])
    agent = await make_agent(config, llm)
    tc = scripted_llm.tool
    calls = [
        tc("1", "read_file", {"path": "a"}).tool_call,
        tc("2", "read_file", {"path": "b"}).tool_call,
        tc("3", "write_file", {"path": "c", "content": ""}).tool_call,
        tc("4", "read_file", {"path": "c"}).tool_call,
    ]
    assert [[c.call_id for c in b] for b in agent._batches(calls)] == [["1", "2"], ["3"], ["4"]]
    config.parallel_tool_calls = False
    assert len(agent._batches(calls)) == 4


async def test_session_is_auto_saved_after_each_run(config, scripted_llm):
    llm = scripted_llm([[scripted_llm.text("hello")]])
    agent = await make_agent(config, llm)
    await run(agent, "hi")
    saved = PersistenceManager().load_session(agent.session.session_id)
    assert saved is not None
    assert any(m["role"] == "user" and m["content"] == "hi" for m in saved.messages)

    config.auto_save = False
    agent2 = await make_agent(config, scripted_llm([[scripted_llm.text("x")]]))
    await run(agent2, "hi")
    assert PersistenceManager().load_session(agent2.session.session_id) is None


async def test_compaction_runs_once_and_resets_token_count(config, scripted_llm):
    config.model.context_window = 1000
    llm = scripted_llm([[scripted_llm.text("answer")]], usage=TokenUsage(total_tokens=10))
    agent = await make_agent(config, llm)
    compactions = {"n": 0}

    async def fake_compress(cm):
        compactions["n"] += 1
        return "SUMMARY", TokenUsage(total_tokens=50)

    agent.session.chat_compactor.compress = fake_compress
    agent.session.context_manager.set_latest_usage(TokenUsage(total_tokens=900))  # above 80%
    await run(agent, "please fix the bug in src/app.py")

    assert compactions["n"] == 1
    sent = llm.calls[0]
    assert "SUMMARY" in sent[1]["content"]
    assert "please fix the bug in src/app.py" in sent[1]["content"], "latest request kept verbatim"
    assert not agent.session.context_manager.needs_compression()


async def test_tool_exception_does_not_abort_run(config, scripted_llm):
    llm = scripted_llm([[scripted_llm.tool("c1", "list_dir", {"path": "."})], [scripted_llm.text("recovered")]])
    agent = await make_agent(config, llm)

    async def boom(invocation):
        raise RuntimeError("disk on fire")

    agent.session.tool_registry.get("list_dir").execute = boom
    events = await run(agent, "go")
    done = next(e for e in events if e.type == AgentEventType.TOOL_CALL_COMPLETE)
    assert done.data["success"] is False and "disk on fire" in done.data["error"]
    assert events[-1].data["response"] == "recovered"
