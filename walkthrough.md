# AI Coding Agent — Project Analysis & Learning Roadmap

## What Is This Project?

This is a **terminal-based AI coding assistant** built in Python. It connects to an LLM (via the OpenAI API), streams responses, and can use **tools** (read/write files, run shell commands, search the web, etc.) to autonomously complete coding tasks — similar to Cursor Agent, Claude Code, or Codex CLI.

```mermaid
graph LR
    U[User Input] --> CLI[CLI / TUI]
    CLI --> Agent[Agent Loop]
    Agent --> LLM[LLM Client - OpenAI API]
    LLM --> Agent
    Agent --> Tools[Tool Registry]
    Tools --> FS[File System]
    Tools --> Shell[Shell Commands]
    Tools --> Web[Web Search/Fetch]
    Tools --> MCP[MCP Servers]
    Agent --> CLI
    CLI --> U
```

---

## Architecture Overview

| Module | Key Files | Purpose |
|---|---|---|
| **Entry Point** | [main.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/main.py) | CLI setup with Click, interactive REPL, slash commands |
| **Agent** | [agent/agent.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/agent.py) | Core agentic loop — send messages, stream responses, execute tools |
| **Events** | [agent/events.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/events.py) | Event system (`AgentEvent` + `AgentEventType` enum) |
| **Session** | [agent/session.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/session.py) | Orchestrates all subsystems (client, tools, context, hooks, approval) |
| **Persistence** | [agent/persistence.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/persistence.py) | Save/load sessions and checkpoints as JSON |
| **LLM Client** | [client/llm_client.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/client/llm_client.py) | OpenAI `AsyncOpenAI` wrapper with streaming and retry logic |
| **Response Models** | [client/response.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/client/response.py) | Dataclasses: `StreamEvent`, `ToolCall`, `TokenUsage`, etc. |
| **Config** | [config/config.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/config/config.py) | Pydantic models for config (Model, MCP servers, hooks, approval) |
| **Config Loader** | [config/loader.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/config/loader.py) | Load/merge TOML configs (system + project-level) |
| **Context Manager** | [context/manager.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/context/manager.py) | Manages message history, token tracking, pruning old tool outputs |
| **Context Compaction** | [context/compaction.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/context/compaction.py) | Compresses long conversations to stay within token limits |
| **Loop Detector** | [context/loop_detector.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/context/loop_detector.py) | Detects repeated actions to prevent infinite loops |
| **Tool Base** | [tools/base.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/base.py) | Abstract `Tool` class, `ToolResult`, `ToolConfirmation`, `FileDiff` |
| **Tool Registry** | [tools/registry.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/registry.py) | Registers, validates, invokes tools with approval checks |
| **Tool Discovery** | [tools/discovery.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/discovery.py) | Auto-discovers custom tools from `.ai-agent/tools/` directories |
| **Builtin Tools** | [tools/builtin/](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/builtin) | 11 tools: `read_file`, `write_file`, `edit`, `shell`, `grep`, `glob`, `list_dir`, `web_search`, `web_fetch`, `memory`, `todos` |
| **Subagents** | [tools/subagents.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/subagents.py) | Spawn sub-agents with isolated context + limited tool access |
| **MCP Client** | [tools/mcp/client.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/mcp/client.py) | Connect to MCP servers via stdio or SSE transport |
| **MCP Manager** | [tools/mcp/mcp_manager.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/mcp/mcp_manager.py) | Manages MCP server lifecycles and registers tools |
| **System Prompts** | [prompts/system.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/prompts/system.py) | Builds the system prompt (identity, tools, security, guidelines) |
| **Approval/Safety** | [safety/approval.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/safety/approval.py) | Regex-based dangerous/safe command detection, approval policies |
| **Hooks** | [hooks/hook_system.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/hooks/hook_system.py) | Execute shell scripts on agent lifecycle events |
| **TUI** | [ui/tui.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/ui/tui.py) | Rich-based Terminal UI with panels, syntax highlighting, diffs |
| **Utils** | [utils/](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/utils) | Token counting (`tiktoken`), path helpers, custom error classes |

---

## Data Flow (What Happens When You Send a Message)

```mermaid
sequenceDiagram
    participant U as User
    participant CLI as main.py (CLI)
    participant A as Agent._agentic_loop()
    participant CM as ContextManager
    participant LLM as LLMClient (OpenAI)
    participant TR as ToolRegistry
    participant T as Tool (e.g. shell)
    participant AM as ApprovalManager

    U->>CLI: "fix the bug in main.py"
    CLI->>A: agent.run(message)
    A->>CM: add_user_message()
    A->>CM: check needs_compression?
    A->>LLM: chat_completion(messages, tools)
    LLM-->>A: stream text_delta + tool_calls
    A->>CM: add_assistant_message()

    alt Has tool calls
        A->>TR: invoke(tool_name, params)
        TR->>AM: check_approval()
        AM-->>TR: APPROVED / NEEDS_CONFIRMATION
        TR->>T: execute(invocation)
        T-->>TR: ToolResult
        TR-->>A: ToolResult
        A->>CM: add_tool_result()
        A->>A: loop again (next turn)
    else No tool calls
        A-->>CLI: TEXT_COMPLETE event
        CLI-->>U: Display response
    end
```

