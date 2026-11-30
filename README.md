# AI Code Agent

[![CI](https://github.com/Harsh-Infinite/AI-Code-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Harsh-Infinite/AI-Code-Agent/actions/workflows/ci.yml)

A terminal coding agent in Python. It streams responses from any OpenAI-compatible LLM, runs the tools the model asks for (files, grep, shell, web, MCP servers, sub-agents), and loops until the task is done.

## Quick start

Requires Python 3.11+.

```bash
git clone https://github.com/Harsh-Infinite/AI-Code-Agent.git
cd AI-Code-Agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # put your key in .env (never commit it)
python main.py                # interactive mode
python main.py "summarise the files in this folder"   # single run
python main.py --cwd ../other-project                  # work in another folder
```

`API_KEY` and `BASE_URL` come from `.env` or your shell; any OpenAI-compatible endpoint works (OpenRouter, OpenAI, a local server). Project settings live in `.ai-agent/config.toml` (see the commented example).

### Run in Docker (sandboxed shell)

```bash
docker build -t ai-code-agent .
docker run --rm -it --env-file .env -v "$PWD:/workspace" ai-code-agent
```

The agent runs as a non-root user and can only touch the folder you mount at `/workspace`.

## How it works

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full design. In short:

1. The CLI sends your message to the `Agent`, an async generator that yields typed events (text deltas, tool start/finish, errors). The UI only renders events.
2. Each turn streams the model's reply. Tool-call fragments are reassembled by index, validated against the tool's Pydantic schema, checked by the approval policy and executed. Consecutive read-only calls run concurrently.
3. Tool results go back to the model until it answers without asking for tools (or `max_turns` is reached).
4. Long sessions stay inside the context window: old tool outputs are pruned first, then the conversation is summarised by the LLM at 80% of the window, keeping the latest request verbatim. A loop detector breaks repeated actions.
5. The session is saved after every run; `/sessions` and `/resume <id>` bring it back.

## Testing

```bash
pip install -r requirements-dev.txt
pytest -q
```

75 tests, no API key or network needed. They drive the real code with a scripted fake LLM, and `tests/test_cli_e2e.py` runs `main.py` in a subprocess against a local fake OpenAI-compatible server to cover SSE parsing and streamed tool calls end to end. CI runs lint and tests on Python 3.11–3.13 for every push and pull request.

## Features

### Core Functionality

- Interactive and single-run modes
- Streaming text responses
- Retries for rate limits, connection and 5xx errors with exponential backoff + jitter
- Concurrent execution of consecutive read-only tool calls
- Multi-turn conversations with tool calling
- Configurable model settings and temperature

### Built-in Tools

- File operations: read, write, edit files
- Directory operations: list directories, search with glob patterns
- Text search: grep for pattern matching
- Shell execution: run shell commands
- Web access: search and fetch web content
- Memory: store and retrieve information
- Todo: manage task lists

### Context Management

- Automatic context compression when approaching token limits
- Tool output pruning to manage context size
- Token usage tracking

### Safety and Approval

- Multiple approval policies: on-request, auto-edit, auto, never, yolo
- Dangerous command detection and blocking
- Path-based safety checks
- User confirmation prompts for mutating operations

### Session Management

- Automatic save after every run (atomic writes, `auto_save = false` to disable)
- Save, resume and checkpoint sessions
- Session ids are validated, so a crafted id cannot read or write outside the data folder

### MCP Integration

- Connect to Model Context Protocol servers
- Use tools from MCP servers
- Support for stdio and HTTP/SSE transports

### Subagents

- Specialized subagents for specific tasks
- Built-in subagents: codebase investigator, code reviewer
- Configurable subagent definitions with custom tools and limits

### Loop Detection

- Detects repeating actions
- Prevents infinite loops in agent execution

### Hooks System

- Execute scripts before/after agent runs
- Execute scripts before/after tool calls
- Error handling hooks
- Custom commands and scripts

### Configuration

- Configurable working directory
- Tool allowlisting
- Developer and user instructions
- Shell environment policies
- MCP server configuration

### User Interface

- Terminal UI with formatted output
- Command interface: /help, /config, /tools, /mcp, /stats, /save, /resume, /checkpoint, /restore
- Real-time tool call visualization
