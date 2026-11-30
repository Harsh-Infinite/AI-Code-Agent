# Architecture

AI Code Agent is a terminal coding agent: an async loop that streams an LLM's reply, executes the tools the model asks for, feeds the results back, and repeats until the model answers without asking for a tool.

```mermaid
flowchart TB
    CLI["CLI / TUI<br/>main.py, ui/tui.py"] <--> Agent["Agent loop<br/>agent/agent.py<br/>async generator of events"]
    Agent <--> LLM["LLM client<br/>client/llm_client.py<br/>streaming, retries"]
    Agent --> Session
    subgraph Session["Session (one per conversation)"]
        CM["Context manager<br/>history, token counts, pruning"]
        CC["Chat compactor<br/>LLM summary at 80%"]
        LD["Loop detector"]
        AH["Approval manager + hooks"]
        REG["Tool registry<br/>Pydantic validation"]
    end
    REG --> BT["Built-in tools (11)"]
    REG --> MCP["MCP tools<br/>stdio / HTTP-SSE"]
    REG --> SA["Sub-agents<br/>nested Agent, read-only tools"]
    Agent -. after every run .-> P["Persistence<br/>atomic JSON snapshots"]
```

## Modules

| Path | Responsibility |
| --- | --- |
| `main.py` | Click entry point, interactive and single-run modes, slash commands (`/save`, `/resume`, `/checkpoint`, `/restore`, `/approval`, `/tools`, `/mcp`, `/stats`) |
| `ui/tui.py` | Renders agent events with Rich; asks the user to confirm risky tool calls |
| `agent/agent.py` | The agentic loop, compaction trigger, tool batching, auto-save |
| `agent/session.py` | Wires one conversation's components; `to_snapshot()` |
| `agent/persistence.py` | Session and checkpoint files: atomic writes, id validation, `0600` permissions |
| `agent/events.py` | Typed events (`AGENT_START`, `TEXT_DELTA`, `TOOL_CALL_START`, `TOOL_CALL_COMPLETE`, `AGENT_ERROR`, `AGENT_END`, …) |
| `client/llm_client.py` | OpenAI-compatible chat completions: streaming reassembly of tool calls, usage, retries |
| `client/response.py` | Stream event and token-usage data types, tolerant JSON argument parsing |
| `context/manager.py` | Message history, system prompt, token accounting, pruning, summary replacement |
| `context/compaction.py` | Asks the LLM for a structured summary of the conversation |
| `context/loop_detector.py` | Detects repeated actions and short cycles |
| `safety/approval.py` | Approval policies, dangerous/safe command patterns, path checks |
| `tools/base.py` | `Tool` base class, `ToolKind`, `ToolResult`, `ToolConfirmation` |
| `tools/registry.py` | Registers tools, validates parameters, runs approval and hooks, never raises |
| `tools/builtin/` | read_file, write_file, edit, list_dir, glob, grep, shell, web_search, web_fetch, memory, todos |
| `tools/mcp/` | Connects MCP servers in parallel and registers their tools as `server__tool` |
| `tools/subagents.py` | Codebase investigator and code reviewer: nested agents with read-only tools and limits |
| `tools/discovery.py` | Loads user-defined tools from `.ai-agent/tools/` |
| `hooks/hook_system.py` | Runs configured commands before/after agent runs and tool calls |
| `config/` | Pydantic config model; TOML loading from the user config dir and the project's `.ai-agent/` |

## One run of the loop

```mermaid
sequenceDiagram
    participant U as User / CLI
    participant A as Agent
    participant L as LLM
    participant R as Tool registry
    U->>A: run(message)
    loop until no tool calls or max_turns
        A->>A: compact history if usage > 80% of window
        A->>L: messages + tool schemas (stream)
        L-->>A: text deltas, tool-call fragments, usage
        A-->>U: TEXT_DELTA events
        alt model asked for tools
            A->>R: invoke (read-only calls in parallel, others in order)
            R-->>A: ToolResult (errors returned, never raised)
            A-->>U: TOOL_CALL_START / TOOL_CALL_COMPLETE
            A->>A: append results, check for loops, prune old outputs
        end
    end
    A->>A: auto-save session
    A-->>U: AGENT_END(final response)
```