---

## Technologies & Libraries Used

| Technology | Where Used | Purpose |
|---|---|---|
| **Python 3.12+** | Everywhere | Type hints (`X | None`), `match`, `dataclass` |
| **asyncio** | Agent, LLM client, tools, hooks | Async/await for non-blocking I/O |
| **OpenAI Python SDK** | `client/llm_client.py` | `AsyncOpenAI` for streaming chat completions |
| **Pydantic v2** | `config/config.py`, `tools/base.py`, all tools | Schema validation, model validators, JSON schema generation |
| **Click** | `main.py` | CLI argument/option parsing |
| **Rich** | `ui/tui.py` | Terminal UI — panels, tables, syntax highlighting, themes |
| **tiktoken** | `utils/text.py` | Token counting for context management |
| **tomli** | `config/loader.py` | Parse TOML config files |
| **platformdirs** | `config/loader.py` | Cross-platform config/data directories |
| **fastmcp** | `tools/mcp/client.py` | MCP protocol client (stdio + SSE transport) |
| **difflib** | `tools/base.py` | Generate unified diffs for file changes |
| **re** | `safety/approval.py`, `ui/tui.py` | Regex for dangerous command detection |
| **importlib** | `tools/discovery.py` | Dynamic module loading for custom tools |

---

## 🗺️ Learning Roadmap — 6 Phases

---

### Phase 1: Python Fundamentals & CLI Basics

> **Goal**: Build the entry point, config loading, and basic REPL

**Technologies to learn:**
- Python basics (classes, functions, type hints, `dataclass`, `enum`)
- `pathlib` for file path handling
- **Click** for CLI arguments
- **TOML** + `tomli` for configuration files
- **platformdirs** for cross-platform data directories
- **Pydantic v2** for data validation models

**What you can build after this phase:**

| Project Part | Files |
|---|---|
| Configuration system | [config/config.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/config/config.py), [config/loader.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/config/loader.py) |
| Error hierarchy | [utils/errors.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/utils/errors.py) |
| Path utilities | [utils/paths.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/utils/paths.py) |
| CLI skeleton with Click | [main.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/main.py) (lines 310-346 — the `@click.command` part) |

---

### Phase 2: Async Python & OpenAI API Integration

> **Goal**: Connect to an LLM and get streaming responses

**Technologies to learn:**
- `asyncio` (`async def`, `await`, `async for`, `async with`, `AsyncGenerator`)
- **OpenAI Python SDK** — `AsyncOpenAI`, `chat.completions.create(stream=True)`
- Streaming chunk processing (deltas, tool call deltas)
- Error handling with retries (exponential backoff)
- Token counting with **tiktoken**

**What you can build after this phase:**

| Project Part | Files |
|---|---|
| LLM streaming client | [client/llm_client.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/client/llm_client.py) |
| Response data models | [client/response.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/client/response.py) |
| Token counting utilities | [utils/text.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/utils/text.py) |
| Basic interactive chat (no tools) | Simplified version of `CLI._process_message()` |

---

### Phase 3: Tool System & Function Calling

> **Goal**: Build the tool abstraction, implement builtin tools, and wire up function calling

**Technologies to learn:**
- Abstract Base Classes (`abc.ABC`, `@abstractmethod`)
- OpenAI **function calling** (tool schemas, `tool_choice`, processing `tool_calls` from the response)
- Pydantic → JSON Schema conversion (`model_json_schema`)
- `asyncio.create_subprocess_exec` for shell execution
- `subprocess` signal handling (`SIGKILL`, process groups)
- File I/O operations, `difflib` for diffs
- Regular expressions (`re`) for pattern matching

**What you can build after this phase:**

| Project Part | Files |
|---|---|
| Tool base classes | [tools/base.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/base.py) |
| Tool registry | [tools/registry.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/registry.py) |
| All 11 builtin tools | [tools/builtin/](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/builtin) — `shell.py`, `edit_file.py`, `read_file.py`, `write_file.py`, `grep.py`, `glob.py`, `list_dir.py`, `web_search.py`, `web_fetch.py`, `memory.py`, `todo.py` |
| Safety/approval system | [safety/approval.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/safety/approval.py) |

---

### Phase 4: Agent Loop & Context Management

> **Goal**: Build the core agentic loop that processes messages, calls tools, and manages conversation context

