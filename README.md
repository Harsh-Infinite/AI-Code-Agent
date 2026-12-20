# AI Code Agent

[![CI](https://github.com/Harsh-Infinite/AI-Code-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Harsh-Infinite/AI-Code-Agent/actions/workflows/ci.yml)

A terminal coding agent in Python. It streams responses from any OpenAI-compatible LLM, lets the model call schema-validated tools (files, shell, search, web, MCP servers, sub-agents), and puts an approval layer between the model and anything that changes your machine.

```text
$ API_KEY=... BASE_URL=https://openrouter.ai/api/v1 python main.py
> add a /health endpoint to app.py and a test for it
  read_file app.py
  edit_file app.py  (+6 -0)          approved: inside workspace
  shell pytest -q   needs confirmation? [y/N] y
  4 passed
```

## Architecture

```mermaid
flowchart LR
    U[User / CLI] --> A[Agent loop]
    A -->|messages + tool schemas| L[LLM client<br/>streaming, backoff]
    L -->|text + tool calls| A
    A --> R[Tool registry]
    R --> V{Schema valid?}
    V -- no --> A
    V -- yes --> S[Approval manager]
    S -- rejected / declined --> A
    S -- approved --> X[Execute<br/>timeout + retry]
    X --> T[Built-in tools]
    X --> M[MCP tools]
    X --> G[Sub-agents]
    X -->|ToolResult| A
    A --> C[Context manager<br/>prune + compact]
    A --> D[Loop detector]
```

One turn of the loop:

1. If the conversation is over 80% of the model's context window, the `ChatCompactor` asks the model for a summary and replaces the history with it.
2. Messages and every tool's JSON schema are streamed to the LLM. Rate-limit and connection errors are retried with exponential backoff.
3. Each tool call goes through `ToolRegistry.invoke`: pydantic validation, then hooks, then approval, then execution with a timeout and (for retryable tools) backoff with jitter. A tool never raises into the loop; failures come back as a `ToolResult` the model can read and react to.
4. Results are appended. Old tool outputs beyond a 40k-token protected window are pruned, and the loop detector injects a "change approach" prompt if the same call or a 2 to 3 step cycle repeats.
5. The loop ends when the model replies without tool calls, or after `max_turns`.

## Features

| Area | What it does |
| --- | --- |
| Tools | `read_file`, `write_file`, `edit_file` (unique-match or replace-all), `list_dir`, `glob`, `grep`, `shell`, `web_search`, `web_fetch`, `todos`, `memory` |
| MCP | Connect stdio or HTTP/SSE MCP servers; their tools are registered next to the built-ins |
| Sub-agents | `codebase_investigator` and `code_reviewer`, each with its own tool allow-list, turn cap and timeout |
| Safety | Approval policies (`on-request`, `auto-edit`, `auto`, `never`, `yolo`), dangerous-command blocklist, workspace path checks, SSRF guard, secret-free shell env |
| Reliability | Per-call timeout, retry with jittered backoff for transient failures, loop detection, context pruning and compaction |
| Sessions | `/save`, `/resume`, `/checkpoint`, `/restore`, `/stats`, `/tools`, `/mcp`, `/model`, `/approval` |
| Hooks | Run scripts `before_agent`, `after_agent`, `before_tool`, `after_tool`, `on_error` |

## Safety model

The LLM is treated as untrusted input.

- **Approval.** Under the default `on-request` policy, read-only tools run freely, file writes inside the working directory are allowed, and writes outside it need confirmation. Paths are fully resolved first, so `../../` can't escape. Shell commands are auto-approved only if they match a read-only allow-list *and* contain no chaining, pipes, redirection or substitution (`ls; rm -rf x` is not "safe"). Known-destructive patterns (`rm -rf /`, `curl | sh`, `mkfs`, fork bombs) are rejected outright.
- **SSRF.** `web_fetch` resolves the host and refuses loopback, private, link-local (cloud metadata `169.254.169.254`), multicast and reserved addresses. Redirects are followed manually, and every hop is re-checked. Set `web_fetch_allow_private = true` only for local development.
- **Secrets.** The shell tool strips env vars matching `*KEY*`, `*TOKEN*` and `*SECRET*`. API keys come from the environment only, and CI runs gitleaks.

## Quick start

```bash
git clone https://github.com/Harsh-Infinite/AI-Code-Agent && cd AI-Code-Agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in API_KEY and BASE_URL, and export them

python main.py                       # interactive
python main.py "explain utils/net.py" # single prompt
python main.py -c ../other-project    # different working directory
```

## Configuration

Config is merged from the user config directory and the project's `.ai-agent/config.toml`:

```toml
approval = "on-request"
max_turns = 50

[model]
name = "mistralai/devstral-2512:free"
temperature = 0.2
context_window = 256000

[tool_execution]
max_retries = 2          # extra attempts for retryable tools
backoff_base_sec = 0.5   # delay = uniform(0, min(max, base * 2^attempt))
backoff_max_sec = 8
timeout_sec = 900

[mcp_servers.filesystem]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "."]
```

## Development

```bash
pip install -e ".[dev]"
pytest        # 58 tests: registry retry/timeout, approval, SSRF, file tools, loop detector
ruff check .
```

```text
agent/      agent loop, session wiring, events, persistence
client/     streaming OpenAI-compatible client and response models
config/     pydantic config models and TOML loader
context/    message history, pruning, compaction, loop detection
hooks/      user hook execution
safety/     approval policies and command classification
tools/      Tool base class, registry, built-ins, MCP adapter, sub-agents
utils/      paths, token counting, network safety
tests/      pytest suite
```

## Design decisions

- **Errors are values.** Tools return `ToolResult` rather than raising. The model sees the error text and can try another approach, and one bad call never ends the run.
- **Retries only where they're safe.** Only tools marked `retryable` (network and MCP) are retried, and only on transient errors (timeouts, 429, 5xx). A blocked URL or a 404 fails immediately.
- **Pydantic as the single source of truth.** Each tool's params model both validates input and generates the JSON schema sent to the LLM, so they can't drift apart.
- **Two-level context control.** Cheap pruning of old tool output runs every turn; an expensive LLM summary runs only near the context limit.

## Known limitations

- The SSRF check resolves DNS before httpx connects, so a DNS-rebinding attacker could still race it. Pinning the resolved IP in the transport would close this.
- Approval is pattern-based. A sandbox (container or seccomp) would be stronger than regexes for shell commands.
- Sessions are local JSON files. A multi-user service would need a database and per-tenant isolation.
