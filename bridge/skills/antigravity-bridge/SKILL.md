---
name: antigravity-bridge
description: >-
  Use this skill when the user asks to inspect, read, search, create, continue,
  or notify conversations, tasks, or artifacts in Google Antigravity (Desktop App
  2.0, agy CLI, or IDE), or exchange mailbox messages via the agent-bridge MCP server.
---

# Antigravity Bridge Playbook (for Codex)

You are connected to Google Antigravity (Desktop App 2.0, `agy` CLI, and IDE)
through the `agent-bridge` MCP tools (`bridge_*`). Follow this workflow so
cross-agent reads stay fast and concise and UI conversations work smoothly.

## 1. Discovering & Reading Antigravity Tasks (Artifacts First!)

1. List recent Antigravity sessions across `app`, `cli`, and `ide`:
   * `bridge_list_sessions(platform="antigravity", limit=20)` (or `surface="app"`).
2. **ALWAYS check Artifacts BEFORE reading full transcripts**:
   * Antigravity sessions store structured Markdown documents (`implementation_plan.md`,
     `task.md`, `walkthrough.md`, `scratch/*`) that are far denser than raw logs.
   * Call `bridge_read_artifacts(session_id="<id>")` first to list artifacts,
     then `bridge_read_artifacts(session_id="<id>", filename="implementation_plan.md")`
     with line ranges (`start_line`, `end_line`) to read only what you need.
3. Read conversation history incrementally:
   * Start with `bridge_read_session(platform="antigravity", session_id="<id>", mode="summary")`.
   * Only escalate to `mode="turns"` or `mode="full"` (which lazily expands
     `transcript_full.jsonl` entries) with `offset`/`limit` when exact step data
     is required.

## 2. Creating & Messaging Antigravity Conversations

1. **Create a new Antigravity conversation**:
   * `bridge_create_session(target_platform="antigravity", prompt="...", cwd="<repo>", title="...", thinking_level="medium", permission_level="supervised", target_surface="auto", wait=true)`
   * When `target_surface="auto"` (or `"app"`), the bridge calls `agentapi new-conversation`,
     creating a real conversation directly in the **Antigravity 2.0 Desktop App**.
     If `agentapi` is unavailable and `"auto"` is used, it falls back to `agy` CLI.
   * **Thinking level (`thinking_level`)**: maps `"minimal"`/`"low"` -> `flash_lite`,
     `"medium"` -> `flash`, `"high"`/`"xhigh"`/`"max"`/`"ultra"` -> `pro`
     (or `agy --effort low|medium|high`, customizable via `~/.agent-bridge/config.json`'s
     `antigravity_thinking_models`). Pass explicit `model` or `profile` if needed.
   * **Permission level (`permission_level`)**:
     * `"read_only"`: automatically attaches `--profile=bridge-readonly`
       (installed from `agents/bridge-readonly.md`, restricting tools to
       `[read_file, search_web]`, with automatic retry without `--profile` if
       unsupported) + `session_policies` + `PreInvocation` reminder (when
       `--with-hooks` is enabled) + policy header; `agy --mode plan --sandbox` on CLI.
     * `"supervised"` (default): standard confirmation and sandbox rules; `agy --sandbox` on CLI.
     * `"workspace_auto"`: scopes prompts and `PreInvocation` reminders to `cwd`;
       `agy --mode accept-edits --sandbox` on CLI.
     * `"full_access"`: no bridge restriction header (Antigravity's own `Deny > Ask > Allow` rules still win); `agy --dangerously-skip-permissions` on CLI.
   * Always pass `cwd` so the new Antigravity session knows which repository to
     inspect (and `workspace_auto` knows the allowed directory), and set
     `wait=false` for long tasks (poll later with
     `bridge_manage_session(target_platform="antigravity", session_id="<id>", action="status", job_id="<job_id>")`).
2. **Notify or follow up inside an existing Antigravity conversation**:
   * `bridge_send_message(target_platform="antigravity", session_id="<id>", message="...", wait=false)`
   * For Antigravity App 2.0 sessions, this injects your message via
     `agentapi send-message` directly into the conversation UI. Use `wait=false`
     when sending pure notifications or handoffs where you don't need to block.
3. **Note on Antigravity lifecycle actions**:
   * `bridge_manage_session` for Antigravity supports `action="status"`
     (returns `agentapi` metadata, latest transcript step, and async job result).
     Actions like `archive`/`fork`/`rename` are Codex-only.

## 3. Pairing & Async Mailbox (`bridge_link_sessions` / `bridge_post_message`)

* Pair your current Codex thread with an Antigravity conversation using
  `bridge_link_sessions(agy_session_id="<agy_id>", codex_session_id="<codex_id>", label="...", cwd="...")`.
* Post async notes or review findings via `bridge_post_message(recipient_platform="antigravity", link_id=..., content=...)` with tiered notification discipline:
  * **Routine updates (`notify_live=false`, default)**: keep daily progress heartbeats, sub-step status, ordinary internal rework, and non-urgent logs in the shared SQLite mailbox without interrupting the peer conversation.
  * **Immediate wake-up (`notify_live=true, wait_live=false, hop_count=0`)**: use ONLY for stage/milestone/experiment completions, blockers/errors/anomalies/drift risks, or necessary discussions and user decision gates. Never set `notify_live=true` for every routine step, and always respect `max_hops`.
* Check messages addressed to Codex with `bridge_check_inbox(recipient_platform="codex")`.

## 4. Guardrails (Must Follow)

1. **Circuit breaker (`hop_count`)**: Respect `max_hops` (default 3). Do not
   automatically bounce messages back and forth once the hop limit is reached;
   report the summary to the user instead.
2. **Avoid simultaneous edits to the same files**: Coordinate file ownership
   explicitly or use a separate `git worktree` before asking Antigravity to write
   code while Codex also has write permissions on the same repository.
3. **Never transmit secrets**: Do not include API keys, bearer tokens, or private
   credentials in cross-agent prompts or mailbox messages.