**Technologies to learn:**
- `AsyncGenerator` pattern (functions that `yield` events)
- Event-driven architecture (event types, event dispatch)
- Context window management (token budgeting, when to compress)
- Conversation compaction (summarizing history with the LLM)
- Loop detection algorithms (cycle detection in sequences)
- Prompt engineering (system prompts, continuation prompts)

**What you can build after this phase:**

| Project Part | Files |
|---|---|
| Agentic loop | [agent/agent.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/agent.py) |
| Event system | [agent/events.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/events.py) |
| Session orchestrator | [agent/session.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/session.py) |
| Context manager | [context/manager.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/context/manager.py) |
| Context compaction | [context/compaction.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/context/compaction.py) |
| Loop detector | [context/loop_detector.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/context/loop_detector.py) |
| System prompt builder | [prompts/system.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/prompts/system.py) |

---

### Phase 5: Terminal UI, Session Persistence & Hooks

> **Goal**: Build the polished TUI, session save/resume, and the extensible hooks system

**Technologies to learn:**
- **Rich** library — `Console`, `Panel`, `Table`, `Syntax`, `Theme`, `Markdown`, `Prompt`, `Rule`, `Group`
- Syntax highlighting for multiple languages
- JSON file-based persistence (serialization/deserialization)
- `os.chmod` for file permissions
- `tempfile`, `asyncio.create_subprocess_shell` for hook scripts
- Cross-platform process management (`signal`, `os.killpg`)

**What you can build after this phase:**

| Project Part | Files |
|---|---|
| Terminal UI | [ui/tui.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/ui/tui.py) |
| Session persistence | [agent/persistence.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/agent/persistence.py) |
| Hook system | [hooks/hook_system.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/hooks/hook_system.py) |
| Full CLI with all slash commands | [main.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/main.py) (complete file) |

---

### Phase 6: MCP Protocol, Subagents & Dynamic Tool Discovery

> **Goal**: Add MCP server integration, sub-agents, and dynamic tool loading — the most advanced features

**Technologies to learn:**
- **Model Context Protocol (MCP)** — understanding the protocol, stdio vs SSE transports
- **fastmcp** library for client-side MCP
- `importlib` — dynamic module loading at runtime
- `inspect` — introspecting classes from loaded modules
- Recursive agent spawning (agent-within-agent architecture)
- Concurrency with `asyncio.gather` for parallel MCP connections

**What you can build after this phase:**

| Project Part | Files |
|---|---|
| MCP client | [tools/mcp/client.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/mcp/client.py) |
| MCP manager | [tools/mcp/mcp_manager.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/mcp/mcp_manager.py) |
| MCP tool adapter | [tools/mcp/mcp_tool.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/mcp/mcp_tool.py) |
| Subagent system | [tools/subagents.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/subagents.py) |
| Dynamic tool discovery | [tools/discovery.py](file:///Users/harshsharma/Desktop/Projects/ai-coding-agent/tools/discovery.py) |

---

## Visual Roadmap

```mermaid
graph TD
    P1["🟢 Phase 1
    Python Fundamentals & CLI
    Config + Click + Pydantic + TOML"]

    P2["🔵 Phase 2
    Async Python & OpenAI API
    AsyncOpenAI + Streaming + tiktoken"]

    P3["🟡 Phase 3
    Tool System & Function Calling
    ABC + Tools + Shell + Safety"]

    P4["🟠 Phase 4
    Agent Loop & Context
    Agentic Loop + Events + Compaction"]

    P5["🔴 Phase 5
    TUI, Persistence & Hooks
    Rich + JSON Persistence + Hooks"]

    P6["🟣 Phase 6
    MCP, Subagents & Discovery
    fastmcp + importlib + Subagents"]

    P1 --> P2 --> P3 --> P4 --> P5 --> P6

    style P1 fill:#22c55e,color:#000
    style P2 fill:#3b82f6,color:#fff
    style P3 fill:#eab308,color:#000
    style P4 fill:#f97316,color:#000
    style P5 fill:#ef4444,color:#fff
    style P6 fill:#a855f7,color:#fff
```

---

## Suggested File Reading Order

For the deepest understanding, read the files in this order:

1. `utils/errors.py` → `utils/paths.py` → `utils/text.py`
2. `client/response.py` → `client/llm_client.py`
3. `config/config.py` → `config/loader.py`
4. `tools/base.py` → `tools/builtin/__init__.py` → any individual tool (e.g. `tools/builtin/shell.py`)
5. `tools/registry.py` → `safety/approval.py`
6. `context/manager.py` → `context/compaction.py` → `context/loop_detector.py`
7. `prompts/system.py`
8. `agent/events.py` → `agent/session.py` → `agent/agent.py`
9. `agent/persistence.py`
10. `hooks/hook_system.py`
11. `ui/tui.py`
12. `main.py`
13. `tools/discovery.py` → `tools/subagents.py`
14. `tools/mcp/client.py` → `tools/mcp/mcp_manager.py` → `tools/mcp/mcp_tool.py`