1. **Compact if needed.** If the last reported token usage is above 80% of the context window, the compactor asks the LLM for a summary. The history is replaced by the summary plus the user's latest request, verbatim, and the token count is reset to a local estimate so compaction does not fire again on the next turn.
2. **Call the model.** System prompt, history and tool schemas are sent with `stream=True` and `stream_options={"include_usage": true}`.
3. **Reassemble the stream.** Text deltas are forwarded at once. Tool calls arrive as fragments keyed by `index`; the first fragment usually carries the id and name, later fragments append to the JSON arguments. They are emitted as complete calls when the stream ends.
4. **Record the assistant message** with its tool calls (arguments serialised with `json.dumps`).
5. **Run tools.** Consecutive `READ` tools (read_file, list_dir, grep, glob) run concurrently with `asyncio.gather`; writes, shell, MCP and memory calls run one at a time, in order, so a read after a write sees the write. Results are appended in the order the model asked for them.
6. **Check for loops** and inject a loop-breaker prompt if the same action (or a 2–3 step cycle) repeats.
7. **Prune** tool outputs older than the newest ~40k tokens, then go to the next turn.

## Tool invocation pipeline

`ToolRegistry.invoke(name, params, cwd, hooks, approval)`:

1. Look up the tool; unknown → error result.
2. Validate `params` against the tool's Pydantic model; failure → an error the model can read and correct.
3. `before_tool` hooks.
4. Ask the tool for a `ToolConfirmation` (affected paths, command, whether it is dangerous) and let the approval manager decide: approve, reject, or ask the user.
5. Execute; any exception becomes `ToolResult.error_result` with `{"tool_name": name}` metadata.
6. `after_tool` hooks; return the result.

## Safety model

| Layer | What it does |
| --- | --- |
| Approval policy | `on-request` (default) asks for unknown shell commands and writes outside the working folder; `auto-edit`, `auto`, `never`, `yolo` relax or tighten that |
| Command patterns | Regexes for dangerous commands (`rm -rf /`, `curl … \| bash`, `mkfs`, `dd of=/dev/…`) are rejected under every policy except `yolo`; known read-only commands are auto-approved |
| Shell blocklist | A second check inside the shell tool, on whitespace- and case-normalised input |
| Paths | Paths are resolved before the working-folder check, so `../` cannot escape |
| Environment | Variables matching `*KEY*`, `*TOKEN*`, `*SECRET*` are removed from the shell environment |
| Container | The Dockerfile runs the agent as a non-root user with only the mounted folder writable |

Regex blocklists can always be bypassed by a determined model (`$(echo rm) -rf`); the container is the real boundary.

## Reliability

- **Retries:** rate limits (429), connection errors and server errors (5xx) are retried up to 3 times with exponential backoff and full jitter. A request is never retried after part of the answer has reached the user, since that would duplicate output. Client errors (4xx) are not retried.
- **Tool failures** never abort a run; the model sees the error and can recover.
- **Persistence:** snapshots are written to a temp file, `fsync`ed and renamed, so a crash cannot leave a half-written session. Ids are restricted to `[A-Za-z0-9_-]`.
- **Offline token counting:** if tiktoken cannot load a vocabulary, token counts fall back to a characters/4 estimate.

## Configuration

Settings merge from the user config directory and the project's `.ai-agent/config.toml`. Key options: `model.name`, `model.temperature`, `model.context_window`, `approval`, `max_turns`, `auto_save`, `parallel_tool_calls`, `allowed_tools`, `hooks_enabled` + `[[hooks]]`, `[mcp_servers.*]`, `shell_environment`.

## Testing

`tests/` holds 75 tests that need no network or API key:

| File | Covers |
| --- | --- |
| `test_llm_client.py` | Stream reassembly, interleaved tool calls, usage, request options, retries, no retry after partial output, non-streaming tool calls |
| `test_agent_loop.py` | Full loop with a scripted LLM, unknown tools, invalid params, max turns, loop breaker, parallel reads, write ordering, auto-save, compaction |
| `test_tools.py` | Built-in tools in a temp folder, shell blocklist, secret stripping, schemas, registry errors |
| `test_safety.py` | Approval decisions for every policy, path traversal |
| `test_context.py` | Pruning, compaction summary, token estimate, loop detection |
| `test_config_and_persistence.py` | Config properties, snapshot round trip, atomic writes, unsafe ids, compaction edge cases, offline tokenizer |
| `test_cli_e2e.py` | `main.py` in a subprocess against a local fake OpenAI-compatible SSE server |

## Ideas for later

- Expose the agent over HTTP/WebSocket (FastAPI) so a web UI can consume the same event stream.
- Per-session containers and a job queue to run many agents at once.
- OpenTelemetry spans per LLM call and tool call; token and latency metrics.
- A small benchmark of fixed tasks to measure tokens, turns and success rate across changes.
