"""Shared normalized data types and formatting helpers for platform adapters."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def truncate_text(text: str, max_chars: int) -> str:
    """Truncate text cleanly while preserving a visible truncation indicator."""
    if not text or max_chars <= 0 or len(text) <= max_chars:
        return text
    dropped = len(text) - max_chars
    return f"{text[:max_chars]}\n... [truncated {dropped} chars]"


def timestamp_to_iso(value: Any) -> str:
    """Convert Unix seconds/milliseconds or ISO strings into normalized UTC ISO-8601."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return ""
        try:
            num = float(raw)
        except ValueError:
            return raw
        value = num
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts = ts / 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        except (OverflowError, OSError, ValueError):
            return str(value)
    return str(value)


@dataclass
class SessionSummary:
    platform: str
    session_id: str
    surface: str = ""
    title: str = ""
    preview: str = ""
    cwd: str = ""
    model: str = ""
    created_at: str = ""
    updated_at: str = ""
    archived: bool = False
    is_subagent: bool = False
    source: str = ""
    status: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TurnSummary:
    index: int
    turn_id: str = ""
    status: str = ""
    started_at: str = ""
    completed_at: str = ""
    user_text: str = ""
    assistant_text: str = ""
    tools_used: List[str] = field(default_factory=list)
    files_changed: List[str] = field(default_factory=list)
    items: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SessionDetail:
    platform: str
    session_id: str
    surface: str = ""
    title: str = ""
    cwd: str = ""
    model: str = ""
    created_at: str = ""
    updated_at: str = ""
    status: str = ""
    total_turns: int = 0
    mode: str = "summary"
    turns: List[TurnSummary] = field(default_factory=list)
    artifacts: List[str] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        return data


@dataclass
class ActionResult:
    ok: bool
    platform: str
    action: str
    session_id: Optional[str] = None
    turn_id: Optional[str] = None
    job_id: Optional[str] = None
    status: str = ""
    surface: str = ""
    reply_text: str = ""
    error: str = ""
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
