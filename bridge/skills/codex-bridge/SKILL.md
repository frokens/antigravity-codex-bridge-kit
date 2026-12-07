---
name: codex-bridge
description: >-
  Use this skill when the user asks to inspect, read, search, create, continue,
  steer, queue, or coordinate conversations and tasks with OpenAI Codex (both the
  Codex Desktop App and Codex CLI), or send/check cross-agent mailbox messages
  via the agent-bridge MCP server.
---

# Codex Bridge Playbook (for Antigravity)

You are connected to OpenAI Codex (Desktop App + CLI) through the `agent-bridge`
MCP tools (`bridge_*`). Use this workflow to discover, read, delegate, notify,
and coordinate cleanly without wasting context or triggering infinite loops.

## 1. Discovering & Reading Codex Tasks

1. Start with `bridge_list_sessions(platform="codex", cwd="<optional>", limit=20)`.
   * Internal Codex subagents (e.g., guardian reviews, spawned child agents) are
     filtered out by default so you see real user tasks. Set
     `include_subagents=true` only when debugging subagent internals.
2. When reading a thread, **always start with `mode="summary"`**:
   * `bridge_read_session(platform="codex", session_id="<id>", mode="summary")`
   * Only request `mode="turns"` or `mode="full"` with `offset`/`limit` when you
     need exact tool calls, command arguments, or edited file lists.
3. To find past work by topic across titles and previews, call
   `bridge_search_sessions(platform="codex", query="<keywords>")`.

## 2. Creating Tasks & Delegating Work to Codex

When calling `bridge_create_session(target_platform="codex", ...)`:

* **Always pass `cwd`** explicitly so Codex operates in the intended project.
* **Always give a concise `title`** (e.g., `"[Review] Auth middleware"`) so it
  stays recognizable in the Codex Desktop App sidebar.
* **Set `thinking_level` consciously** (`minimal | low | medium | high | xhigh | max | ultra`):
  * Use `"low"` or `"medium"` for quick reviews/summaries, `"high"` for coding/debugging,
    and `"xhigh"`/`"max"` for deep architecture or hard bug hunts.
  * Optionally pass `reasoning_summary="concise"` (or `"detailed"` / `"auto"`).
* **Choose `permission_level`** (unified 4-tier preset):
  * `"read_only"`: `sandbox="read-only"`, `approval_policy="never"` (best for code reviews & audits).
  * `"supervised"` (default): `sandbox="workspace-write"`, `approval_policy="on-request"`.
  * `"workspace_auto"`: `sandbox="workspace-write"`, `approvals_reviewer="auto_review"` (risk-based auto-review subagent).
  * `"full_access"`: `sandbox="danger-full-access"`, `approval_policy="never"` (use only when explicitly needed).
  * Note: You can still override individual `sandbox`, `approval_policy`, or
    `approvals_reviewer` parameters when fine-grained control is needed. In
    headless turns with `approval_policy="on-request"`, unapproved escalations are
    safely declined rather than deadlocking.
* **Use `wait=false` for long tasks (>60s)**:
  * Poll progress later with
    `bridge_manage_session(target_platform="codex", session_id="<id>", action="status", job_id="<job_id>")`.
* **Auto-pair conversations** when collaborating across platforms by passing
  `link_from_session_id="<your_antigravity_conversation_id>"`.

## 3. Messaging, Steering & Notifying Open Codex Conversations

`bridge_send_message(target_platform="codex", session_id="<id>", message="...")`
supports three modes:

1. **Normal follow-up turn** (default): resumes the thread and starts a new turn.
2. **Live mid-turn steering (`steer_if_busy=true`)**: if Codex is currently
   executing a turn, injects your guidance into the active turn via `turn/steer`
   without interrupting it.
3. **Desktop queue notification (`queue_in_desktop=true`)**: uses
   `codex queue --thread <id> --message <msg> --resume` to push a queued message
   and surface the thread cleanly in the Codex Desktop App.

## 4. Managing Codex Threads

Use `bridge_manage_session(target_platform="codex", session_id="<id>", action=...)`:
* `fork`: branch an existing conversation (optionally pass `title` and `prompt`).
* `rename`: update the sidebar title (`title="..."`).
* `archive` / `unarchive`: keep the user's sidebar tidy after temporary jobs.
* `interrupt`: stop a runaway active turn.
* `status`: inspect thread status and async `job_id` completion result.

## 5. Pairing & Async Mailbox (`bridge_link_sessions` / `bridge_post_message`)

* Pair two ongoing chats once with `bridge_link_sessions(agy_session_id, codex_session_id, label, cwd)`.
* Post handoff notes or completion notices via `bridge_post_message(recipient_platform="codex", link_id=..., content=...)` with tiered notification discipline:
  * **Routine updates (`notify_live=false`, default)**: keep daily progress notes, intermediate handoffs, and non-urgent records in the shared SQLite mailbox without waking the peer conversation.
  * **Immediate wake-up (`notify_live=true, wait_live=false, hop_count=0`)**: use ONLY for stage/milestone completions, blockers/errors/anomalies/drift risks, or necessary discussions and user decision gates. Avoid waking the peer on every routine step, and always respect `max_hops`.
* Check messages addressed to you with `bridge_check_inbox(recipient_platform="antigravity")`.

## 6. Guardrails (Must Follow)

1. **Circuit breaker (`hop_count`)**: Never exceed `max_hops` (default 3). When
   receiving a bridged notice with `hop_count >= max_hops - 1`, summarize results
   to the human user instead of sending another automated cross-agent turn.
2. **No concurrent writes to the same working tree**: Never let Antigravity and
   Codex edit the same repository files simultaneously. Keep one side read-only
   or put the delegating worker in a separate `git worktree`.
3. **Never share raw secrets**: Do not paste API keys, tokens, or `.env` values
   into cross-agent prompts or mailbox notes.
