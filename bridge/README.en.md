# antigravity-codex-bridge

> **Zero-dependency, portable, bidirectional MCP bridge & dual Skills** connecting **Google Antigravity** (Desktop App 2.0 / `agy` CLI / IDE) and **OpenAI Codex** (Desktop App / `codex` CLI).

[中文文档](README.md) | [Architecture & Prior Art Comparison](docs/ARCHITECTURE.md) | [Maintenance Guide](docs/MAINTENANCE.md)

## Why This Exists

Both **Google Antigravity** and **OpenAI Codex** run inside strict OS-level sandboxes by default and store conversations in different formats (`brain/*/transcript.jsonl` + Artifacts vs. `codex app-server` + `state_*.sqlite` + `rollout-*.jsonl`). Pure shell-based Skills routinely hit sandbox blocks, miss Desktop App sessions, or blow up context windows.

`antigravity-codex-bridge` solves this with **zero external dependencies** (100% Python 3.9+ stdlib):
* Runs out of the box on macOS system `/usr/bin/python3` (`>= 3.9`) across multiple Macs with no `node`, `uv`, or `pip` setup required.
* Exposes **11 focused MCP tools** to both Antigravity and Codex over stdio JSON-RPC.
* Supports **Desktop Apps AND CLIs** on both platforms (`agentapi` + `agy` + `brain/` on Antigravity; `codex app-server` + `codex queue` + read-only SQLite fallback on Codex).
* Supports **thinking/reasoning levels** (`thinking_level`: `minimal`..`ultra`) and **unified 4-tier permission levels** (`permission_level`: `read_only`, `supervised`, `workspace_auto`, `full_access`) across both platforms via Codex native `effort`/`sandbox`/`approvalPolicy`/`approvalsReviewer` and Antigravity `agentapi --model` + scoped `bridge-readonly` agent profile (`--profile=bridge-readonly` with `[read_file, search_web]`) + `session_policies` + `PreInvocation` policy reminders.
* Includes a **shared SQLite WAL mailbox** with persistent session pairing, secret redaction, async job tracking, `max_hops` loop protection, and optional `<10ms` lifecycle hooks (`PreInvocation`, `UserPromptSubmit`).

## Quick Start

```bash
git clone <your-repo-url> antigravity-codex-bridge
cd antigravity-codex-bridge
./install.sh
```

Options:
* `./install.sh --with-hooks` — also register `PreInvocation` (Antigravity) and `UserPromptSubmit` (Codex) unread-inbox reminders
* `./install.sh --dry-run` — preview changes without writing files
* `./install.sh --antigravity-only` / `--codex-only` — install one side only

Verify installation:
```bash
PYTHONPATH=src python3 -m agent_bridge doctor
```

Uninstall:
```bash
./uninstall.sh          # remove plugin, MCP entries, skills, and hooks
./uninstall.sh --purge  # also remove ~/.agent-bridge/bridge.db
```

## Tools Overview

* **Health & Discovery**: `bridge_health`, `bridge_list_sessions`, `bridge_search_sessions`
* **Reading**: `bridge_read_session` (`summary` / `turns` / `full`), `bridge_read_artifacts`
* **Creation & Messaging**: `bridge_create_session`, `bridge_send_message` (supports Codex `steer_if_busy` & `queue_in_desktop`), `bridge_manage_session` (`fork`, `rename`, `archive`, `unarchive`, `interrupt`, `queue`, `status`)
* **Pairing & Mailbox**: `bridge_link_sessions`, `bridge_post_message`, `bridge_check_inbox`

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

License: [MIT](LICENSE)
