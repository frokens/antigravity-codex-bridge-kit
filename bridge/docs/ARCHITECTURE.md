# Architecture & Prior Art Comparison

## 1. Design Principles

1. **Zero external dependencies (Python 3.9+ stdlib only)**: Runs reliably on stock macOS (`/usr/bin/python3`) even inside GUI-launched MCP host environments that do not source shell dotfiles (`~/.zshrc`).
2. **Official write APIs, read-only local storage**:
   * **Never** mutate `~/.codex/state_*.sqlite` or Antigravity `transcript.jsonl` directly.
   * All writes go through official interfaces (`codex app-server` JSON-RPC / `codex queue` / `codex exec`, and Antigravity `agentapi` / `agy` CLI).
   * Offline reads open Codex SQLite files strictly with `file:...?mode=ro` URI mode.
3. **Context efficiency**: Both agents receive bounded summaries (`mode="summary"`) and Antigravity Markdown Artifacts (`bridge_read_artifacts`) before expanding verbose JSONL transcripts (`transcript_full.jsonl`).
4. **Hard loop & concurrency guardrails**:
   * `max_hops` circuit breaker (default `3`) rejects automated ping-pong forwarding.
   * Server-initiated approval prompts from `codex app-server` are always replied to cleanly so headless turns never deadlock.
   * Secret redaction masks common bearer tokens and API keys before writing mailbox messages or job logs.

---

## 2. Protocol & Data Flows

### Codex Desktop App & CLI (`src/agent_bridge/adapters/codex.py`)
* **Primary control plane**: Long-lived `codex app-server` subprocess using JSON-RPC 2.0 over stdio (`initialize` -> `initialized`).
* **Thread discovery**: `thread/list` filtering `sourceKinds` to `["cli", "vscode", "exec", "appServer"]` by default (hiding internal guardian/spawned subagents unless `include_subagents=true`). Falls back to `state_*.sqlite` (`threads` table inspected via `PRAGMA table_info`).
* **Turn execution**: `thread/start` / `thread/resume` + `turn/start`, listening for `turn/completed` notifications and extracting authoritative outputs via `thread/read(includeTurns=True)`.
* **Live steering & desktop notifications**: `turn/steer` injects guidance into an in-flight turn (`steer_if_busy=true`); `codex queue --thread <id> --message <msg> --resume` pushes queued notices directly to Desktop/daemon (`queue_in_desktop=true`).

### Antigravity Desktop App 2.0, CLI & IDE (`src/agent_bridge/adapters/antigravity.py`)
* **Discovery**: Scans `~/.gemini/antigravity*/brain/` (`app`, `cli`, `ide`, plus custom paths via `BRIDGE_AGY_DIRS`).
* **Reading**: Reads compact `transcript.jsonl` step-by-step and lazily loads `transcript_full.jsonl` ONLY for requested `step_index` entries that declare `truncated_fields`. Exposes structured access to Markdown artifacts (`implementation_plan.md`, `task.md`, `walkthrough.md`, `scratch/*`) with strict directory traversal guards.
* **Writing**: Uses `~/.gemini/antigravity/bin/agentapi` (`new-conversation`, `send-message`, `get-conversation-metadata`) to interact directly with Antigravity 2.0 Desktop App conversations, falling back to `agy -p --output-format json` / `--conversation <id>` for CLI sessions.

### Shared Mailbox, Session Policies & Async Jobs (`src/agent_bridge/store.py`)
* Stored in `~/.agent-bridge/bridge.db` (SQLite WAL mode, `busy_timeout=5000`).
* Tables: `links` (paired sessions), `messages` (unread/read/replied mailbox with `hop_count`), `jobs` (background tracking for `wait=false` or long-running turns), and `session_policies` (tracks `permission_level`, `allowed_cwd`, `thinking_level` surfaced by Antigravity `PreInvocation` reminders).
* **Thinking & Permission Controls**:
  * **Codex**: `thinking_level` maps to `TurnStartParams.effort` (`low`, `medium`, `high`, `xhigh`, `max`, `ultra`) + `ThreadStartParams.config.model_reasoning_effort` and optional `reasoning_summary`. `permission_level` maps to `sandbox` (`read-only`/`workspace-write`/`danger-full-access`), `approvalPolicy` (`untrusted`/`on-request`/`never`), and `approvalsReviewer` (`user`/`auto_review`/`guardian_subagent`).
  * **Antigravity**: `thinking_level` maps to `agentapi --model=<flash_lite|flash|pro>` (or custom `antigravity_thinking_models` in `~/.agent-bridge/config.json`) and `agy --effort`. For `permission_level="read_only"`, sessions automatically select the installed `agents/bridge-readonly.md` profile (`--profile=bridge-readonly`, restricting tools to `[read_file, search_web]`, with automatic retry without `--profile` if rejected), combined with `session_policies`, `PreInvocation` policy reminders (when installed with `--with-hooks`), and `agy` CLI `--mode`/`--sandbox` flags.

---

## 3. Comparison with Open-Source Projects

| Project | Stack | Scope & Strengths | Gaps Addressed by `antigravity-codex-bridge` |
| :--- | :--- | :--- | :--- |
| **`firejune/AgentBridge`** | Python stdlib + Unix sockets | Zero dependencies, real-time local push, quota tracking | Lacks `codex app-server` full thread lifecycle (`steer`/`fork`/`archive`), Antigravity Artifacts reader, and `agentapi` UI session creation |
| **`Ezhil948/agent-communication-bridge` (`acb`)** | Node.js / TS / Express / WS / SQLite | Full message lifecycle states, `doctor`, client hooks | Requires Node + pnpm + always-on localhost HTTP/WS control plane; heavier cross-machine setup |
| **`crazyzhang277/codex-antigravity-bridge` & `Zythenth/black-gravity`** | Python / MCP | Good Codex -> `agy` CLI delegation and worktree patterns | One-way only (Codex -> `agy` CLI); cannot inspect Codex Desktop App from Antigravity or create App 2.0 UI sessions via `agentapi` |
| **`buidangminh23/codex-mcp-bridge` / `tuannvm/codex-mcp-server`** | MCP CLI wrappers | Lightweight MCP exposure of Codex CLI | Based on older CLI patterns or `codex mcp-server` (now deprecated/removed in modern Codex CLI) |
