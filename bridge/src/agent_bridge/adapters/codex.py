"""OpenAI Codex adapter (Desktop App + CLI via codex app-server, queue, exec, SQLite)."""

from __future__ import annotations

import json
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from agent_bridge import __version__
from agent_bridge.adapters.base import (
    ActionResult,
    SessionDetail,
    SessionSummary,
    TurnSummary,
    timestamp_to_iso,
    truncate_text,
)
from agent_bridge.config import BridgeConfig, find_latest_codex_sqlite
from agent_bridge.store import BridgeStore

TOP_LEVEL_SOURCE_KINDS = ["cli", "vscode", "exec", "appServer"]
ACTIVE_TURN_STATUSES = {"inprogress", "running", "active", "pending"}

PERMISSION_PRESETS: Dict[str, Tuple[str, str, str]] = {
    "read_only": ("read-only", "never", "user"),
    "supervised": ("workspace-write", "on-request", "user"),
    "workspace_auto": ("workspace-write", "on-request", "auto_review"),
    "full_access": ("danger-full-access", "never", "user"),
}
CODEX_THINKING_LEVELS: Dict[str, str] = {
    "minimal": "low",
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "xhigh",
    "max": "max",
    "ultra": "ultra",
}
VALID_REASONING_SUMMARIES = {"auto", "concise", "detailed", "none"}
CODEX_SERVICE_TIERS: Dict[str, str] = {
    "default": "default",
    "priority": "priority",
    "fast": "priority",
    "flex": "flex",
}


def _resolve_codex_permissions(
    permission_level: Optional[str] = None,
    sandbox: Optional[str] = None,
    approval_policy: Optional[str] = None,
    approvals_reviewer: Optional[str] = None,
) -> Tuple[str, str, str, str]:
    eff_level = (permission_level or "").strip().lower()
    if eff_level:
        if eff_level not in PERMISSION_PRESETS:
            raise ValueError(
                f"Unsupported permission_level '{permission_level}'. "
                f"Expected one of: {', '.join(PERMISSION_PRESETS.keys())}."
            )
        base_sandbox, base_approval, base_reviewer = PERMISSION_PRESETS[eff_level]
    else:
        base_sandbox, base_approval, base_reviewer = PERMISSION_PRESETS["supervised"]
        eff_level = "supervised"

    final_sandbox = (sandbox or "").strip() or base_sandbox
    final_approval = (approval_policy or "").strip() or base_approval
    final_reviewer = (approvals_reviewer or "").strip() or base_reviewer
    if not permission_level:
        if final_sandbox == "read-only":
            eff_level = "read_only"
        elif final_sandbox == "danger-full-access" and final_approval == "never":
            eff_level = "full_access"
        elif final_reviewer in ("auto_review", "guardian_subagent"):
            eff_level = "workspace_auto"
    return eff_level, final_sandbox, final_approval, final_reviewer


