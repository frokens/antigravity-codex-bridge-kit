"""Google Antigravity adapter (Desktop App 2.0 via agentapi + brain/, CLI agy, IDE)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from agent_bridge.adapters.base import (
    ActionResult,
    SessionDetail,
    SessionSummary,
    TurnSummary,
    timestamp_to_iso,
    truncate_text,
)
from agent_bridge.config import BridgeConfig
from agent_bridge.store import BridgeStore

UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_META_BLOCK_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>",
    re.DOTALL,
)
_XML_TAG_RE = re.compile(
    r"</?(?:USER_REQUEST|ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>"
)

DEFAULT_ANTIGRAVITY_THINKING_TIERS: Dict[str, str] = {
    "minimal": "flash_lite",
    "low": "flash_lite",
    "medium": "flash",
    "high": "pro",
    "xhigh": "pro",
    "max": "pro",
    "ultra": "pro",
}
AGY_CLI_EFFORT_MAP: Dict[str, str] = {
    "minimal": "low",
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "high",
    "max": "high",
    "ultra": "high",
}
VALID_PERMISSION_LEVELS = {"read_only", "supervised", "workspace_auto", "full_access"}


def _resolve_antigravity_thinking(
    thinking_level: Optional[str],
    model: Optional[str],
    config: BridgeConfig,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    norm_tl = (thinking_level or "").strip().lower() or None
    cli_effort: Optional[str] = None
    if norm_tl:
        if norm_tl not in DEFAULT_ANTIGRAVITY_THINKING_TIERS:
            raise ValueError(
                f"Unsupported thinking_level '{thinking_level}'. "
                f"Expected one of: {', '.join(DEFAULT_ANTIGRAVITY_THINKING_TIERS.keys())}."
            )
        cli_effort = AGY_CLI_EFFORT_MAP[norm_tl]

    eff_model = model.strip() if (model and model.strip()) else None
    if not eff_model and norm_tl:
        eff_model = (
            config.antigravity_thinking_models.get(norm_tl)
            or DEFAULT_ANTIGRAVITY_THINKING_TIERS[norm_tl]
        )
    return eff_model, cli_effort, norm_tl


def _resolve_antigravity_permission(permission_level: Optional[str]) -> str:
    eff = (permission_level or "supervised").strip().lower() or "supervised"
    if eff not in VALID_PERMISSION_LEVELS:
        raise ValueError(
            f"Unsupported permission_level '{permission_level}'. "
            f"Expected one of: {', '.join(sorted(VALID_PERMISSION_LEVELS))}."
        )
    return eff


def _antigravity_plugin_file_exists(config: BridgeConfig, *parts: str) -> bool:
    candidates = [
        Path.home()
        / ".gemini"
        / "config"
        / "plugins"
        / "antigravity-codex-bridge",
        config.bridge_home.parent
        / ".gemini"
        / "config"
        / "plugins"
        / "antigravity-codex-bridge",
    ]
    return any(base.joinpath(*parts).is_file() for base in candidates)


def _antigravity_hooks_installed(config: BridgeConfig) -> bool:
    return _antigravity_plugin_file_exists(config, "hooks.json")


def _readonly_profile_installed(config: BridgeConfig) -> bool:
    return _antigravity_plugin_file_exists(config, "agents", "bridge-readonly.md")


def _clean_prompt_preview(text: str) -> str:
    if not text:
        return ""
    match = _USER_REQUEST_RE.search(text)
    cleaned = match.group(1) if match else text
    cleaned = _META_BLOCK_RE.sub(" ", cleaned)
    cleaned = _XML_TAG_RE.sub(" ", cleaned)
    return " ".join(cleaned.split()).strip()


def _find_nested_key(obj: Any, keys: Tuple[str, ...]) -> Optional[Any]:
    if isinstance(obj, dict):
        for k in keys:
            val = obj.get(k)
            if val not in (None, ""):
                return val
        for v in obj.values():
            found = _find_nested_key(v, keys)
            if found not in (None, ""):
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_nested_key(item, keys)
            if found not in (None, ""):
                return found
    return None


def _extract_workspace_from_meta(meta: Dict[str, Any]) -> str:
    if not isinstance(meta, dict):
        return ""
    ws = meta.get("workspace")
    if isinstance(ws, str) and ws.strip():
        return ws.strip()
    for list_key in ("workspaces", "workspaceUris"):
        entries = meta.get(list_key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            candidate = ""
            if isinstance(entry, str):
                candidate = entry.strip()
            elif isinstance(entry, dict):
                for key in ("path", "workspacePath", "uri", "workspaceUri", "root"):
                    val = entry.get(key)
                    if isinstance(val, str) and val.strip():
                        candidate = val.strip()
                        break
            if candidate:
                if candidate.startswith("file://"):
                    candidate = candidate[len("file://") :]
                return candidate
    return ""


def _is_meaningful_session_dir(path: Path) -> bool:
    if not path.is_dir() or path.name.startswith("."):
        return False
    transcript = path / ".system_generated" / "logs" / "transcript.jsonl"
    if transcript.is_file():
        return True
    try:
        for child in path.iterdir():
            if child.is_file() and not child.name.startswith("."):
                return True
    except OSError:
        return False
    return False


def _list_artifacts_in_dir(session_dir: Path) -> List[Dict[str, Any]]:
    artifacts: List[Dict[str, Any]] = []
    if not session_dir.is_dir():
        return artifacts

    def _walk(root: Path, rel_prefix: str = "") -> None:
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            if entry.is_dir():
                if entry.name == "scratch":
                    _walk(entry, rel)
                continue
            try:
                st = entry.stat()
                artifacts.append(
                    {
                        "filename": rel,
                        "size_bytes": st.st_size,
                        "modified_at": timestamp_to_iso(st.st_mtime),
                    }
                )
            except OSError:
                continue

    _walk(session_dir)
    return artifacts


def _parse_agentapi_output(stdout: str) -> Dict[str, Any]:
    raw = (stdout or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            cid = _find_nested_key(parsed, ("conversationId", "conversation_id"))
            if not cid and isinstance(parsed.get("id"), str):
                cid = parsed["id"]
            if not cid:
                m = UUID_RE.search(raw)
                if m:
                    cid = m.group(0)
            if cid and "conversation_id" not in parsed:
                parsed["conversation_id"] = str(cid)
            return parsed
    except json.JSONDecodeError:
        pass
    out: Dict[str, Any] = {"raw_text": raw}
    match = UUID_RE.search(raw)
    if match:
        out["conversation_id"] = match.group(0)
    for line in raw.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower().replace(" ", "_")
            if key in ("id", "conversation_id", "title", "status", "workspace"):
                out[key] = v.strip()
    return out


class AntigravityAdapter:
    """Unified adapter for Antigravity Desktop App 2.0, CLI (`agy`), and IDE."""

    def __init__(self, config: BridgeConfig, store: BridgeStore) -> None:
        self.config = config
        self.store = store
        self._meta_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._meta_lock = threading.Lock()
        self._bg_threads: List[threading.Thread] = []

    def _find_session_dirs(
        self, surface: str = "all"
    ) -> List[Tuple[str, str, Path, float]]:
        items: List[Tuple[str, str, Path, float]] = []
        for surf, brain_root in self.config.antigravity_brain_dirs.items():
            if surface != "all" and surf != surface:
                continue
            if not brain_root.is_dir():
                continue
            try:
                subdirs = list(brain_root.iterdir())
            except OSError:
                continue
            for sub in subdirs:
                if not _is_meaningful_session_dir(sub):
                    continue
                transcript = sub / ".system_generated" / "logs" / "transcript.jsonl"
                try:
                    target = transcript if transcript.is_file() else sub
                    mtime = target.stat().st_mtime
                except OSError:
                    mtime = 0.0
                items.append((surf, sub.name, sub, mtime))
        items.sort(key=lambda row: row[3], reverse=True)
        return items

    def _locate_session(self, session_id: str) -> Optional[Tuple[str, Path]]:
        sid = session_id.strip()
        if not sid:
            return None
        for surf, brain_root in self.config.antigravity_brain_dirs.items():
            candidate = brain_root / sid
            if _is_meaningful_session_dir(candidate):
                return surf, candidate
        # Unambiguous prefix fallback
        matches: List[Tuple[str, Path]] = []
        for surf, brain_root in self.config.antigravity_brain_dirs.items():
            if not brain_root.is_dir():
                continue
            try:
                for sub in brain_root.iterdir():
                    if sub.name.startswith(sid) and _is_meaningful_session_dir(sub):
                        matches.append((surf, sub))
            except OSError:
                continue
        if len(matches) == 1:
            return matches[0]
        return None

    def _get_live_metadata(self, session_id: str) -> Dict[str, Any]:
        if not self.config.agentapi_bin:
            return {}
        now = time.time()
        with self._meta_lock:
            cached = self._meta_cache.get(session_id)
            if cached and now - cached[0] < 60.0:
                return cached[1]
        try:
            proc = subprocess.run(
                [self.config.agentapi_bin, "get-conversation-metadata", session_id],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            parsed = _parse_agentapi_output(proc.stdout)
            if proc.returncode != 0 or parsed.get("error"):
                parsed = {}
            else:
                if isinstance(parsed.get("response"), dict):
                    parsed = parsed["response"]
                if isinstance(parsed.get("conversationMetadata"), dict):
                    parsed = parsed["conversationMetadata"]
                if isinstance(parsed.get("metadata"), dict):
                    parsed = parsed["metadata"]
                keep_keys = {
                    "title",
                    "workspace",
                    "workspaces",
                    "workspaceUris",
                    "projectId",
                    "parentConversationId",
                    "rootConversationId",
                    "createdAt",
                }
                parsed = {
                    k: v
                    for k, v in parsed.items()
                    if k in keep_keys and v not in (None, "", [])
                }
        except Exception:
            parsed = {}
        with self._meta_lock:
            self._meta_cache[session_id] = (now, parsed)
        return parsed

    def _quick_session_summary(
        self, surface: str, session_dir: Path, mtime: float
    ) -> SessionSummary:
        transcript = session_dir / ".system_generated" / "logs" / "transcript.jsonl"
        first_prompt = ""
        created_at = ""
        updated_at = timestamp_to_iso(mtime)
        model = ""
        last_status = ""
        if transcript.is_file():
            try:
                with transcript.open("r", encoding="utf-8", errors="replace") as fh:
                    for idx, line in enumerate(fh):
                        raw = line.strip()
                        if not raw:
                            continue
                        try:
                            obj = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if not created_at and obj.get("created_at"):
                            created_at = str(obj["created_at"])
                        if not first_prompt and obj.get("type") == "USER_INPUT":
                            first_prompt = str(obj.get("content") or "")
                        if not model and obj.get("model"):
                            model = str(obj["model"])
                        if obj.get("created_at"):
                            updated_at = str(obj["created_at"])
                        if obj.get("status"):
                            last_status = str(obj["status"])
                        if idx > 80 and first_prompt and model:
                            break
            except OSError:
                pass

        artifacts = [a["filename"] for a in _list_artifacts_in_dir(session_dir)]
        clean_preview = _clean_prompt_preview(first_prompt)
        title = truncate_text(clean_preview, 100) if clean_preview else (
            artifacts[0] if artifacts else session_dir.name
        )
        return SessionSummary(
            platform="antigravity",
            session_id=session_dir.name,
            surface=surface,
            title=title,
            preview=truncate_text(clean_preview, 240),
            cwd="",
            model=model,
            created_at=created_at or updated_at,
            updated_at=updated_at,
            source=f"antigravity-{surface}",
            status=last_status,
            extra={"artifacts": artifacts[:10]} if artifacts else {},
        )

    def health(self) -> Dict[str, Any]:
        brain_counts: Dict[str, Dict[str, Any]] = {}
        for surf, path in self.config.antigravity_brain_dirs.items():
            count = 0
            if path.is_dir():
                try:
                    count = sum(
                        1 for d in path.iterdir() if _is_meaningful_session_dir(d)
                    )
                except OSError:
                    count = 0
            brain_counts[surf] = {"path": str(path), "sessions": count}

        agentapi_ok = False
        agentapi_note = ""
        if self.config.agentapi_bin:
            try:
                help_proc = subprocess.run(
                    [self.config.agentapi_bin, "--help"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                agentapi_ok = help_proc.returncode == 0
            except Exception as exc:
                agentapi_note = str(exc)

            # Live loopback probe against newest app session if one exists
            app_sessions = self._find_session_dirs(surface="app")
            if app_sessions:
                meta = self._get_live_metadata(app_sessions[0][1])
                if meta:
                    agentapi_note = "live RPC reachable"
                else:
                    agentapi_note = (
                        "binary present; live RPC unavailable (App closed or sandboxed)"
                    )

        agy_version = ""
        if self.config.agy_bin:
            try:
                vp = subprocess.run(
                    [self.config.agy_bin, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                agy_version = (vp.stdout or vp.stderr or "").strip()
            except Exception:
                pass

        merged_tiers = dict(DEFAULT_ANTIGRAVITY_THINKING_TIERS)
        merged_tiers.update(self.config.antigravity_thinking_models)
        return {
            "ok": bool(brain_counts or agentapi_ok or self.config.agy_bin),
            "agentapi_bin": self.config.agentapi_bin,
            "agentapi_ok": agentapi_ok,
            "agentapi_note": agentapi_note,
            "agy_bin": self.config.agy_bin,
            "agy_version": agy_version,
            "brain_dirs": brain_counts,
            "thinking_tiers": merged_tiers,
        }

    def list_sessions(
        self,
        cwd: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 20,
        surface: str = "all",
    ) -> Dict[str, Any]:
        limit = max(1, min(100, int(limit)))
        surf_filter = surface.strip().lower() if surface else "all"
        raw_dirs = self._find_session_dirs(surface=surf_filter)

        needle = query.strip().lower() if query else ""
        cwd_needle = (
            os.path.abspath(os.path.expanduser(cwd)).lower() if cwd else ""
        )

        results: List[Dict[str, Any]] = []
        for surf, sid, sdir, mtime in raw_dirs:
            summary = self._quick_session_summary(surf, sdir, mtime)
            haystack = " ".join(
                [
                    summary.session_id,
                    summary.title,
                    summary.preview,
                    " ".join(summary.extra.get("artifacts", [])),
                ]
            ).lower()
            if needle and needle not in haystack:
                continue
            if cwd_needle and cwd_needle not in haystack:
                # Try live metadata if cwd filter requested on top candidates
                if surf == "app" and len(results) < 10:
                    meta = self._get_live_metadata(sid)
                    meta_str = json.dumps(meta, ensure_ascii=False).lower()
                    if cwd_needle not in meta_str:
                        continue
                    summary.cwd = cwd or ""
                else:
                    continue
            results.append(summary.to_dict())
            if len(results) >= limit:
                break

        return {
            "ok": True,
            "platform": "antigravity",
            "surface": surf_filter,
            "sessions": results,
        }

    def _load_full_steps(
        self, session_dir: Path, needed_indices: Set[int]
    ) -> Dict[int, Dict[str, Any]]:
        if not needed_indices:
            return {}
        full_path = session_dir / ".system_generated" / "logs" / "transcript_full.jsonl"
        if not full_path.is_file():
            return {}
        loaded: Dict[int, Dict[str, Any]] = {}
        try:
            with full_path.open("r", encoding="utf-8", errors="replace") as fh:
                for line_idx, line in enumerate(fh):
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    s_idx = obj.get("step_index", line_idx)
                    if s_idx in needed_indices:
                        loaded[int(s_idx)] = obj
                        if len(loaded) == len(needed_indices):
                            break
        except OSError:
            pass
        return loaded

    def read_session(
        self,
        session_id: str,
        mode: str = "summary",
        offset: int = 0,
        limit: int = 15,
        include_thinking: bool = False,
    ) -> Dict[str, Any]:
        located = self._locate_session(session_id)
        if located is None:
            return {
                "ok": False,
                "platform": "antigravity",
                "session_id": session_id,
                "error": f"Antigravity session '{session_id}' not found in discovered brain directories.",
            }
        surface, session_dir = located
        sid = session_dir.name
        mode = mode if mode in ("summary", "turns", "full") else "summary"
        offset = max(0, int(offset))
        limit = max(1, min(100, int(limit)))

        transcript = session_dir / ".system_generated" / "logs" / "transcript.jsonl"
        steps: List[Dict[str, Any]] = []
        if transcript.is_file():
            with transcript.open("r", encoding="utf-8", errors="replace") as fh:
                for line_idx, line in enumerate(fh):
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                        if isinstance(obj, dict):
                            obj.setdefault("step_index", line_idx)
                            steps.append(obj)
                    except json.JSONDecodeError:
                        continue

        # Group steps into user/assistant turns
        grouped_turns: List[Dict[str, Any]] = []
        current_turn: Optional[Dict[str, Any]] = None
        model_name = ""
        created_at = ""
        updated_at = ""
        last_status = ""

        for st in steps:
            if not created_at and st.get("created_at"):
                created_at = str(st["created_at"])
            if st.get("created_at"):
                updated_at = str(st["created_at"])
            if st.get("model"):
                model_name = str(st["model"])
            if st.get("status"):
                last_status = str(st["status"])

            stype = str(st.get("type") or "")
            if stype == "USER_INPUT":
                if current_turn is not None:
                    grouped_turns.append(current_turn)
                current_turn = {
                    "started_at": str(st.get("created_at") or ""),
                    "completed_at": str(st.get("created_at") or ""),
                    "status": str(st.get("status") or ""),
                    "steps": [st],
                }
            else:
                if current_turn is None:
                    current_turn = {
                        "started_at": str(st.get("created_at") or ""),
                        "completed_at": str(st.get("created_at") or ""),
                        "status": str(st.get("status") or ""),
                        "steps": [],
                    }
                current_turn["steps"].append(st)
                if st.get("created_at"):
                    current_turn["completed_at"] = str(st["created_at"])
                if st.get("status"):
                    current_turn["status"] = str(st["status"])

        if current_turn is not None:
            grouped_turns.append(current_turn)

        total_turns = len(grouped_turns)
        if mode == "summary":
            if total_turns <= 3:
                selected_indices = list(range(total_turns))
            else:
                selected_indices = [0] + list(range(total_turns - 2, total_turns))
        else:
            selected_indices = list(range(total_turns))[offset : offset + limit]

        full_map: Dict[int, Dict[str, Any]] = {}
        if mode == "full":
            needed: Set[int] = set()
            for idx in selected_indices:
                for st in grouped_turns[idx]["steps"]:
                    if st.get("truncated_fields"):
                        needed.add(int(st.get("step_index", -1)))
            needed.discard(-1)
            full_map = self._load_full_steps(session_dir, needed)

        max_text = 1500 if mode == "summary" else (3000 if mode == "turns" else 6000)
        parsed_turns: List[TurnSummary] = []

        for idx in selected_indices:
            grp = grouped_turns[idx]
            user_parts: List[str] = []
            assistant_parts: List[str] = []
            tools_used: List[str] = []
            raw_items: List[Dict[str, Any]] = []

            for st in grp["steps"]:
                step_idx = int(st.get("step_index", -1))
                eff = full_map.get(step_idx, st) if mode == "full" else st
                stype = str(eff.get("type") or "")
                content = eff.get("content")
                content_str = (
                    content
                    if isinstance(content, str)
                    else json.dumps(content, ensure_ascii=False)
                    if content is not None
                    else ""
                )

                if stype == "USER_INPUT":
                    if content_str:
                        user_parts.append(content_str)
                elif stype == "PLANNER_RESPONSE":
                    if content_str:
                        assistant_parts.append(content_str)
                    tcalls = eff.get("tool_calls") or []
                    if isinstance(tcalls, list):
                        for tc in tcalls:
                            if isinstance(tc, dict):
                                name = (
                                    tc.get("name")
                                    or (tc.get("function") or {}).get("name")
                                    or "tool"
                                )
                                tools_used.append(str(name))
                if mode == "full":
                    item_entry: Dict[str, Any] = {
                        "step_index": step_idx,
                        "type": stype,
                        "status": eff.get("status"),
                        "content": truncate_text(content_str, 6000),
                    }
                    if include_thinking and eff.get("thinking"):
                        item_entry["thinking"] = truncate_text(
                            str(eff["thinking"]), 4000
                        )
                    if eff.get("tool_calls"):
                        item_entry["tool_calls"] = eff["tool_calls"]
                    raw_items.append(item_entry)

            parsed_turns.append(
                TurnSummary(
                    index=idx,
                    turn_id=f"turn-{idx}",
                    status=grp["status"],
                    started_at=grp["started_at"],
                    completed_at=grp["completed_at"],
                    user_text=truncate_text("\n".join(user_parts).strip(), max_text),
                    assistant_text=truncate_text(
                        "\n\n".join(assistant_parts).strip(), max_text
                    ),
                    tools_used=tools_used[:30],
                    items=raw_items if mode == "full" else [],
                )
            )

        artifacts = [a["filename"] for a in _list_artifacts_in_dir(session_dir)]
        meta = self._get_live_metadata(sid) if surface == "app" else {}
        first_user = (
            parsed_turns[0].user_text
            if parsed_turns and parsed_turns[0].user_text
            else ""
        )
        clean_first = _clean_prompt_preview(first_user)
        title = str(meta.get("title") or "").strip() or (
            truncate_text(clean_first, 100)
            if clean_first
            else sid
        )

        detail = SessionDetail(
            platform="antigravity",
            session_id=sid,
            surface=surface,
            title=title,
            cwd=_extract_workspace_from_meta(meta),
            model=model_name,
            created_at=created_at,
            updated_at=updated_at,
            status=last_status,
            total_turns=total_turns,
            mode=mode,
            turns=parsed_turns,
            artifacts=artifacts,
            extra={
                "brain_dir": str(session_dir),
                "step_count": len(steps),
                "metadata": meta,
            },
        )
        return {"ok": True, **detail.to_dict()}

    def read_artifacts(
        self,
        session_id: str,
        filename: Optional[str] = None,
        start_line: int = 1,
        end_line: int = 400,
    ) -> Dict[str, Any]:
        located = self._locate_session(session_id)
        if located is None:
            return {
                "ok": False,
                "platform": "antigravity",
                "session_id": session_id,
                "error": f"Antigravity session '{session_id}' not found.",
            }
        surface, session_dir = located
        sid = session_dir.name
        artifacts = _list_artifacts_in_dir(session_dir)

        if not filename or not filename.strip():
            return {
                "ok": True,
                "platform": "antigravity",
                "session_id": sid,
                "surface": surface,
                "artifacts": artifacts,
            }

        rel_req = filename.strip().lstrip("/")
        base_resolved = session_dir.resolve()
        target = (session_dir / rel_req).resolve()
        try:
            target.relative_to(base_resolved)
        except ValueError:
            return {
                "ok": False,
                "platform": "antigravity",
                "session_id": sid,
                "error": f"Invalid artifact path '{filename}': traversal outside session directory is blocked.",
            }

        if not target.is_file():
            return {
                "ok": False,
                "platform": "antigravity",
                "session_id": sid,
                "error": f"Artifact '{filename}' not found. Available: {[a['filename'] for a in artifacts]}",
            }

        start_l = max(1, int(start_line))
        end_l = max(start_l, int(end_line))
        all_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total_lines = len(all_lines)
        selected = all_lines[start_l - 1 : end_l]
        content = "\n".join(selected)
        content = truncate_text(content, 32768)

        return {
            "ok": True,
            "platform": "antigravity",
            "session_id": sid,
            "surface": surface,
            "filename": rel_req,
            "start_line": start_l,
            "end_line": min(end_l, total_lines),
            "total_lines": total_lines,
            "content": content,
        }

    def _max_step_index(self, session_id: str) -> int:
        located = self._locate_session(session_id)
        if located is None:
            return -1
        _, session_dir = located
        transcript = session_dir / ".system_generated" / "logs" / "transcript.jsonl"
        if not transcript.is_file():
            return -1
        max_idx = -1
        try:
            with transcript.open("r", encoding="utf-8", errors="replace") as fh:
                for line_idx, line in enumerate(fh):
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                        idx = int(obj.get("step_index", line_idx))
                        if idx > max_idx:
                            max_idx = idx
                    except Exception:
                        max_idx = max(max_idx, line_idx)
        except OSError:
            pass
        return max_idx

    def _poll_for_reply(
        self,
        session_id: str,
        prev_step_index: int,
        timeout_sec: float,
    ) -> Tuple[bool, str, str]:
        deadline = time.time() + timeout_sec

        while time.time() < deadline:
            located = self._locate_session(session_id)
            if located is not None:
                _, sdir = located
                transcript = sdir / ".system_generated" / "logs" / "transcript.jsonl"
                if transcript.is_file():
                    new_steps: List[Dict[str, Any]] = []
                    try:
                        with transcript.open("r", encoding="utf-8", errors="replace") as fh:
                            for line_idx, line in enumerate(fh):
                                raw = line.strip()
                                if not raw:
                                    continue
                                try:
                                    obj = json.loads(raw)
                                except json.JSONDecodeError:
                                    continue
                                sidx = int(obj.get("step_index", line_idx))
                                if sidx > prev_step_index:
                                    new_steps.append(obj)
                    except OSError:
                        new_steps = []

                    # Check latest planner response or error
                    for st in reversed(new_steps):
                        st_type = str(st.get("type") or "")
                        st_status = str(st.get("status") or "")
                        if st_status == "ERROR":
                            err = str(st.get("content") or "Antigravity step error")
                            return True, "", err
                        if st_type == "PLANNER_RESPONSE" and st_status == "DONE":
                            content = str(st.get("content") or "").strip()
                            tcalls = st.get("tool_calls") or []
                            if content and not tcalls:
                                return True, content, ""
                            if content and tcalls:
                                break
            time.sleep(1.0)

        return False, "", ""

    def _spawn_background_poller(
        self,
        job_id: str,
        session_id: str,
        prev_step_index: int,
        max_bg_timeout: float = 1800.0,
    ) -> None:
        def _runner() -> None:
            try:
                done, reply, err = self._poll_for_reply(
                    session_id, prev_step_index, timeout_sec=max_bg_timeout
                )
                if done:
                    self.store.upsert_job(
                        job_id=job_id,
                        target_platform="antigravity",
                        session_id=session_id,
                        status="failed" if err else "completed",
                        result_text=reply,
                        error_text=err,
                    )
                else:
                    self.store.upsert_job(
                        job_id=job_id,
                        target_platform="antigravity",
                        session_id=session_id,
                        status="timeout",
                        error_text=f"Poller timed out after {int(max_bg_timeout)}s",
                    )
            except Exception as exc:
                self.store.upsert_job(
                    job_id=job_id,
                    target_platform="antigravity",
                    session_id=session_id,
                    status="failed",
                    error_text=str(exc),
                )

        t = threading.Thread(target=_runner, name=f"agy-job-{job_id}", daemon=True)
        t.start()
        self._bg_threads = [th for th in self._bg_threads if th.is_alive()]
        self._bg_threads.append(t)

    def create_session(
        self,
        prompt: str,
        cwd: Optional[str] = None,
        title: Optional[str] = None,
        model: Optional[str] = None,
        target_surface: str = "auto",
        permission_level: Optional[str] = None,
        thinking_level: Optional[str] = None,
        profile: Optional[str] = None,
        wait: bool = True,
        timeout_sec: Optional[int] = None,
    ) -> ActionResult:
        if not prompt or not prompt.strip():
            return ActionResult(
                ok=False,
                platform="antigravity",
                action="create_session",
                error="prompt cannot be empty",
            )

        timeout = float(timeout_sec or self.config.default_timeout_sec)
        surf = (target_surface or "auto").strip().lower()
        eff_perm = _resolve_antigravity_permission(permission_level)
        eff_model, cli_effort, norm_tl = _resolve_antigravity_thinking(
            thinking_level=thinking_level, model=model, config=self.config
        )
        work_dir = (
            os.path.abspath(os.path.expanduser(cwd.strip()))
            if cwd and cwd.strip()
            else ""
        )
        hooks_active = _antigravity_hooks_installed(self.config)
        requested_profile = profile.strip() if (profile and profile.strip()) else ""
        readonly_profile_ready = _readonly_profile_installed(self.config)
        eff_profile = requested_profile or (
            "bridge-readonly"
            if (eff_perm == "read_only" and readonly_profile_ready)
            else ""
        )
        auto_readonly_profile = bool(
            not requested_profile and eff_profile == "bridge-readonly"
        )
        if eff_perm == "read_only" and eff_profile:
            enforcement = (
                "profile(bridge-readonly)+pre_invocation_hook+prompt"
                if hooks_active
                else "profile(bridge-readonly)+prompt"
            )
        else:
            enforcement = "pre_invocation_hook+prompt" if hooks_active else "prompt_only"
        applied_settings: Dict[str, Any] = {
            "permission_level": eff_perm,
            "thinking_level": norm_tl,
            "model": eff_model,
            "profile": eff_profile or None,
            "enforcement": enforcement,
        }

        full_prompt = prompt.strip()
        if work_dir and work_dir not in full_prompt:
            full_prompt = f"[Workspace: {work_dir}]\n\n{full_prompt}"
        if permission_level is not None or eff_perm in ("read_only", "workspace_auto"):
            policy_header = (
                f"[Bridge Policy: permission_level={eff_perm}"
                + (f" | workspace={work_dir}" if work_dir else "")
                + "]"
            )
            if eff_perm == "read_only":
                policy_header += " (Do NOT edit files or run mutating commands.)"
            full_prompt = f"{policy_header}\n{full_prompt}"

        if surf in ("auto", "app") and self.config.agentapi_bin:
            def _invoke_agentapi(
                selected_profile: str,
            ) -> Tuple[subprocess.CompletedProcess, Dict[str, Any], str]:
                cmd = [self.config.agentapi_bin, "new-conversation"]
                if eff_model:
                    cmd.append(f"--model={eff_model}")
                if title and title.strip():
                    cmd.append(f"--title={title.strip()}")
                if selected_profile:
                    cmd.append(f"--profile={selected_profile}")
                cmd.append(full_prompt)
                res = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=20
                )
                parsed_out = _parse_agentapi_output(res.stdout)
                conv_id = str(
                    parsed_out.get("conversation_id")
                    or parsed_out.get("conversationId")
                    or parsed_out.get("id")
                    or ""
                )
                return res, parsed_out, conv_id

            try:
                proc, parsed, cid = _invoke_agentapi(eff_profile)
                if auto_readonly_profile and (
                    proc.returncode != 0 or parsed.get("error") or not cid
                ):
                    first_err = str(
                        parsed.get("error")
                        or proc.stderr
                        or proc.stdout
                        or f"exit {proc.returncode}"
                    ).strip()
                    proc, parsed, cid = _invoke_agentapi("")
                    applied_settings["profile"] = None
                    applied_settings["profile_fallback"] = (
                        f"Retried without --profile=bridge-readonly: {first_err}"
                    )
                    applied_settings["enforcement"] = (
                        "pre_invocation_hook+prompt" if hooks_active else "prompt_only"
                    )
                if proc.returncode == 0 and not parsed.get("error") and cid:
                    self.store.set_session_policy(
                        platform="antigravity",
                        session_id=cid,
                        permission_level=eff_perm,
                        allowed_cwd=work_dir,
                        thinking_level=norm_tl or "",
                    )
                    job_id = f"job_{uuid.uuid4().hex[:12]}"
                    self.store.upsert_job(
                        job_id=job_id,
                        target_platform="antigravity",
                        session_id=cid,
                        status="running",
                        prompt_preview=full_prompt[:240],
                    )
                    if not wait:
                        self._spawn_background_poller(job_id, cid, -1)
                        return ActionResult(
                            ok=True,
                            platform="antigravity",
                            action="create_session",
                            session_id=cid,
                            job_id=job_id,
                            status="running",
                            surface="app",
                            data={"applied_settings": applied_settings},
                        )
                    done, reply, err = self._poll_for_reply(
                        cid, prev_step_index=-1, timeout_sec=timeout
                    )
                    if not done:
                        self._spawn_background_poller(job_id, cid, -1)
                        return ActionResult(
                            ok=True,
                            platform="antigravity",
                            action="create_session",
                            session_id=cid,
                            job_id=job_id,
                            status="running",
                            surface="app",
                            data={
                                "applied_settings": applied_settings,
                                "note": f"Conversation created and running; still active after {int(timeout)}s.",
                            },
                        )
                    self.store.upsert_job(
                        job_id=job_id,
                        target_platform="antigravity",
                        session_id=cid,
                        status="failed" if err else "completed",
                        result_text=reply,
                        error_text=err,
                    )
                    return ActionResult(
                        ok=not bool(err),
                        platform="antigravity",
                        action="create_session",
                        session_id=cid,
                        job_id=job_id,
                        status="failed" if err else "completed",
                        surface="app",
                        reply_text=reply,
                        error=err,
                        data={"applied_settings": applied_settings},
                    )
                err_msg = str(
                    parsed.get("error") or proc.stderr or proc.stdout or f"exit {proc.returncode}"
                ).strip()
                if surf == "app" or not self.config.agy_bin:
                    return ActionResult(
                        ok=False,
                        platform="antigravity",
                        action="create_session",
                        surface="app",
                        error=f"agentapi new-conversation failed: {err_msg}",
                    )
            except Exception as exc:
                if surf == "app" or not self.config.agy_bin:
                    return ActionResult(
                        ok=False,
                        platform="antigravity",
                        action="create_session",
                        surface="app",
                        error=f"agentapi new-conversation error: {exc}",
                    )

        if surf in ("auto", "cli") and self.config.agy_bin:
            return self._run_agy_cli(
                action="create_session",
                prompt=full_prompt,
                cwd=cwd,
                model=eff_model,
                cli_effort=cli_effort,
                permission_level=eff_perm,
                conversation_id=None,
                timeout=timeout,
            )

        return ActionResult(
            ok=False,
            platform="antigravity",
            action="create_session",
            error="Neither Antigravity agentapi nor agy CLI is available or reachable.",
        )

    def _run_agy_cli(
        self,
        action: str,
        prompt: str,
        cwd: Optional[str],
        model: Optional[str],
        conversation_id: Optional[str],
        timeout: float,
        cli_effort: Optional[str] = None,
        permission_level: Optional[str] = None,
    ) -> ActionResult:
        if not self.config.agy_bin:
            return ActionResult(
                ok=False,
                platform="antigravity",
                action=action,
                error="agy CLI not found",
            )
        cmd = [self.config.agy_bin]
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        cmd.extend(["-p", prompt, "--output-format", "json"])
        if model and model.strip():
            cmd.extend(["--model", model.strip()])
        if cli_effort:
            cmd.extend(["--effort", cli_effort])
        if permission_level == "read_only":
            cmd.extend(["--mode", "plan", "--sandbox"])
        elif permission_level == "supervised":
            cmd.append("--sandbox")
        elif permission_level == "workspace_auto":
            cmd.extend(["--mode", "accept-edits", "--sandbox"])
        elif permission_level == "full_access":
            cmd.append("--dangerously-skip-permissions")

        work_dir = (
            os.path.abspath(os.path.expanduser(cwd.strip()))
            if cwd and cwd.strip()
            else None
        )
        try:
            proc = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return ActionResult(
                ok=False,
                platform="antigravity",
                action=action,
                session_id=conversation_id,
                status="timeout",
                surface="cli",
                error=f"agy CLI timed out after {int(timeout)}s",
            )

        raw = (proc.stdout or "").strip()
        parsed: Dict[str, Any] = {}
        if raw:
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    parsed = obj
            except json.JSONDecodeError:
                pass
        cid = str(
            parsed.get("conversation_id")
            or parsed.get("session_id")
            or conversation_id
            or ""
        )
        reply = str(parsed.get("response") or parsed.get("text") or raw)
        ok = proc.returncode == 0
        applied = {
            "permission_level": permission_level or "supervised",
            "effort": cli_effort,
            "model": model,
            "enforcement": "agy_cli_flags",
        }
        return ActionResult(
            ok=ok,
            platform="antigravity",
            action=action,
            session_id=cid or None,
            status="completed" if ok else "failed",
            surface="cli",
            reply_text=reply,
            error="" if ok else (proc.stderr or raw or f"exit {proc.returncode}").strip(),
            data={"applied_settings": applied},
        )

    def send_message(
        self,
        session_id: str,
        message: str,
        title: Optional[str] = None,
        target_surface: str = "auto",
        permission_level: Optional[str] = None,
        thinking_level: Optional[str] = None,
        wait: bool = True,
        timeout_sec: Optional[int] = None,
    ) -> ActionResult:
        sid = session_id.strip()
        if not sid or not message or not message.strip():
            return ActionResult(
                ok=False,
                platform="antigravity",
                action="send_message",
                error="Both session_id and message are required.",
            )

        timeout = float(timeout_sec or self.config.default_timeout_sec)
        surf = (target_surface or "auto").strip().lower()
        located = self._locate_session(sid)
        detected_surface = located[0] if located else ""
        if located:
            sid = located[1].name

        eff_perm = (
            _resolve_antigravity_permission(permission_level)
            if permission_level is not None
            else None
        )
        _, cli_effort, norm_tl = _resolve_antigravity_thinking(
            thinking_level=thinking_level, model=None, config=self.config
        )
        if eff_perm is not None:
            self.store.set_session_policy(
                platform="antigravity",
                session_id=sid,
                permission_level=eff_perm,
                thinking_level=norm_tl or "",
            )

        use_cli = surf == "cli" or (
            surf == "auto" and detected_surface == "cli" and bool(self.config.agy_bin)
        )
        if use_cli:
            return self._run_agy_cli(
                action="send_message",
                prompt=message.strip(),
                cwd=None,
                model=None,
                cli_effort=cli_effort,
                permission_level=eff_perm,
                conversation_id=sid,
                timeout=timeout,
            )

        if not self.config.agentapi_bin:
            if self.config.agy_bin:
                return self._run_agy_cli(
                    action="send_message",
                    prompt=message.strip(),
                    cwd=None,
                    model=None,
                    cli_effort=cli_effort,
                    permission_level=eff_perm,
                    conversation_id=sid,
                    timeout=timeout,
                )
            return ActionResult(
                ok=False,
                platform="antigravity",
                action="send_message",
                session_id=sid,
                error="Antigravity agentapi binary not found.",
            )

        prev_idx = self._max_step_index(sid)
        deliver_text = message.strip()
        if eff_perm is not None:
            deliver_text = f"[Bridge Policy Update: permission_level={eff_perm}]\n{deliver_text}"

        cmd = [self.config.agentapi_bin, "send-message"]
        if title and title.strip():
            cmd.append(f"--title={title.strip()}")
        cmd.extend([sid, deliver_text])

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        except Exception as exc:
            return ActionResult(
                ok=False,
                platform="antigravity",
                action="send_message",
                session_id=sid,
                surface="app",
                error=str(exc),
            )

        parsed = _parse_agentapi_output(proc.stdout)
        if proc.returncode != 0 or parsed.get("error"):
            err_msg = str(
                parsed.get("error") or proc.stderr or proc.stdout or f"exit {proc.returncode}"
            ).strip()
            return ActionResult(
                ok=False,
                platform="antigravity",
                action="send_message",
                session_id=sid,
                surface="app",
                error=f"agentapi send-message failed: {err_msg}",
            )

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        self.store.upsert_job(
            job_id=job_id,
            target_platform="antigravity",
            session_id=sid,
            status="running",
            prompt_preview=deliver_text[:240],
        )

        applied_send: Dict[str, Any] = {
            k: v
            for k, v in {
                "permission_level": eff_perm,
                "thinking_level": norm_tl,
            }.items()
            if v is not None
        }
        if not wait:
            self._spawn_background_poller(job_id, sid, prev_idx)
            return ActionResult(
                ok=True,
                platform="antigravity",
                action="send_message",
                session_id=sid,
                job_id=job_id,
                status="running",
                surface="app",
                data={"applied_settings": applied_send} if applied_send else {},
            )

        done, reply, err = self._poll_for_reply(
            sid, prev_step_index=prev_idx, timeout_sec=timeout
        )
        if not done:
            self._spawn_background_poller(job_id, sid, prev_idx)
            send_data: Dict[str, Any] = {
                "note": f"Message delivered; agent still responding after {int(timeout)}s."
            }
            if applied_send:
                send_data["applied_settings"] = applied_send
            return ActionResult(
                ok=True,
                platform="antigravity",
                action="send_message",
                session_id=sid,
                job_id=job_id,
                status="running",
                surface="app",
                data=send_data,
            )

        self.store.upsert_job(
            job_id=job_id,
            target_platform="antigravity",
            session_id=sid,
            status="failed" if err else "completed",
            result_text=reply,
            error_text=err,
        )
        return ActionResult(
            ok=not bool(err),
            platform="antigravity",
            action="send_message",
            session_id=sid,
            job_id=job_id,
            status="failed" if err else "completed",
            surface="app",
            reply_text=reply,
            error=err,
            data={"applied_settings": applied_send} if applied_send else {},
        )

    def manage_session(
        self,
        session_id: str,
        action: str,
        job_id: Optional[str] = None,
    ) -> ActionResult:
        sid = session_id.strip()
        act = action.strip().lower()
        if act != "status":
            return ActionResult(
                ok=False,
                platform="antigravity",
                action=act,
                session_id=sid,
                error=(
                    f"Action '{act}' is not exposed by Antigravity agentapi "
                    "(supports get-conversation-metadata, new-conversation, send-message)."
                ),
                data={"supported": False},
            )

        located = self._locate_session(sid)
        surface = located[0] if located else ""
        if located:
            sid = located[1].name
        meta = self._get_live_metadata(sid) if self.config.agentapi_bin else {}
        job = (
            self.store.get_job(job_id)
            if job_id
            else (self.store.list_jobs(session_id=sid, limit=1) or [None])[0]
        )

        last_step_info: Dict[str, Any] = {}
        if located:
            transcript = located[1] / ".system_generated" / "logs" / "transcript.jsonl"
            if transcript.is_file():
                try:
                    last_line = ""
                    with transcript.open("r", encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            if line.strip():
                                last_line = line.strip()
                    if last_line:
                        obj = json.loads(last_line)
                        last_step_info = {
                            "step_index": obj.get("step_index"),
                            "type": obj.get("type"),
                            "status": obj.get("status"),
                            "created_at": obj.get("created_at"),
                        }
                except Exception:
                    pass

        return ActionResult(
            ok=bool(located or meta or job),
            platform="antigravity",
            action="status",
            session_id=sid,
            job_id=job["job_id"] if job else None,
            surface=surface or "app",
            status=job["status"]
            if job
            else str(last_step_info.get("status") or ("active" if meta else "unknown")),
            reply_text=job.get("result_text", "") if job else "",
            error=job.get("error_text", "") if job else "",
            data={
                "metadata": meta,
                "last_step": last_step_info,
                "job": job,
            },
        )

    def search_sessions(self, query: str, limit: int = 10) -> Dict[str, Any]:
        needle = query.strip().lower()
        if not needle:
            return self.list_sessions(limit=limit)

        limit = max(1, min(100, int(limit)))
        matches: List[Dict[str, Any]] = []
        for surf, sid, sdir, mtime in self._find_session_dirs(surface="all"):
            summary = self._quick_session_summary(surf, sdir, mtime)
            matched = needle in (
                f"{summary.session_id} {summary.title} {summary.preview} {' '.join(summary.extra.get('artifacts', []))}"
            ).lower()
            if not matched:
                transcript = sdir / ".system_generated" / "logs" / "transcript.jsonl"
                if transcript.is_file():
                    try:
                        with transcript.open(
                            "r", encoding="utf-8", errors="replace"
                        ) as fh:
                            for line_idx, line in enumerate(fh):
                                if line_idx > 250:
                                    break
                                if needle in line.lower():
                                    matched = True
                                    break
                    except OSError:
                        pass
            if matched:
                matches.append(summary.to_dict())
                if len(matches) >= limit:
                    break

        return {
            "ok": True,
            "platform": "antigravity",
            "query": query,
            "sessions": matches,
        }
