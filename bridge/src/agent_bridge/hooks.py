"""Fast lifecycle hooks for Antigravity (PreInvocation) and Codex (UserPromptSubmit)."""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, List, Optional

from agent_bridge.config import BridgeConfig, discover_config
from agent_bridge.store import BridgeStore


def _extract_session_id(payload: Dict[str, Any]) -> Optional[str]:
    for key in (
        "conversationId",
        "conversation_id",
        "threadId",
        "thread_id",
        "session_id",
        "sessionId",
    ):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _format_notice(platform: str, unread: Dict[str, Any]) -> str:
    count = int(unread.get("count", 0))
    previews = unread.get("previews") or []
    other = "Codex" if platform == "antigravity" else "Antigravity"
    lines = [
        f"[agent-bridge] You have {count} unread mailbox message(s) from {other}. "
        f"Call `bridge_check_inbox` to read full details."
    ]
    for item in previews[:3]:
        subj = f" ({item['subject']})" if item.get("subject") else ""
        lines.append(
            f"- {item['msg_id']} [hop {item['hop_count']}]{subj}: {item['snippet']}"
        )
    return "\n".join(lines)


def _format_policy_reminder(policy: Dict[str, Any]) -> str:
    perm = str(policy.get("permission_level") or "supervised").strip().lower()
    allowed_cwd = str(policy.get("allowed_cwd") or "").strip()
    if perm == "read_only":
        base = (
            "[agent-bridge policy] Session permission_level=read_only: inspect and analyze only; "
            "do NOT edit files or execute mutating commands."
        )
        if allowed_cwd:
            return f"{base} Workspace scope: {allowed_cwd}."
        return base
    if allowed_cwd:
        return (
            f"[agent-bridge policy] Session permission_level={perm}: "
            f"keep work scoped to workspace '{allowed_cwd}'."
        )
    return ""


def build_hook_output(
    platform: str,
    stdin_text: str,
    config: Optional[BridgeConfig] = None,
) -> Dict[str, Any]:
    plat = platform.strip().lower()
    if plat not in ("antigravity", "codex"):
        return {}

    payload: Dict[str, Any] = {}
    raw = (stdin_text or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {}

    cfg = config or discover_config()
    store = BridgeStore(cfg.db_path, max_hops=cfg.max_hops)
    session_id = _extract_session_id(payload)

    if plat == "antigravity":
        notices: List[str] = []
        if session_id:
            policy = store.get_session_policy("antigravity", session_id)
            if policy:
                policy_note = _format_policy_reminder(policy)
                if policy_note:
                    notices.append(policy_note)
        unread = store.count_unread("antigravity", session_id=session_id)
        if int(unread.get("count", 0)) > 0:
            notices.append(_format_notice("antigravity", unread))
        if not notices:
            return {}
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": "\n\n".join(notices),
                    }
                }
            ]
        }

    unread = store.count_unread("codex", session_id=session_id)
    if int(unread.get("count", 0)) <= 0:
        return {}

    notice = _format_notice("codex", unread)
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": notice,
        }
    }


def run_hook(platform: str, stdin_text: Optional[str] = None) -> int:
    try:
        raw = sys.stdin.read() if stdin_text is None else stdin_text
        out = build_hook_output(platform=platform, stdin_text=raw)
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception as exc:
        print(f"[agent-bridge] Hook fallback on error: {exc}", file=sys.stderr)
        sys.stdout.write("{}\n")
        sys.stdout.flush()
    return 0
