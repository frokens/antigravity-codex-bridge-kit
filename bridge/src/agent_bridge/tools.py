"""MCP tool definitions, routing, and cross-agent safety guardrails."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from agent_bridge import __version__
from agent_bridge.adapters.antigravity import AntigravityAdapter
from agent_bridge.adapters.codex import CodexAdapter
from agent_bridge.config import BridgeConfig, discover_config
from agent_bridge.store import BridgeStore, HopLimitError


def _norm_platform(value: Any, allow_all: bool = False) -> str:
    raw = str(value or "").strip().lower()
    if raw in ("agy", "antigravity", "anti-gravity"):
        return "antigravity"
    if raw in ("cdx", "codex", "openai-codex"):
        return "codex"
    if allow_all and raw in ("all", "both", ""):
        return "all"
    raise ValueError(f"Unsupported platform '{value}'. Expected 'antigravity' or 'codex'.")


class BridgeService:
    """High-level service coordinating Antigravity, Codex, and the shared SQLite mailbox."""

    def __init__(self, config: Optional[BridgeConfig] = None) -> None:
        self.config = config or discover_config()
        self.store = BridgeStore(self.config.db_path, max_hops=self.config.max_hops)
        self.codex = CodexAdapter(self.config, self.store)
        self.antigravity = AntigravityAdapter(self.config, self.store)

    def close(self) -> None:
        self.codex.close()

    def tool_definitions(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "bridge_health",
                "description": (
                    "Check runtime health and connectivity for both Antigravity "
                    "(agentapi, agy CLI, brain directories) and Codex (Desktop App/CLI "
                    "codex binary, app-server JSON-RPC, SQLite stores), plus bridge.db status."
                ),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
            {
                "name": "bridge_list_sessions",
                "description": (
                    "List recent conversations/tasks from Antigravity (Desktop App 2.0, CLI, IDE), "
                    "Codex (Desktop App, CLI, exec), or both. Filters out Codex internal subagents by default."
                ),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex", "all"],
                            "default": "all",
                            "description": "Which platform to list sessions from.",
                        },
                        "cwd": {
                            "type": "string",
                            "description": "Optional workspace path filter.",
                        },
                        "query": {
                            "type": "string",
                            "description": "Optional text search filter across title/preview.",
                        },
                        "limit": {
                            "type": "integer",
                            "default": 20,
                            "minimum": 1,
                            "maximum": 100,
                        },
                        "surface": {
                            "type": "string",
                            "enum": ["all", "app", "cli", "ide"],
                            "default": "all",
                            "description": "Antigravity surface filter (ignored for Codex).",
                        },
                        "include_archived": {
                            "type": "boolean",
                            "default": False,
                            "description": "Include archived Codex threads.",
                        },
                        "include_subagents": {
                            "type": "boolean",
                            "default": False,
                            "description": "Include internal Codex subagent threads.",
                        },
                        "cursor": {
                            "type": "string",
                            "description": "Optional pagination cursor for Codex thread/list.",
                        },
                    },
                },
            },
            {
                "name": "bridge_read_session",
                "description": (
                    "Read conversation turns/content from an Antigravity or Codex session. "
                    "Prefer mode='summary' first to avoid filling context; use 'turns' or 'full' with offset/limit for details."
                ),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex"],
                        },
                        "session_id": {"type": "string"},
                        "mode": {
                            "type": "string",
                            "enum": ["summary", "turns", "full"],
                            "default": "summary",
                        },
                        "offset": {
                            "type": "integer",
                            "default": 0,
                            "minimum": 0,
                        },
                        "limit": {
                            "type": "integer",
                            "default": 15,
                            "minimum": 1,
                            "maximum": 100,
                        },
                        "include_thinking": {
                            "type": "boolean",
                            "default": False,
                            "description": "Include Antigravity thinking blocks when mode='full'.",
                        },
                    },
                    "required": ["platform", "session_id"],
                },
            },
            {
                "name": "bridge_read_artifacts",
                "description": (
                    "List or read Markdown artifacts (implementation_plan.md, task.md, walkthrough.md, scratch/*) "
                    "from an Antigravity session brain directory. Omit filename to list available artifacts."
                ),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "session_id": {"type": "string"},
                        "filename": {
                            "type": "string",
                            "description": "Relative artifact path within the session directory (omit to list).",
                        },
                        "start_line": {
                            "type": "integer",
                            "default": 1,
                            "minimum": 1,
                        },
                        "end_line": {
                            "type": "integer",
                            "default": 400,
                            "minimum": 1,
                        },
                    },
                    "required": ["session_id"],
                },
            },
            {
                "name": "bridge_create_session",
                "description": (
                    "Create a new conversation/task on Antigravity (Desktop App via agentapi or CLI) or Codex "
                    "(Desktop App/CLI via app-server). Supports thinking_level, permission_level presets, and wait=true/false."
                ),
                "annotations": {
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "idempotentHint": False,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "target_platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex"],
                        },
                        "prompt": {"type": "string"},
                        "cwd": {
                            "type": "string",
                            "description": "Workspace directory path for the new session.",
                        },
                        "title": {
                            "type": "string",
                            "description": "Optional human-readable title for the conversation.",
                        },
                        "model": {"type": "string"},
                        "thinking_level": {
                            "type": "string",
                            "enum": ["minimal", "low", "medium", "high", "xhigh", "max", "ultra"],
                            "description": "Reasoning/thinking effort level. Codex maps to effort; Antigravity maps to model tier (flash_lite/flash/pro) or agy --effort.",
                        },
                        "reasoning_summary": {
                            "type": "string",
                            "enum": ["auto", "concise", "detailed", "none"],
                            "description": "For Codex: reasoning summary verbosity.",
                        },
                        "service_tier": {
                            "type": "string",
                            "enum": ["default", "fast", "priority", "flex"],
                            "description": "For Codex: inference speed tier override ('fast' maps to Codex 'priority'). Omit to keep Codex default.",
                        },
                        "permission_level": {
                            "type": "string",
                            "enum": ["read_only", "supervised", "workspace_auto", "full_access"],
                            "default": "supervised",
                            "description": "Unified cross-platform permission preset (read_only, supervised, workspace_auto, full_access).",
                        },
                        "target_surface": {
                            "type": "string",
                            "enum": ["auto", "app", "cli"],
                            "default": "auto",
                            "description": "For Antigravity: 'app' uses agentapi (App 2.0 UI), 'cli' uses agy.",
                        },
                        "sandbox": {
                            "type": "string",
                            "enum": ["read-only", "workspace-write", "danger-full-access"],
                            "description": "For Codex: explicit sandbox override (overrides permission_level preset).",
                        },
                        "approval_policy": {
                            "type": "string",
                            "enum": ["untrusted", "on-request", "never"],
                            "description": "For Codex: explicit approval policy override.",
                        },
                        "approvals_reviewer": {
                            "type": "string",
                            "enum": ["user", "auto_review", "guardian_subagent"],
                            "description": "For Codex: explicit approvals reviewer override.",
                        },
                        "profile": {
                            "type": "string",
                            "description": "For Antigravity agentapi: optional --profile name.",
                        },
                        "wait": {
                            "type": "boolean",
                            "default": True,
                            "description": "Wait up to timeout_sec for the reply, or return immediately with job_id.",
                        },
                        "timeout_sec": {
                            "type": "integer",
                            "minimum": 5,
                            "maximum": 1800,
                        },
                        "link_from_session_id": {
                            "type": "string",
                            "description": "Optional caller session ID to automatically pair with the newly created session.",
                        },
                        "hop_count": {
                            "type": "integer",
                            "default": 0,
                            "minimum": 0,
                            "description": "Current cross-agent forwarding hop depth (circuit breaker).",
                        },
                    },
                    "required": ["target_platform", "prompt"],
                },
            },
            {
                "name": "bridge_send_message",
                "description": (
                    "Send a message or follow-up instruction to an existing Antigravity or Codex conversation. "
                    "Supports thinking_level, permission_level updates, live steering (steer_if_busy), and desktop queue notifications (queue_in_desktop)."
                ),
                "annotations": {
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "idempotentHint": False,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "target_platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex"],
                        },
                        "session_id": {"type": "string"},
                        "message": {"type": "string"},
                        "title": {
                            "type": "string",
                            "description": "Optional title update (used by Antigravity agentapi).",
                        },
                        "model": {"type": "string"},
                        "thinking_level": {
                            "type": "string",
                            "enum": ["minimal", "low", "medium", "high", "xhigh", "max", "ultra"],
                        },
                        "reasoning_summary": {
                            "type": "string",
                            "enum": ["auto", "concise", "detailed", "none"],
                        },
                        "service_tier": {
                            "type": "string",
                            "enum": ["default", "fast", "priority", "flex"],
                            "description": "For Codex: inference speed tier override ('fast' maps to Codex 'priority'). Omit to preserve current tier.",
                        },
                        "permission_level": {
                            "type": "string",
                            "enum": ["read_only", "supervised", "workspace_auto", "full_access"],
                        },
                        "target_surface": {
                            "type": "string",
                            "enum": ["auto", "app", "cli"],
                            "default": "auto",
                        },
                        "wait": {
                            "type": "boolean",
                            "default": True,
                        },
                        "timeout_sec": {
                            "type": "integer",
                            "minimum": 5,
                            "maximum": 1800,
                        },
                        "steer_if_busy": {
                            "type": "boolean",
                            "default": False,
                            "description": "For Codex: inject into an in-progress turn via turn/steer instead of starting a new turn.",
                        },
                        "queue_in_desktop": {
                            "type": "boolean",
                            "default": False,
                            "description": "For Codex: queue message into the Desktop App / local daemon via `codex queue --resume`.",
                        },
                        "sandbox": {
                            "type": "string",
                            "enum": ["read-only", "workspace-write", "danger-full-access"],
                        },
                        "approval_policy": {
                            "type": "string",
                            "enum": ["untrusted", "on-request", "never"],
                        },
                        "approvals_reviewer": {
                            "type": "string",
                            "enum": ["user", "auto_review", "guardian_subagent"],
                        },
                        "hop_count": {
                            "type": "integer",
                            "default": 0,
                            "minimum": 0,
                        },
                    },
                    "required": ["target_platform", "session_id", "message"],
                },
            },
            {
                "name": "bridge_manage_session",
                "description": (
                    "Manage an existing session or poll an async job. "
                    "Codex supports: fork, rename, archive, unarchive, interrupt, queue, status. "
                    "Antigravity supports: status (metadata + last step + async job status)."
                ),
                "annotations": {
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "idempotentHint": False,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "target_platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex"],
                        },
                        "session_id": {"type": "string"},
                        "action": {
                            "type": "string",
                            "enum": [
                                "status",
                                "fork",
                                "rename",
                                "archive",
                                "unarchive",
                                "interrupt",
                                "queue",
                            ],
                        },
                        "title": {"type": "string"},
                        "prompt": {"type": "string"},
                        "turn_id": {"type": "string"},
                        "job_id": {"type": "string"},
                        "wait": {"type": "boolean", "default": True},
                        "timeout_sec": {"type": "integer", "minimum": 5, "maximum": 1800},
                    },
                    "required": ["target_platform", "session_id", "action"],
                },
            },
            {
                "name": "bridge_link_sessions",
                "description": (
                    "Bind an Antigravity conversation ID and a Codex thread ID into a persistent pair for mailbox communication, "
                    "or list existing links when session IDs are omitted."
                ),
                "annotations": {
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "agy_session_id": {"type": "string"},
                        "codex_session_id": {"type": "string"},
                        "label": {"type": "string"},
                        "cwd": {"type": "string"},
                        "list_only": {
                            "type": "boolean",
                            "default": False,
                            "description": "Set true (or omit both IDs) to list existing session links.",
                        },
                    },
                },
            },
            {
                "name": "bridge_post_message",
                "description": (
                    "Post a structured message/notification into the shared SQLite bridge mailbox for the other platform "
                    "(optionally waking up the target live session with notify_live=true). Enforces max_hops circuit breaker."
                ),
                "annotations": {
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "idempotentHint": False,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "recipient_platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex"],
                        },
                        "content": {"type": "string"},
                        "sender_platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex"],
                            "description": "Defaults to BRIDGE_CLIENT_PLATFORM or opposite of recipient_platform.",
                        },
                        "sender_session_id": {"type": "string"},
                        "recipient_session_id": {"type": "string"},
                        "link_id": {"type": "string"},
                        "subject": {"type": "string"},
                        "requires_reply": {"type": "boolean", "default": False},
                        "hop_count": {"type": "integer", "default": 0, "minimum": 0},
                        "reply_to_msg_id": {"type": "string"},
                        "notify_live": {
                            "type": "boolean",
                            "default": False,
                            "description": "Also immediately push a live notification into the recipient conversation.",
                        },
                        "wait_live": {
                            "type": "boolean",
                            "default": False,
                            "description": "When notify_live=true, wait for the recipient turn to finish.",
                        },
                    },
                    "required": ["recipient_platform", "content"],
                },
            },
            {
                "name": "bridge_check_inbox",
                "description": (
                    "Check incoming bridge mailbox messages addressed to this platform or session."
                ),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": False,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "recipient_platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex"],
                            "description": "Defaults to BRIDGE_CLIENT_PLATFORM if configured.",
                        },
                        "session_id": {"type": "string"},
                        "link_id": {"type": "string"},
                        "unread_only": {"type": "boolean", "default": True},
                        "mark_read": {"type": "boolean", "default": True},
                        "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                    },
                },
            },
            {
                "name": "bridge_search_sessions",
                "description": (
                    "Search across Antigravity and/or Codex session titles, prompts, and transcripts."
                ),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "platform": {
                            "type": "string",
                            "enum": ["antigravity", "codex", "all"],
                            "default": "all",
                        },
                        "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
                    },
                    "required": ["query"],
                },
            },
        ]

    def _check_hop_limit(self, hop_count: int) -> None:
        if int(hop_count) >= self.config.max_hops:
            raise HopLimitError(
                f"Cross-agent hop_count={hop_count} reached max_hops={self.config.max_hops}. "
                "Stop automatic forwarding and report the current state to the user."
            )

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = arguments or {}

        if name == "bridge_health":
            self.store.ensure_initialized()
            codex_h = self.codex.health()
            agy_h = self.antigravity.health()
            return {
                "ok": bool(codex_h.get("ok") or agy_h.get("ok")),
                "version": __version__,
                "config": self.config.to_dict(),
                "antigravity": agy_h,
                "codex": codex_h,
                "bridge_db": {
                    "path": str(self.config.db_path),
                    "exists": self.config.db_path.is_file(),
                    "links_count": len(self.store.list_links(limit=200)),
                },
            }

        if name == "bridge_list_sessions":
            plat = _norm_platform(args.get("platform", "all"), allow_all=True)
            cwd = args.get("cwd")
            query = args.get("query")
            limit = int(args.get("limit", 20))
            if plat == "antigravity":
                return self.antigravity.list_sessions(
                    cwd=cwd,
                    query=query,
                    limit=limit,
                    surface=str(args.get("surface", "all")),
                )
            if plat == "codex":
                return self.codex.list_sessions(
                    cwd=cwd,
                    query=query,
                    limit=limit,
                    include_archived=bool(args.get("include_archived", False)),
                    include_subagents=bool(args.get("include_subagents", False)),
                    cursor=args.get("cursor"),
                )
            agy_res = self.antigravity.list_sessions(
                cwd=cwd,
                query=query,
                limit=limit,
                surface=str(args.get("surface", "all")),
            )
            codex_res = self.codex.list_sessions(
                cwd=cwd,
                query=query,
                limit=limit,
                include_archived=bool(args.get("include_archived", False)),
                include_subagents=bool(args.get("include_subagents", False)),
                cursor=args.get("cursor"),
            )
            return {
                "ok": bool(agy_res.get("ok") or codex_res.get("ok")),
                "platform": "all",
                "antigravity": agy_res,
                "codex": codex_res,
            }

        if name == "bridge_read_session":
            plat = _norm_platform(args.get("platform"))
            sid = str(args.get("session_id") or "")
            if not sid:
                raise ValueError("session_id is required")
            mode = str(args.get("mode", "summary"))
            offset = int(args.get("offset", 0))
            limit = int(args.get("limit", 15))
            if plat == "antigravity":
                return self.antigravity.read_session(
                    session_id=sid,
                    mode=mode,
                    offset=offset,
                    limit=limit,
                    include_thinking=bool(args.get("include_thinking", False)),
                )
            return self.codex.read_session(
                session_id=sid,
                mode=mode,
                offset=offset,
                limit=limit,
            )

        if name == "bridge_read_artifacts":
            sid = str(args.get("session_id") or "")
            if not sid:
                raise ValueError("session_id is required")
            return self.antigravity.read_artifacts(
                session_id=sid,
                filename=args.get("filename"),
                start_line=int(args.get("start_line", 1)),
                end_line=int(args.get("end_line", 400)),
            )

        if name == "bridge_create_session":
            hop = int(args.get("hop_count", 0))
            self._check_hop_limit(hop)
            plat = _norm_platform(args.get("target_platform"))
            prompt = str(args.get("prompt") or "")
            cwd = args.get("cwd")
            title = args.get("title")
            model = args.get("model")
            wait = bool(args.get("wait", True))
            timeout_sec = args.get("timeout_sec")

            if plat == "antigravity":
                res = self.antigravity.create_session(
                    prompt=prompt,
                    cwd=cwd,
                    title=title,
                    model=model,
                    target_surface=str(args.get("target_surface", "auto")),
                    permission_level=args.get("permission_level"),
                    thinking_level=args.get("thinking_level"),
                    profile=args.get("profile"),
                    wait=wait,
                    timeout_sec=int(timeout_sec) if timeout_sec is not None else None,
                )
            else:
                res = self.codex.create_session(
                    prompt=prompt,
                    cwd=cwd,
                    title=title,
                    model=model,
                    sandbox=args.get("sandbox"),
                    approval_policy=args.get("approval_policy"),
                    permission_level=args.get("permission_level"),
                    approvals_reviewer=args.get("approvals_reviewer"),
                    thinking_level=args.get("thinking_level"),
                    reasoning_summary=args.get("reasoning_summary"),
                    service_tier=args.get("service_tier"),
                    wait=wait,
                    timeout_sec=int(timeout_sec) if timeout_sec is not None else None,
                )

            payload = res.to_dict()
            link_from = str(args.get("link_from_session_id") or "").strip()
            if res.ok and res.session_id and link_from:
                if plat == "codex":
                    link = self.store.create_or_update_link(
                        agy_session_id=link_from,
                        codex_session_id=res.session_id,
                        label=title,
                        cwd=cwd,
                    )
                else:
                    link = self.store.create_or_update_link(
                        agy_session_id=res.session_id,
                        codex_session_id=link_from,
                        label=title,
                        cwd=cwd,
                    )
                payload["link"] = link
            return payload

        if name == "bridge_send_message":
            hop = int(args.get("hop_count", 0))
            self._check_hop_limit(hop)
            plat = _norm_platform(args.get("target_platform"))
            sid = str(args.get("session_id") or "")
            msg = str(args.get("message") or "")
            wait = bool(args.get("wait", True))
            timeout_sec = args.get("timeout_sec")

            if plat == "antigravity":
                return self.antigravity.send_message(
                    session_id=sid,
                    message=msg,
                    title=args.get("title"),
                    target_surface=str(args.get("target_surface", "auto")),
                    permission_level=args.get("permission_level"),
                    thinking_level=args.get("thinking_level"),
                    wait=wait,
                    timeout_sec=int(timeout_sec) if timeout_sec is not None else None,
                ).to_dict()

            return self.codex.send_message(
                session_id=sid,
                message=msg,
                wait=wait,
                timeout_sec=int(timeout_sec) if timeout_sec is not None else None,
                steer_if_busy=bool(args.get("steer_if_busy", False)),
                queue_in_desktop=bool(args.get("queue_in_desktop", False)),
                approval_policy=args.get("approval_policy"),
                sandbox=args.get("sandbox"),
                permission_level=args.get("permission_level"),
                approvals_reviewer=args.get("approvals_reviewer"),
                thinking_level=args.get("thinking_level"),
                reasoning_summary=args.get("reasoning_summary"),
                model=args.get("model"),
                service_tier=args.get("service_tier"),
            ).to_dict()

        if name == "bridge_manage_session":
            plat = _norm_platform(args.get("target_platform"))
            sid = str(args.get("session_id") or "")
            action = str(args.get("action") or "")
            if plat == "antigravity":
                return self.antigravity.manage_session(
                    session_id=sid,
                    action=action,
                    job_id=args.get("job_id"),
                ).to_dict()
            return self.codex.manage_session(
                session_id=sid,
                action=action,
                title=args.get("title"),
                prompt=args.get("prompt"),
                turn_id=args.get("turn_id"),
                job_id=args.get("job_id"),
                wait=bool(args.get("wait", True)),
                timeout_sec=(
                    int(args["timeout_sec"])
                    if args.get("timeout_sec") is not None
                    else None
                ),
            ).to_dict()

        if name == "bridge_link_sessions":
            agy_id = str(args.get("agy_session_id") or "").strip()
            codex_id = str(args.get("codex_session_id") or "").strip()
            if bool(args.get("list_only", False)) or (not agy_id and not codex_id):
                return {
                    "ok": True,
                    "links": self.store.list_links(
                        session_id=agy_id or codex_id or None
                    ),
                }
            link = self.store.create_or_update_link(
                agy_session_id=agy_id,
                codex_session_id=codex_id,
                label=args.get("label"),
                cwd=args.get("cwd"),
            )
            return {"ok": True, "link": link}

        if name == "bridge_post_message":
            recipient = _norm_platform(args.get("recipient_platform"))
            raw_sender = args.get("sender_platform") or self.config.client_platform
            if raw_sender:
                sender = _norm_platform(raw_sender)
            else:
                sender = "codex" if recipient == "antigravity" else "antigravity"
            hop = int(args.get("hop_count", 0))
            msg_record = self.store.post_message(
                sender_platform=sender,
                recipient_platform=recipient,
                content=str(args.get("content") or ""),
                sender_session_id=args.get("sender_session_id"),
                recipient_session_id=args.get("recipient_session_id"),
                link_id=args.get("link_id"),
                subject=args.get("subject"),
                requires_reply=bool(args.get("requires_reply", False)),
                hop_count=hop,
                reply_to_msg_id=args.get("reply_to_msg_id"),
            )
            result: Dict[str, Any] = {"ok": True, "message": msg_record}

            if bool(args.get("notify_live", False)):
                target_sid = msg_record.get("recipient_session_id") or ""
                if not target_sid:
                    result["live_notification"] = {
                        "ok": False,
                        "error": "notify_live=true requires recipient_session_id or a valid link_id.",
                    }
                else:
                    subj_line = (
                        f"Subject: {msg_record['subject']}\n"
                        if msg_record.get("subject")
                        else ""
                    )
                    notice = (
                        f"[Bridge Notice | link={msg_record.get('link_id') or '-'} "
                        f"| msg={msg_record['msg_id']} | hop={hop + 1}/{self.config.max_hops}]\n"
                        f"From: {sender} ({msg_record.get('sender_session_id') or 'unknown'})\n"
                        f"{subj_line}\n{msg_record['content']}"
                    )
                    wait_live = bool(args.get("wait_live", False))
                    if recipient == "antigravity":
                        live_res = self.antigravity.send_message(
                            session_id=target_sid,
                            message=notice,
                            wait=wait_live,
                        ).to_dict()
                    else:
                        live_res = self.codex.send_message(
                            session_id=target_sid,
                            message=notice,
                            wait=wait_live,
                        ).to_dict()
                    result["live_notification"] = live_res
            return result

        if name == "bridge_check_inbox":
            raw_recipient = (
                args.get("recipient_platform") or self.config.client_platform
            )
            if not raw_recipient:
                raise ValueError(
                    "recipient_platform is required (or set BRIDGE_CLIENT_PLATFORM)."
                )
            recipient = _norm_platform(raw_recipient)
            items = self.store.check_inbox(
                recipient_platform=recipient,
                session_id=args.get("session_id"),
                link_id=args.get("link_id"),
                unread_only=bool(args.get("unread_only", True)),
                mark_read=bool(args.get("mark_read", True)),
                limit=int(args.get("limit", 20)),
            )
            return {
                "ok": True,
                "recipient_platform": recipient,
                "count": len(items),
                "messages": items,
            }

        if name == "bridge_search_sessions":
            query = str(args.get("query") or "").strip()
            if not query:
                raise ValueError("query is required")
            plat = _norm_platform(args.get("platform", "all"), allow_all=True)
            limit = int(args.get("limit", 10))
            if plat == "antigravity":
                return self.antigravity.search_sessions(query=query, limit=limit)
            if plat == "codex":
                return self.codex.search_sessions(query=query, limit=limit)
            return {
                "ok": True,
                "platform": "all",
                "query": query,
                "antigravity": self.antigravity.search_sessions(
                    query=query, limit=limit
                ),
                "codex": self.codex.search_sessions(query=query, limit=limit),
            }

        raise ValueError(f"Unknown tool: {name}")