def _resolve_codex_thinking(
    thinking_level: Optional[str] = None,
    reasoning_summary: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    norm_tl = (thinking_level or "").strip().lower() or None
    effort: Optional[str] = None
    if norm_tl:
        if norm_tl not in CODEX_THINKING_LEVELS:
            raise ValueError(
                f"Unsupported thinking_level '{thinking_level}'. "
                f"Expected one of: {', '.join(CODEX_THINKING_LEVELS.keys())}."
            )
        effort = CODEX_THINKING_LEVELS[norm_tl]

    norm_summary = (reasoning_summary or "").strip().lower() or None
    if norm_summary and norm_summary not in VALID_REASONING_SUMMARIES:
        raise ValueError(
            f"Unsupported reasoning_summary '{reasoning_summary}'. "
            f"Expected one of: {', '.join(sorted(VALID_REASONING_SUMMARIES))}."
        )
    return norm_tl, effort, norm_summary


def _resolve_codex_service_tier(
    service_tier: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    norm_tier = (service_tier or "").strip().lower() or None
    if not norm_tier:
        return None, None
    if norm_tier not in CODEX_SERVICE_TIERS:
        raise ValueError(
            f"Unsupported service_tier '{service_tier}'. "
            f"Expected one of: {', '.join(CODEX_SERVICE_TIERS.keys())}."
        )
    return norm_tier, CODEX_SERVICE_TIERS[norm_tier]


def _default_cwd(cwd: Optional[str]) -> str:
    if cwd and cwd.strip():
        return os.path.abspath(os.path.expanduser(cwd.strip()))
    current = os.getcwd()
    if current and current != "/":
        return current
    return str(Path.home())


def _is_subagent_source(source_val: Any) -> bool:
    if isinstance(source_val, dict):
        return "subagent" in source_val or "subAgent" in source_val
    if isinstance(source_val, str):
        stripped = source_val.strip()
        if stripped.startswith("{") and "subagent" in stripped.lower():
            return True
        if stripped.lower().startswith("subagent"):
            return True
    return False


def _infer_codex_surface(thread_obj: Dict[str, Any]) -> str:
    originator = str(thread_obj.get("originator") or "").lower()
    source = str(thread_obj.get("source") or "").lower()
    if "desktop" in originator or source == "vscode":
        return "desktop"
    if source == "cli":
        return "cli"
    if source == "exec":
        return "exec"
    if "appserver" in source.lower():
        return "app-server"
    return source or "codex"


def _format_status(status_val: Any) -> str:
    if isinstance(status_val, dict):
        return str(status_val.get("type") or status_val.get("status") or "")
    return str(status_val or "")


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text") or block.get("content") or ""
                if isinstance(text, str) and text:
                    parts.append(text)
        return "\n".join(parts)
    if isinstance(content, dict):
        text = content.get("text") or content.get("content") or ""
        if isinstance(text, str):
            return text
    return ""


def _parse_codex_turn(
    index: int, turn_obj: Dict[str, Any], mode: str = "summary"
) -> TurnSummary:
    items = turn_obj.get("items") or []
    user_parts: List[str] = []
    assistant_parts: List[str] = []
    tools_used: List[str] = []
    files_changed: List[str] = []
    formatted_items: List[Dict[str, Any]] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        itype = str(item.get("type") or "")
        if itype == "userMessage":
            txt = _extract_content_text(item.get("content"))
            if txt:
                user_parts.append(txt)
            if mode == "full":
                formatted_items.append(
                    {"type": itype, "text": truncate_text(txt, 6000)}
                )
        elif itype == "agentMessage":
            txt = item.get("text")
            if not isinstance(txt, str):
                txt = _extract_content_text(item.get("content"))
            if txt:
                assistant_parts.append(txt)
            if mode == "full":
                formatted_items.append(
                    {
                        "type": itype,
                        "phase": item.get("phase"),
                        "text": truncate_text(txt or "", 6000),
                    }
                )
        elif itype == "commandExecution":
            cmd = str(item.get("command") or item.get("cmd") or "")
            tools_used.append(f"cmd: {truncate_text(cmd, 100)}" if cmd else "commandExecution")
            if mode == "full":
                out = str(
                    item.get("aggregatedOutput")
                    or item.get("output")
                    or item.get("stdout")
                    or ""
                )
                formatted_items.append(
                    {
                        "type": itype,
                        "command": cmd,
                        "status": item.get("status"),
                        "exitCode": item.get("exitCode"),
                        "output": truncate_text(out, 6000),
                    }
                )
        elif itype == "fileChange":
            changes = item.get("changes") or item.get("files") or []
            paths: List[str] = []
            if isinstance(changes, list):
                for ch in changes:
                    if isinstance(ch, dict) and ch.get("path"):
                        p = str(ch["path"])
                        paths.append(p)
                        if p not in files_changed:
                            files_changed.append(p)
            tools_used.append(
                f"fileChange: {', '.join(paths[:5])}" if paths else "fileChange"
            )
            if mode == "full":
                formatted_items.append(
                    {
                        "type": itype,
                        "paths": paths,
                        "status": item.get("status"),
                    }
                )
        elif itype == "mcpToolCall":
            server = item.get("server") or ""
            tool = item.get("tool") or ""
            label = f"mcp:{server}/{tool}" if server or tool else "mcpToolCall"
            tools_used.append(label)
            if mode == "full":
                formatted_items.append(
                    {
                        "type": itype,
                        "server": server,
                        "tool": tool,
                        "status": item.get("status"),
                        "arguments": truncate_text(
                            json.dumps(item.get("arguments"), ensure_ascii=False)
                            if item.get("arguments") is not None
                            else "",
                            2000,
                        ),
                    }
                )
        elif itype in ("webSearch", "collabAgentToolCall", "subAgentActivity"):
            tools_used.append(itype)
            if mode == "full":
                formatted_items.append(
                    {
                        "type": itype,
                        "summary": truncate_text(
                            json.dumps(item, ensure_ascii=False), 2000
                        ),
                    }
                )

    max_len = 1500 if mode == "summary" else (3000 if mode == "turns" else 6000)
    user_text = truncate_text("\n".join(user_parts).strip(), max_len)
    assistant_text = truncate_text("\n\n".join(assistant_parts).strip(), max_len)

    return TurnSummary(
        index=index,
        turn_id=str(turn_obj.get("id") or ""),
        status=_format_status(turn_obj.get("status")),
        started_at=timestamp_to_iso(turn_obj.get("startedAt")),
        completed_at=timestamp_to_iso(turn_obj.get("completedAt")),
        user_text=user_text,
        assistant_text=assistant_text,
        tools_used=tools_used[:30],
        files_changed=files_changed[:30],
        items=formatted_items if mode == "full" else [],
    )


class _TurnWaiter:
    def __init__(self, thread_id: str, turn_id: Optional[str] = None) -> None:
        self.thread_id = thread_id
        self.turn_id = turn_id
        self.event = threading.Event()
        self.completed_turn: Optional[Dict[str, Any]] = None
        self.approval_warnings: List[str] = []


class CodexAppServerClient:
    """Thread-safe JSON-RPC 2.0 client managing a `codex app-server` subprocess."""

    def __init__(self, codex_bin: str) -> None:
        self.codex_bin = codex_bin
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._initialized = False
        self._next_id = 1
        self._pending: Dict[int, Tuple[threading.Event, Dict[str, Any]]] = {}
        self._turn_waiters: List[_TurnWaiter] = []
        self._active_turns: Dict[str, str] = {}
        self._stderr_tail: Deque[str] = deque(maxlen=50)

    def is_alive(self) -> bool:
        with self._lock:
            return (
                self._proc is not None
                and self._proc.poll() is None
                and self._initialized
            )

    def ensure_started(self) -> None:
        with self._lock:
            if self.is_alive():
                return
            self.stop()
            proc = subprocess.Popen(
                [self.codex_bin, "app-server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self._proc = proc
            self._initialized = False

            reader = threading.Thread(
                target=self._read_stdout_loop,
                args=(proc,),
                name="codex-app-server-stdout",
                daemon=True,
            )
            err_reader = threading.Thread(
                target=self._read_stderr_loop,
                args=(proc,),
                name="codex-app-server-stderr",
                daemon=True,
            )
            reader.start()
            err_reader.start()

            init_res = self._raw_request(
                "initialize",
                {
                    "clientInfo": {
                        "name": "antigravity-codex-bridge",
                        "version": __version__,
                    },
                    "capabilities": {},
                },
                timeout=15.0,
            )
            if not isinstance(init_res, dict):
                raise RuntimeError("Invalid initialize response from codex app-server")
            self.notify("initialized")
            self._initialized = True

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._initialized = False
            if proc is not None:
                for stream in (proc.stdin,):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
            self._fail_all_pending("codex app-server stopped")

    def _fail_all_pending(self, reason: str) -> None:
        with self._state_lock:
            for ev, box in self._pending.values():
                box["error"] = {"message": reason}
                ev.set()
            self._pending.clear()

    def _send_line(self, payload: Dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._write_lock:
            proc = self._proc
            if proc is None or proc.stdin is None or proc.poll() is not None:
                raise RuntimeError("codex app-server process is not running")
            proc.stdin.write(line)
            proc.stdin.flush()

    def notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._send_line(msg)

    def _raw_request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: float = 30.0,
    ) -> Any:
        with self._state_lock:
            req_id = self._next_id
            self._next_id += 1
            ev = threading.Event()
            box: Dict[str, Any] = {}
            self._pending[req_id] = (ev, box)

        msg: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params if params is not None else {},
        }
        try:
            self._send_line(msg)
        except Exception:
            with self._state_lock:
                self._pending.pop(req_id, None)
            raise

        if not ev.wait(timeout=timeout):
            with self._state_lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(
                f"codex app-server request '{method}' timed out after {timeout}s"
            )

        if "error" in box:
            err = box["error"]
            if isinstance(err, dict):
                raise RuntimeError(
                    f"codex app-server '{method}' failed: {err.get('message', err)}"
                )
            raise RuntimeError(f"codex app-server '{method}' failed: {err}")
        return box.get("result")

    def request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: float = 30.0,
    ) -> Any:
        self.ensure_started()
        return self._raw_request(method, params=params, timeout=timeout)

    def register_turn_waiter(
        self, thread_id: str, turn_id: Optional[str] = None
    ) -> _TurnWaiter:
        waiter = _TurnWaiter(thread_id=thread_id, turn_id=turn_id)
        with self._state_lock:
            self._turn_waiters.append(waiter)
        return waiter

    def unregister_turn_waiter(self, waiter: _TurnWaiter) -> None:
        with self._state_lock:
            if waiter in self._turn_waiters:
                self._turn_waiters.remove(waiter)

    def get_active_turn_id(self, thread_id: str) -> Optional[str]:
        with self._state_lock:
            return self._active_turns.get(thread_id)

    def _read_stderr_loop(self, proc: subprocess.Popen[str]) -> None:
        if proc.stderr is None:
            return
        try:
            while True:
                line = proc.stderr.readline()
                if not line:
                    break
                stripped = line.strip()
                if stripped:
                    self._stderr_tail.append(stripped)
        except Exception:
            pass

    def _read_stdout_loop(self, proc: subprocess.Popen[str]) -> None:
        if proc.stdout is None:
            return
        try:
            while True:
                line = proc.stdout.readline()
                if not line:
                    break
                raw = line.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                self._dispatch_incoming(msg)
        except Exception as exc:
            self._fail_all_pending(f"app-server reader error: {exc}")
        finally:
            stderr_msg = " | ".join(list(self._stderr_tail)[-5:])
            self._fail_all_pending(
                f"codex app-server closed ({stderr_msg or 'EOF'})"
            )

    def _dispatch_incoming(self, msg: Dict[str, Any]) -> None:
        has_id = "id" in msg and msg["id"] is not None
        has_method = isinstance(msg.get("method"), str)

        if has_id and not has_method:
            req_id = msg["id"]
            with self._state_lock:
                entry = self._pending.pop(req_id, None)
            if entry is not None:
                ev, box = entry
                if "error" in msg and msg["error"] is not None:
                    box["error"] = msg["error"]
                else:
                    box["result"] = msg.get("result")
                ev.set()
            return

        if has_id and has_method:
            self._handle_server_request(msg)
            return

        if has_method:
            self._handle_notification(msg["method"], msg.get("params") or {})

    def _handle_server_request(self, msg: Dict[str, Any]) -> None:
        req_id = msg["id"]
        method = str(msg.get("method") or "")
        params = msg.get("params") or {}
        thread_id = str(params.get("threadId") or "")

        with self._state_lock:
            for w in self._turn_waiters:
                if not thread_id or w.thread_id == thread_id:
                    w.approval_warnings.append(method)

        if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            reply: Dict[str, Any] = {"id": req_id, "result": {"decision": "decline"}}
        elif method == "item/permissions/requestApproval":
            reply = {"id": req_id, "result": {"permissions": {}, "scope": "turn"}}
        elif method == "mcpServer/elicitation/request":
            reply = {"id": req_id, "result": {"action": "decline", "content": None}}
        elif method == "item/tool/requestUserInput":
            reply = {"id": req_id, "result": {"answers": {}}}
        elif method == "item/tool/call":
            reply = {
                "id": req_id,
                "result": {
                    "contentItems": [
                        {
                            "type": "inputText",
                            "text": "Dynamic client tool calls are not supported inside headless bridge turns.",
                        }
                    ],
                    "success": False,
                },
            }
        else:
            reply = {
                "id": req_id,
                "error": {
                    "code": -32601,
                    "message": f"Unsupported server request '{method}' in antigravity-codex-bridge",
                },
            }

        try:
            self._send_line(reply)
        except Exception as exc:
            print(
                f"[agent-bridge] Failed responding to server request {method}: {exc}",
                file=sys.stderr,
            )

    def _handle_notification(self, method: str, params: Dict[str, Any]) -> None:
        thread_id = str(params.get("threadId") or "")
        turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
        turn_id = str(turn.get("id") or params.get("turnId") or "")

        if method == "turn/started" and thread_id and turn_id:
            with self._state_lock:
                self._active_turns[thread_id] = turn_id
        elif method == "turn/completed" and thread_id:
            with self._state_lock:
                self._active_turns.pop(thread_id, None)
                matched = [
                    w
                    for w in self._turn_waiters
                    if w.thread_id == thread_id
                    and (not w.turn_id or not turn_id or w.turn_id == turn_id)
                ]
            for w in matched:
                w.completed_turn = turn or params
                w.event.set()


class CodexAdapter:
    """Unified adapter for Codex Desktop App and Codex CLI."""

    def __init__(self, config: BridgeConfig, store: BridgeStore) -> None:
        self.config = config
        self.store = store
        self._client_lock = threading.Lock()
        self._client: Optional[CodexAppServerClient] = None
        self._bg_threads: List[threading.Thread] = []

    def _get_client(self) -> Optional[CodexAppServerClient]:
        if not self.config.codex_bin:
            return None
        with self._client_lock:
            if self._client is None or self._client.codex_bin != self.config.codex_bin:
                self._client = CodexAppServerClient(self.config.codex_bin)
            return self._client

    def close(self) -> None:
        with self._client_lock:
            if self._client is not None:
                self._client.stop()

    def health(self) -> Dict[str, Any]:
        codex_bin = self.config.codex_bin
        state_db = find_latest_codex_sqlite(self.config.codex_home, "state")
        history_db = find_latest_codex_sqlite(
            self.config.codex_home, "thread_history"
        )
        result: Dict[str, Any] = {
            "ok": False,
            "codex_bin": codex_bin,
            "version": "",
            "app_server_ok": False,
            "codex_home": str(self.config.codex_home),
            "codex_home_exists": self.config.codex_home.is_dir(),
            "state_db": str(state_db) if state_db else None,
            "history_db": str(history_db) if history_db else None,
            "error": "",
        }
        if not codex_bin:
            result["error"] = "codex binary not found (install Codex CLI or ChatGPT/Codex app, or set BRIDGE_CODEX_BIN)"
            return result

        try:
            ver_proc = subprocess.run(
                [codex_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            result["version"] = (ver_proc.stdout or ver_proc.stderr or "").strip()
        except Exception as exc:
            result["error"] = f"codex --version failed: {exc}"

        try:
            client = self._get_client()
            if client is not None:
                client.ensure_started()
                result["app_server_ok"] = True
                try:
                    ml = client.request("model/list", params={}, timeout=5.0)
                    raw_models = (ml or {}).get("data") or []
                    models_out = []
                    for m in raw_models[:10]:
                        if isinstance(m, dict) and m.get("id"):
                            efforts = [
                                e.get("reasoningEffort")
                                for e in (m.get("supportedReasoningEfforts") or [])
                                if isinstance(e, dict) and e.get("reasoningEffort")
                            ]
                            models_out.append(
                                {
                                    "id": m["id"],
                                    "defaultEffort": m.get("defaultReasoningEffort"),
                                    "efforts": efforts,
                                }
                            )
                    if models_out:
                        result["models"] = models_out
                except Exception:
                    pass
        except Exception as exc:
            result["error"] = f"app-server probe failed: {exc}"

        result["ok"] = bool(result["app_server_ok"] or state_db)
        return result

    def list_sessions(
        self,
        cwd: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 20,
        include_archived: bool = False,
        include_subagents: bool = False,
        cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        limit = max(1, min(100, int(limit)))
        clean_cwd = os.path.abspath(os.path.expanduser(cwd)) if cwd else None

        client = self._get_client()
        if client is not None:
            try:
                params: Dict[str, Any] = {
                    "limit": limit,
                    "archived": bool(include_archived),
                }
                if clean_cwd:
                    params["cwd"] = clean_cwd
                if query:
                    params["searchTerm"] = query.strip()
                if cursor:
                    params["cursor"] = cursor
                if not include_subagents:
                    params["sourceKinds"] = TOP_LEVEL_SOURCE_KINDS
                res = client.request("thread/list", params=params, timeout=15.0)
                raw_items = (res or {}).get("data") or []
                sessions = [
                    self._thread_to_summary(item, archived=bool(include_archived))
                    for item in raw_items
                    if include_subagents or not _is_subagent_source(item.get("source"))
                ]
                return {
                    "ok": True,
                    "platform": "codex",
                    "via": "app-server",
                    "sessions": [s.to_dict() for s in sessions[:limit]],
                    "next_cursor": (res or {}).get("nextCursor"),
                }
            except Exception as exc:
                print(
                    f"[agent-bridge] Codex app-server thread/list fallback to SQLite: {exc}",
                    file=sys.stderr,
                )

        return self._list_sessions_sqlite(
            cwd=clean_cwd,
            query=query,
            limit=limit,
            include_archived=include_archived,
            include_subagents=include_subagents,
        )

    def _thread_to_summary(
        self, item: Dict[str, Any], archived: bool = False
    ) -> SessionSummary:
        source_val = item.get("source")
        title = str(item.get("name") or item.get("title") or "").strip()
        preview = str(
            item.get("preview") or item.get("first_user_message") or ""
        ).strip()
        if not title and preview:
            title = truncate_text(preview.replace("\n", " "), 100)
        return SessionSummary(
            platform="codex",
            session_id=str(item.get("id") or ""),
            surface=_infer_codex_surface(item),
            title=title,
            preview=truncate_text(preview, 240),
            cwd=str(item.get("cwd") or ""),
            model=str(item.get("model") or ""),
            created_at=timestamp_to_iso(
                item.get("createdAt") or item.get("created_at")
            ),
            updated_at=timestamp_to_iso(
                item.get("updatedAt") or item.get("updated_at")
            ),
            archived=bool(item.get("archived", archived)),
            is_subagent=_is_subagent_source(source_val),
            source=str(source_val or ""),
            status=_format_status(item.get("status")),
            extra={
                k: v
                for k, v in {
                    "threadSource": item.get("threadSource")
                    or item.get("thread_source"),
                    "originator": item.get("originator"),
                    "agentNickname": item.get("agentNickname")
                    or item.get("agent_nickname"),
                    "gitBranch": (item.get("gitInfo") or {}).get("branch")
                    if isinstance(item.get("gitInfo"), dict)
                    else item.get("git_branch"),
                }.items()
                if v
            },
        )

    def _list_sessions_sqlite(
        self,
        cwd: Optional[str],
        query: Optional[str],
        limit: int,
        include_archived: bool,
        include_subagents: bool,
    ) -> Dict[str, Any]:
        state_db = find_latest_codex_sqlite(self.config.codex_home, "state")
        if not state_db:
            return {
                "ok": False,
                "platform": "codex",
                "via": "sqlite",
                "sessions": [],
                "error": f"No state_*.sqlite found under {self.config.codex_home}",
            }

        conn = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True, timeout=2.0)
        try:
            cols_info = conn.execute("PRAGMA table_info(threads)").fetchall()
            cols = {row[1] for row in cols_info}
            wanted = [
                c
                for c in (
                    "id",
                    "rollout_path",
                    "created_at",
                    "updated_at",
                    "source",
                    "model_provider",
                    "cwd",
                    "title",
                    "archived",
                    "git_branch",
                    "first_user_message",
                    "agent_nickname",
                    "model",
                    "thread_source",
                    "preview",
                    "name",
                    "originator",
                )
                if c in cols
            ]
            if not wanted or "id" not in cols:
                return {
                    "ok": False,
                    "platform": "codex",
                    "via": "sqlite",
                    "sessions": [],
                    "error": "Unexpected threads table schema in Codex state SQLite",
                }

            clauses = ["1=1"]
            params: List[Any] = []
            if not include_archived and "archived" in cols:
                clauses.append("archived = 0")
            if not include_subagents and "source" in cols:
                clauses.append("source NOT LIKE '{\"subagent\":%'")
            if cwd and "cwd" in cols:
                clauses.append("cwd = ?")
                params.append(cwd)
            if query:
                like = f"%{query.strip()}%"
                search_cols = [
                    c
                    for c in ("name", "title", "preview", "first_user_message", "cwd")
                    if c in cols
                ]
                if search_cols:
                    or_sql = " OR ".join(f"{c} LIKE ?" for c in search_cols)
                    clauses.append(f"({or_sql})")
                    params.extend([like] * len(search_cols))

            order_col = "updated_at" if "updated_at" in cols else "created_at"
            sql = (
                f"SELECT {', '.join(wanted)} FROM threads "
                f"WHERE {' AND '.join(clauses)} "
                f"ORDER BY {order_col} DESC LIMIT ?"
            )
            params.append(limit)
            cur = conn.execute(sql, params)
            rows = [dict(zip(wanted, r)) for r in cur.fetchall()]
            sessions = [self._thread_to_summary(row) for row in rows]
            return {
                "ok": True,
                "platform": "codex",
                "via": "sqlite",
                "sessions": [s.to_dict() for s in sessions],
                "next_cursor": None,
            }
        finally:
            conn.close()

    def read_session(
        self,
        session_id: str,
        mode: str = "summary",
        offset: int = 0,
        limit: int = 10,
    ) -> Dict[str, Any]:
        sid = session_id.strip()
        mode = mode if mode in ("summary", "turns", "full") else "summary"
        offset = max(0, int(offset))
        limit = max(1, min(100, int(limit)))

        thread_obj: Optional[Dict[str, Any]] = None
        via = "app-server"

        client = self._get_client()
        if client is not None:
            try:
                res = client.request(
                    "thread/read",
                    params={"threadId": sid, "includeTurns": True},
                    timeout=20.0,
                )
                thread_obj = (res or {}).get("thread")
            except Exception as exc:
                print(
                    f"[agent-bridge] Codex thread/read fallback to SQLite/rollout: {exc}",
                    file=sys.stderr,
                )

        if thread_obj is None:
            via = "sqlite"
            thread_obj = self._read_session_fallback(sid)
            if thread_obj is None:
                return {
                    "ok": False,
                    "platform": "codex",
                    "session_id": sid,
                    "error": f"Codex session '{sid}' not found via app-server or local storage.",
                }

        raw_turns = thread_obj.get("turns") or []
        total_turns = len(raw_turns)

        if mode == "summary":
            selected_indices: List[int] = []
            if total_turns <= 3:
                selected_indices = list(range(total_turns))
            else:
                selected_indices = [0] + list(range(total_turns - 2, total_turns))
            parsed_turns = [
                _parse_codex_turn(i, raw_turns[i], mode="summary")
                for i in selected_indices
            ]
        else:
            sliced = list(enumerate(raw_turns))[offset : offset + limit]
            parsed_turns = [
                _parse_codex_turn(idx, turn_obj, mode=mode)
                for idx, turn_obj in sliced
            ]

        title = str(
            thread_obj.get("name")
            or thread_obj.get("title")
            or thread_obj.get("preview")
            or ""
        ).strip()
        detail = SessionDetail(
            platform="codex",
            session_id=str(thread_obj.get("id") or sid),
            surface=_infer_codex_surface(thread_obj),
            title=truncate_text(title.replace("\n", " "), 120),
            cwd=str(thread_obj.get("cwd") or ""),
            model=str(thread_obj.get("model") or ""),
            created_at=timestamp_to_iso(
                thread_obj.get("createdAt") or thread_obj.get("created_at")
            ),
            updated_at=timestamp_to_iso(
                thread_obj.get("updatedAt") or thread_obj.get("updated_at")
            ),
            status=_format_status(thread_obj.get("status")),
            total_turns=total_turns,
            mode=mode,
            turns=parsed_turns,
            extra={"via": via, "offset": offset, "limit": limit},
        )
        return {"ok": True, **detail.to_dict()}

    def _read_session_fallback(self, session_id: str) -> Optional[Dict[str, Any]]:
        state_db = find_latest_codex_sqlite(self.config.codex_home, "state")
        history_db = find_latest_codex_sqlite(
            self.config.codex_home, "thread_history"
        )
        meta: Dict[str, Any] = {"id": session_id}

        if state_db:
            conn = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True, timeout=2.0)
            try:
                cols = [r[1] for r in conn.execute("PRAGMA table_info(threads)").fetchall()]
                if "id" in cols:
                    row = conn.execute(
                        f"SELECT {', '.join(cols)} FROM threads WHERE id = ?",
                        (session_id,),
                    ).fetchone()
                    if row:
                        meta = dict(zip(cols, row))
                    else:
                        return None
            finally:
                conn.close()

        turns: List[Dict[str, Any]] = []
        if history_db:
            hconn = sqlite3.connect(
                f"file:{history_db}?mode=ro", uri=True, timeout=2.0
            )
            try:
                turn_rows = hconn.execute(
                    """
                    SELECT turn_id, status, started_at, completed_at
                    FROM thread_turns
                    WHERE thread_id = ?
                    ORDER BY rollout_ordinal ASC
                    """,
                    (session_id,),
                ).fetchall()
                item_rows = hconn.execute(
                    """
                    SELECT turn_id, item_json
                    FROM thread_items
                    WHERE thread_id = ?
                    ORDER BY rollout_ordinal ASC
                    """,
                    (session_id,),
                ).fetchall()
                items_by_turn: Dict[str, List[Dict[str, Any]]] = {}
                for tid, item_json in item_rows:
                    try:
                        parsed = json.loads(item_json)
                    except json.JSONDecodeError:
                        continue
                    items_by_turn.setdefault(str(tid), []).append(parsed)
                for tid, status, started_at, completed_at in turn_rows:
                    turns.append(
                        {
                            "id": str(tid),
                            "status": status,
                            "startedAt": started_at,
                            "completedAt": completed_at,
                            "items": items_by_turn.get(str(tid), []),
                        }
                    )
            except sqlite3.Error:
                turns = []
            finally:
                hconn.close()

        if not turns and meta.get("rollout_path"):
            turns = self._parse_rollout_jsonl(Path(str(meta["rollout_path"])))

        meta["turns"] = turns
        return meta

    def _parse_rollout_jsonl(self, path: Path) -> List[Dict[str, Any]]:
        if not path.is_file():
            return []
        turns: List[Dict[str, Any]] = []
        current_items: List[Dict[str, Any]] = []
        current_turn_id = ""
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else obj
                    ev_type = str(obj.get("type") or payload.get("type") or "")
                    if ev_type == "turn_started":
                        if current_items:
                            turns.append({"id": current_turn_id, "items": current_items})
                            current_items = []
                        current_turn_id = str(payload.get("turn_id") or "")
                    elif ev_type == "event_msg" and isinstance(payload, dict):
                        msg_type = payload.get("type")
                        if msg_type == "user_message":
                            current_items.append(
                                {
                                    "type": "userMessage",
                                    "content": [
                                        {
                                            "type": "text",
                                            "text": str(payload.get("message") or ""),
                                        }
                                    ],
                                }
                            )
                        elif msg_type == "agent_message":
                            current_items.append(
                                {
                                    "type": "agentMessage",
                                    "text": str(payload.get("message") or ""),
                                }
                            )
            if current_items:
                turns.append({"id": current_turn_id, "items": current_items})
        except OSError:
            return []
        return turns

    def _extract_turn_reply(self, thread_id: str, turn_id: str) -> Tuple[str, str]:
        client = self._get_client()
        if client is None:
            return "", ""
        try:
            res = client.request(
                "thread/read",
                params={"threadId": thread_id, "includeTurns": True},
                timeout=15.0,
            )
            turns = ((res or {}).get("thread") or {}).get("turns") or []
            target_turn: Optional[Dict[str, Any]] = None
            if turn_id:
                for t in reversed(turns):
                    if str(t.get("id") or "") == turn_id:
                        target_turn = t
                        break
            if target_turn is None and turns:
                target_turn = turns[-1]
            if target_turn is None:
                return "", ""
            parsed = _parse_codex_turn(0, target_turn, mode="turns")
            err = target_turn.get("error")
            err_str = (
                json.dumps(err, ensure_ascii=False)
                if isinstance(err, dict)
                else str(err or "")
            )
            return parsed.assistant_text, err_str
        except Exception:
            return "", ""

    def _await_turn_and_record_job(
        self,
        client: CodexAppServerClient,
        waiter: _TurnWaiter,
        job_id: str,
        thread_id: str,
        turn_id: str,
        wait_timeout: Optional[float],
    ) -> Tuple[bool, str, str]:
        finished = waiter.event.wait(timeout=wait_timeout)
        if not finished:
            return False, "", ""

        client.unregister_turn_waiter(waiter)
        turn_status = _format_status((waiter.completed_turn or {}).get("status"))
        reply_text, err_text = self._extract_turn_reply(thread_id, turn_id)
        if waiter.approval_warnings and not reply_text:
            err_text = (
                f"{err_text}; " if err_text else ""
            ) + f"Declined server approval request(s): {', '.join(waiter.approval_warnings)}"

        final_status = "failed" if (turn_status == "failed" or err_text) else "completed"
        self.store.upsert_job(
            job_id=job_id,
            target_platform="codex",
            session_id=thread_id,
            turn_id=turn_id,
            status=final_status,
            result_text=reply_text,
            error_text=err_text,
        )
        return True, reply_text, err_text

    def _spawn_background_waiter(
        self,
        client: CodexAppServerClient,
        waiter: _TurnWaiter,
        job_id: str,
        thread_id: str,
        turn_id: str,
        max_bg_timeout: float = 1800.0,
    ) -> None:
        def _runner() -> None:
            try:
                finished, _, _ = self._await_turn_and_record_job(
                    client,
                    waiter,
                    job_id,
                    thread_id,
                    turn_id,
                    wait_timeout=max_bg_timeout,
                )
                if not finished:
                    client.unregister_turn_waiter(waiter)
                    self.store.upsert_job(
                        job_id=job_id,
                        target_platform="codex",
                        session_id=thread_id,
                        turn_id=turn_id,
                        status="timeout",
                        error_text=f"Background turn waiter timed out after {int(max_bg_timeout)}s",
                    )
            except Exception as exc:
                client.unregister_turn_waiter(waiter)
                self.store.upsert_job(
                    job_id=job_id,
                    target_platform="codex",
                    session_id=thread_id,
                    turn_id=turn_id,
                    status="failed",
                    error_text=str(exc),
                )

        t = threading.Thread(target=_runner, name=f"codex-job-{job_id}", daemon=True)
        t.start()
        self._bg_threads = [th for th in self._bg_threads if th.is_alive()]
        self._bg_threads.append(t)

    def create_session(
        self,
        prompt: str,
        cwd: Optional[str] = None,
        title: Optional[str] = None,
        model: Optional[str] = None,
        sandbox: Optional[str] = None,
        approval_policy: Optional[str] = None,
        permission_level: Optional[str] = None,
        approvals_reviewer: Optional[str] = None,
        thinking_level: Optional[str] = None,
        reasoning_summary: Optional[str] = None,
        service_tier: Optional[str] = None,
        wait: bool = True,
        timeout_sec: Optional[int] = None,
    ) -> ActionResult:
        if not prompt or not prompt.strip():
            return ActionResult(
                ok=False,
                platform="codex",
                action="create_session",
                error="prompt cannot be empty",
            )

        work_dir = _default_cwd(cwd)
        timeout = float(timeout_sec or self.config.default_timeout_sec)
        eff_perm, final_sandbox, final_approval, final_reviewer = (
            _resolve_codex_permissions(
                permission_level=permission_level,
                sandbox=sandbox,
                approval_policy=approval_policy,
                approvals_reviewer=approvals_reviewer,
            )
        )
        norm_tl, effort, norm_summary = _resolve_codex_thinking(
            thinking_level=thinking_level,
            reasoning_summary=reasoning_summary,
        )
        _, api_service_tier = _resolve_codex_service_tier(service_tier)
        applied_settings: Dict[str, Any] = {
            "permission_level": eff_perm,
            "sandbox": final_sandbox,
            "approval_policy": final_approval,
            "approvals_reviewer": final_reviewer,
            "thinking_level": norm_tl,
            "effort": effort,
            "reasoning_summary": norm_summary,
            "service_tier": api_service_tier,
            "model": model,
            "enforcement": "native_sandbox_and_approval_policy",
        }

        client = self._get_client()
        if client is None:
            return ActionResult(
                ok=False,
                platform="codex",
                action="create_session",
                error="codex binary not found",
            )

        try:
            start_params: Dict[str, Any] = {
                "cwd": work_dir,
                "sandbox": final_sandbox,
                "approvalPolicy": final_approval,
                "approvalsReviewer": final_reviewer,
            }
            if model:
                start_params["model"] = model
            if effort:
                start_params["config"] = {"model_reasoning_effort": effort}
            if api_service_tier:
                start_params["serviceTier"] = api_service_tier
            thread_res = client.request("thread/start", params=start_params, timeout=20.0)
            thread_obj = (thread_res or {}).get("thread") or {}
            thread_id = str(thread_obj.get("id") or "")
            if not thread_id:
                raise RuntimeError(f"thread/start returned no thread id: {thread_res}")

            self.store.set_session_policy(
                platform="codex",
                session_id=thread_id,
                permission_level=eff_perm,
                allowed_cwd=work_dir,
                thinking_level=norm_tl or "",
            )

            if title and title.strip():
                try:
                    client.request(
                        "thread/name/set",
                        params={"threadId": thread_id, "name": title.strip()},
                        timeout=10.0,
                    )
                except Exception as exc:
                    print(
                        f"[agent-bridge] Warning: thread/name/set failed: {exc}",
                        file=sys.stderr,
                    )

            return self._start_turn_and_optionally_wait(
                client=client,
                action="create_session",
                thread_id=thread_id,
                prompt=prompt.strip(),
                cwd=work_dir,
                model=model,
                approval_policy=final_approval,
                approvals_reviewer=final_reviewer,
                effort=effort,
                reasoning_summary=norm_summary,
                service_tier=api_service_tier,
                extra_data={"applied_settings": applied_settings},
                wait=wait,
                timeout=timeout,
            )
        except Exception as exc:
            print(
                f"[agent-bridge] app-server create_session fallback to codex exec: {exc}",
                file=sys.stderr,
            )
            return self._exec_fallback(
                action="create_session",
                prompt=prompt.strip(),
                cwd=work_dir,
                model=model,
                sandbox=final_sandbox,
                effort=effort,
                service_tier=api_service_tier,
                session_id=None,
                timeout=timeout,
                applied_settings=applied_settings,
            )

    def _start_turn_and_optionally_wait(
        self,
        client: CodexAppServerClient,
        action: str,
        thread_id: str,
        prompt: str,
        cwd: Optional[str] = None,
        model: Optional[str] = None,
        approval_policy: Optional[str] = None,
        approvals_reviewer: Optional[str] = None,
        effort: Optional[str] = None,
        reasoning_summary: Optional[str] = None,
        service_tier: Optional[str] = None,
        extra_data: Optional[Dict[str, Any]] = None,
        wait: bool = True,
        timeout: float = 120.0,
    ) -> ActionResult:
        waiter = client.register_turn_waiter(thread_id=thread_id)
        turn_params: Dict[str, Any] = {
            "threadId": thread_id,
            "input": [{"type": "text", "text": prompt}],
        }
        if cwd:
            turn_params["cwd"] = cwd
        if model:
            turn_params["model"] = model
        if approval_policy:
            turn_params["approvalPolicy"] = approval_policy
        if approvals_reviewer:
            turn_params["approvalsReviewer"] = approvals_reviewer
        if effort:
            turn_params["effort"] = effort
        if reasoning_summary:
            turn_params["summary"] = reasoning_summary
        if service_tier:
            turn_params["serviceTier"] = service_tier

        try:
            turn_res = client.request("turn/start", params=turn_params, timeout=20.0)
        except Exception:
            client.unregister_turn_waiter(waiter)
            raise

        turn_obj = (turn_res or {}).get("turn") or {}
        turn_id = str(turn_obj.get("id") or (turn_res or {}).get("turnId") or "")
        waiter.turn_id = turn_id or None
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        self.store.upsert_job(
            job_id=job_id,
            target_platform="codex",
            session_id=thread_id,
            turn_id=turn_id,
            status="running",
            prompt_preview=prompt[:240],
        )

        payload_data: Dict[str, Any] = dict(extra_data or {})

        if not wait:
            self._spawn_background_waiter(client, waiter, job_id, thread_id, turn_id)
            return ActionResult(
                ok=True,
                platform="codex",
                action=action,
                session_id=thread_id,
                turn_id=turn_id,
                job_id=job_id,
                status="running",
                surface="app-server",
                data=payload_data,
            )

        finished, reply_text, err_text = self._await_turn_and_record_job(
            client, waiter, job_id, thread_id, turn_id, wait_timeout=timeout
        )
        if not finished:
            self._spawn_background_waiter(client, waiter, job_id, thread_id, turn_id)
            payload_data["note"] = (
                f"Turn still running after {int(timeout)}s; poll with bridge_manage_session(action='status', job_id='{job_id}')."
            )
            return ActionResult(
                ok=True,
                platform="codex",
                action=action,
                session_id=thread_id,
                turn_id=turn_id,
                job_id=job_id,
                status="running",
                surface="app-server",
                data=payload_data,
            )

        return ActionResult(
            ok=not bool(err_text),
            platform="codex",
            action=action,
            session_id=thread_id,
            turn_id=turn_id,
            job_id=job_id,
            status="failed" if err_text else "completed",
            surface="app-server",
            reply_text=reply_text,
            error=err_text,
            data=payload_data,
        )

    def _exec_fallback(
        self,
        action: str,
        prompt: str,
        cwd: str,
        model: Optional[str],
        sandbox: str,
        session_id: Optional[str],
        timeout: float,
        effort: Optional[str] = None,
        service_tier: Optional[str] = None,
        applied_settings: Optional[Dict[str, Any]] = None,
    ) -> ActionResult:
        if not self.config.codex_bin:
            return ActionResult(
                ok=False,
                platform="codex",
                action=action,
                error="codex binary not found",
            )
        cmd: List[str] = [self.config.codex_bin, "exec"]
        if session_id:
            cmd.extend(["resume", session_id])
        cmd.extend(["--json", "--skip-git-repo-check"])
        if not session_id:
            cmd.extend(["-C", cwd, "-s", sandbox or "workspace-write"])
        if model:
            cmd.extend(["-m", model])
        if effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        if service_tier:
            cmd.extend(["-c", f'service_tier="{service_tier}"'])
        cmd.append(prompt)

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return ActionResult(
                ok=False,
                platform="codex",
                action=action,
                session_id=session_id,
                status="timeout",
                surface="cli-exec",
                error=f"codex exec timed out after {int(timeout)}s",
                data={"applied_settings": applied_settings} if applied_settings else {},
            )

        found_tid = session_id or ""
        messages: List[str] = []
        for line in (proc.stdout or "").splitlines():
            raw = line.strip()
            if not raw:
                continue
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "thread.started" and ev.get("thread_id"):
                found_tid = str(ev["thread_id"])
            elif ev.get("type") == "item.completed":
                item = ev.get("item") or {}
                if isinstance(item, dict) and item.get("type") == "agent_message":
                    txt = item.get("text")
                    if isinstance(txt, str) and txt:
                        messages.append(txt)

        ok = proc.returncode == 0
        return ActionResult(
            ok=ok,
            platform="codex",
            action=action,
            session_id=found_tid or None,
            status="completed" if ok else "failed",
            surface="cli-exec",
            reply_text="\n\n".join(messages).strip(),
            error="" if ok else (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(),
            data={"applied_settings": applied_settings} if applied_settings else {},
        )

    def send_message(
        self,
        session_id: str,
        message: str,
        wait: bool = True,
        timeout_sec: Optional[int] = None,
        steer_if_busy: bool = False,
        queue_in_desktop: bool = False,
        approval_policy: Optional[str] = None,
        sandbox: Optional[str] = None,
        permission_level: Optional[str] = None,
        approvals_reviewer: Optional[str] = None,
        thinking_level: Optional[str] = None,
        reasoning_summary: Optional[str] = None,
        model: Optional[str] = None,
        service_tier: Optional[str] = None,
    ) -> ActionResult:
        sid = session_id.strip()
        if not sid or not message or not message.strip():
            return ActionResult(
                ok=False,
                platform="codex",
                action="send_message",
                error="Both session_id and message are required.",
            )

        timeout = float(timeout_sec or self.config.default_timeout_sec)

        if queue_in_desktop:
            return self._queue_in_desktop(sid, message.strip())

        has_perm_override = any(
            x is not None and str(x).strip() != ""
            for x in (permission_level, sandbox, approval_policy, approvals_reviewer)
        )
        eff_perm: Optional[str] = None
        final_sandbox: Optional[str] = None
        final_approval: Optional[str] = approval_policy
        final_reviewer: Optional[str] = approvals_reviewer
        if has_perm_override:
            eff_perm, final_sandbox, final_approval, final_reviewer = (
                _resolve_codex_permissions(
                    permission_level=permission_level,
                    sandbox=sandbox,
                    approval_policy=approval_policy,
                    approvals_reviewer=approvals_reviewer,
                )
            )
        norm_tl, effort, norm_summary = _resolve_codex_thinking(
            thinking_level=thinking_level,
            reasoning_summary=reasoning_summary,
        )
        _, api_service_tier = _resolve_codex_service_tier(service_tier)

        client = self._get_client()
        if client is None:
            return ActionResult(
                ok=False,
                platform="codex",
                action="send_message",
                error="codex binary not found",
            )

        try:
            if steer_if_busy:
                active_turn_id = self._find_active_turn_id(client, sid)
                if active_turn_id:
                    steer_res = client.request(
                        "turn/steer",
                        params={
                            "threadId": sid,
                            "expectedTurnId": active_turn_id,
                            "input": [{"type": "text", "text": message.strip()}],
                        },
                        timeout=15.0,
                    )
                    return ActionResult(
                        ok=True,
                        platform="codex",
                        action="steer",
                        session_id=sid,
                        turn_id=str(
                            (steer_res or {}).get("turnId") or active_turn_id
                        ),
                        status="steered",
                        surface="app-server",
                    )

            resume_params: Dict[str, Any] = {"threadId": sid}
            if final_sandbox:
                resume_params["sandbox"] = final_sandbox
            if final_approval:
                resume_params["approvalPolicy"] = final_approval
            if final_reviewer:
                resume_params["approvalsReviewer"] = final_reviewer
            if model:
                resume_params["model"] = model
            if api_service_tier:
                resume_params["serviceTier"] = api_service_tier
            client.request(
                "thread/resume",
                params=resume_params,
                timeout=15.0,
            )
            if eff_perm or norm_tl:
                existing_pol = self.store.get_session_policy("codex", sid) or {}
                self.store.set_session_policy(
                    platform="codex",
                    session_id=sid,
                    permission_level=eff_perm
                    or str(existing_pol.get("permission_level") or "supervised"),
                    thinking_level=norm_tl or "",
                )
            applied_settings: Dict[str, Any] = {
                k: v
                for k, v in {
                    "permission_level": eff_perm,
                    "sandbox": final_sandbox,
                    "approval_policy": final_approval,
                    "approvals_reviewer": final_reviewer,
                    "thinking_level": norm_tl,
                    "effort": effort,
                    "reasoning_summary": norm_summary,
                    "service_tier": api_service_tier,
                    "model": model,
                }.items()
                if v is not None
            }
            return self._start_turn_and_optionally_wait(
                client=client,
                action="send_message",
                thread_id=sid,
                prompt=message.strip(),
                model=model,
                approval_policy=final_approval,
                approvals_reviewer=final_reviewer,
                effort=effort,
                reasoning_summary=norm_summary,
                service_tier=api_service_tier,
                extra_data={"applied_settings": applied_settings}
                if applied_settings
                else None,
                wait=wait,
                timeout=timeout,
            )
        except Exception as exc:
            print(
                f"[agent-bridge] app-server send_message fallback to codex exec resume: {exc}",
                file=sys.stderr,
            )
            return self._exec_fallback(
                action="send_message",
                prompt=message.strip(),
                cwd=_default_cwd(None),
                model=model,
                sandbox=final_sandbox or "workspace-write",
                effort=effort,
                service_tier=api_service_tier,
                session_id=sid,
                timeout=timeout,
            )

    def _find_active_turn_id(
        self, client: CodexAppServerClient, thread_id: str
    ) -> Optional[str]:
        tracked = client.get_active_turn_id(thread_id)
        if tracked:
            return tracked
        try:
            res = client.request(
                "thread/read",
                params={"threadId": thread_id, "includeTurns": True},
                timeout=10.0,
            )
            turns = ((res or {}).get("thread") or {}).get("turns") or []
            if turns:
                last = turns[-1]
                st = _format_status(last.get("status")).lower()
                if st in ACTIVE_TURN_STATUSES and last.get("id"):
                    return str(last["id"])
        except Exception:
            pass
        return None

    def _queue_in_desktop(self, session_id: str, message: str) -> ActionResult:
        if not self.config.codex_bin:
            return ActionResult(
                ok=False,
                platform="codex",
                action="queue",
                session_id=session_id,
                error="codex binary not found",
            )
        try:
            proc = subprocess.run(
                [
                    self.config.codex_bin,
                    "queue",
                    "--thread",
                    session_id,
                    "--message",
                    message,
                    "--resume",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            ok = proc.returncode == 0
            return ActionResult(
                ok=ok,
                platform="codex",
                action="queue",
                session_id=session_id,
                status="queued" if ok else "failed",
                surface="desktop-queue",
                reply_text=(proc.stdout or "").strip(),
                error="" if ok else (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(),
            )
        except Exception as exc:
            return ActionResult(
                ok=False,
                platform="codex",
                action="queue",
                session_id=session_id,
                error=str(exc),
            )

    def manage_session(
        self,
        session_id: str,
        action: str,
        title: Optional[str] = None,
        prompt: Optional[str] = None,
        turn_id: Optional[str] = None,
        job_id: Optional[str] = None,
        wait: bool = True,
        timeout_sec: Optional[int] = None,
    ) -> ActionResult:
        sid = session_id.strip()
        act = action.strip().lower()
        timeout = float(timeout_sec or self.config.default_timeout_sec)

        if act == "queue":
            msg = (prompt or title or "").strip()
            if not msg:
                return ActionResult(
                    ok=False,
                    platform="codex",
                    action="queue",
                    session_id=sid,
                    error="prompt/message is required for action='queue'",
                )
            return self._queue_in_desktop(sid, msg)

        if act == "status":
            job = (
                self.store.get_job(job_id)
                if job_id
                else (self.store.list_jobs(session_id=sid, limit=1) or [None])[0]
            )
            thread_info: Dict[str, Any] = {}
            client = self._get_client()
            if client is not None:
                try:
                    res = client.request(
                        "thread/read",
                        params={"threadId": sid, "includeTurns": False},
                        timeout=10.0,
                    )
                    th = (res or {}).get("thread") or {}
                    thread_info = {
                        "id": th.get("id"),
                        "name": th.get("name"),
                        "status": _format_status(th.get("status")),
                        "updatedAt": timestamp_to_iso(th.get("updatedAt")),
                    }
                except Exception as exc:
                    thread_info = {"read_error": str(exc)}
            return ActionResult(
                ok=True,
                platform="codex",
                action="status",
                session_id=sid,
                job_id=job["job_id"] if job else None,
                status=job["status"] if job else (thread_info.get("status") or "unknown"),
                reply_text=job.get("result_text", "") if job else "",
                error=job.get("error_text", "") if job else "",
                data={"thread": thread_info, "job": job},
            )

        client = self._get_client()
        if client is None:
            return ActionResult(
                ok=False,
                platform="codex",
                action=act,
                session_id=sid,
                error="codex binary not found",
            )

        try:
            if act == "archive":
                client.request("thread/archive", params={"threadId": sid}, timeout=10.0)
                return ActionResult(
                    ok=True,
                    platform="codex",
                    action="archive",
                    session_id=sid,
                    status="archived",
                )
            if act == "unarchive":
                client.request("thread/unarchive", params={"threadId": sid}, timeout=10.0)
                return ActionResult(
                    ok=True,
                    platform="codex",
                    action="unarchive",
                    session_id=sid,
                    status="active",
                )
            if act == "rename":
                if not title or not title.strip():
                    return ActionResult(
                        ok=False,
                        platform="codex",
                        action="rename",
                        session_id=sid,
                        error="title is required for action='rename'",
                    )
                client.request(
                    "thread/name/set",
                    params={"threadId": sid, "name": title.strip()},
                    timeout=10.0,
                )
                return ActionResult(
                    ok=True,
                    platform="codex",
                    action="rename",
                    session_id=sid,
                    status="renamed",
                    data={"title": title.strip()},
                )
            if act == "fork":
                res = client.request("thread/fork", params={"threadId": sid}, timeout=15.0)
                new_id = str(((res or {}).get("thread") or {}).get("id") or "")
                if not new_id:
                    raise RuntimeError(f"thread/fork returned no id: {res}")
                if title and title.strip():
                    client.request(
                        "thread/name/set",
                        params={"threadId": new_id, "name": title.strip()},
                        timeout=10.0,
                    )
                if prompt and prompt.strip():
                    return self._start_turn_and_optionally_wait(
                        client=client,
                        action="fork",
                        thread_id=new_id,
                        prompt=prompt.strip(),
                        wait=wait,
                        timeout=timeout,
                    )
                return ActionResult(
                    ok=True,
                    platform="codex",
                    action="fork",
                    session_id=new_id,
                    status="forked",
                    data={"forked_from": sid},
                )
            if act == "interrupt":
                target_turn = turn_id or self._find_active_turn_id(client, sid)
                if not target_turn:
                    return ActionResult(
                        ok=False,
                        platform="codex",
                        action="interrupt",
                        session_id=sid,
                        error="No active turn found to interrupt (pass turn_id explicitly if needed).",
                    )
                client.request(
                    "turn/interrupt",
                    params={"threadId": sid, "turnId": target_turn},
                    timeout=10.0,
                )
                return ActionResult(
                    ok=True,
                    platform="codex",
                    action="interrupt",
                    session_id=sid,
                    turn_id=target_turn,
                    status="interrupted",
                )
            return ActionResult(
                ok=False,
                platform="codex",
                action=act,
                session_id=sid,
                error=f"Unsupported Codex manage action '{act}'. Supported: fork, rename, archive, unarchive, interrupt, queue, status.",
            )
        except Exception as exc:
            return ActionResult(
                ok=False,
                platform="codex",
                action=act,
                session_id=sid,
                error=str(exc),
            )

    def search_sessions(self, query: str, limit: int = 10) -> Dict[str, Any]:
        return self.list_sessions(query=query, limit=limit)
