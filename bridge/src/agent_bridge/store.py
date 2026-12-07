"""Shared SQLite WAL mailbox, session pairing, job tracking, and guardrails."""

from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


class HopLimitError(ValueError):
    """Raised when cross-agent forwarding exceeds the configured max_hops limit."""


_SECRET_PATTERNS = [
    (re.compile(r"\b(Bearer)\s+[A-Za-z0-9._\-~+/=]{12,}", re.IGNORECASE), r"\1 [REDACTED]"),
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}"), "sk-[REDACTED]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "AIza[REDACTED]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), "[REDACTED_SLACK_TOKEN]"),
]


def redact_secrets(text: str) -> str:
    """Mask common API key and bearer token patterns before persisting notes."""
    if not text:
        return text
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS links (
    link_id TEXT PRIMARY KEY,
    agy_session_id TEXT NOT NULL,
    codex_session_id TEXT NOT NULL,
    label TEXT DEFAULT '',
    cwd TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(agy_session_id, codex_session_id)
);

CREATE TABLE IF NOT EXISTS messages (
    msg_id TEXT PRIMARY KEY,
    link_id TEXT DEFAULT '',
    sender_platform TEXT NOT NULL,
    sender_session_id TEXT DEFAULT '',
    recipient_platform TEXT NOT NULL,
    recipient_session_id TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    content TEXT NOT NULL,
    requires_reply INTEGER NOT NULL DEFAULT 0,
    hop_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'unread' CHECK(status IN ('unread', 'read', 'replied')),
    reply_to_msg_id TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    read_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    target_platform TEXT NOT NULL,
    session_id TEXT NOT NULL,
    turn_id TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    prompt_preview TEXT DEFAULT '',
    result_text TEXT DEFAULT '',
    error_text TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_policies (
    platform TEXT NOT NULL,
    session_id TEXT NOT NULL,
    permission_level TEXT NOT NULL,
    allowed_cwd TEXT DEFAULT '',
    thinking_level TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (platform, session_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_recipient
    ON messages(recipient_platform, status, recipient_session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_link
    ON messages(link_id, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_session
    ON jobs(target_platform, session_id, updated_at);
"""


def _row_to_dict(cursor: sqlite3.Cursor, row: tuple[Any, ...]) -> Dict[str, Any]:
    cols = [desc[0] for desc in cursor.description]
    return dict(zip(cols, row))


class BridgeStore:
    """Thread-safe SQLite WAL persistence for links, async messages, and jobs."""

    def __init__(self, db_path: Path, max_hops: int = 3) -> None:
        self.db_path = Path(db_path)
        self.max_hops = max(1, int(max_hops))
        self._lock = threading.RLock()
        self._initialized = False

    def _connect(self, ensure_schema: bool = True) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        if ensure_schema and not self._initialized:
            conn.executescript(_SCHEMA_SQL)
            conn.commit()
            self._initialized = True
        return conn

    def ensure_initialized(self) -> None:
        with self._lock:
            conn = self._connect(ensure_schema=True)
            conn.close()

    def create_or_update_link(
        self,
        agy_session_id: str,
        codex_session_id: str,
        label: Optional[str] = None,
        cwd: Optional[str] = None,
    ) -> Dict[str, Any]:
        agy_id = agy_session_id.strip()
        codex_id = codex_session_id.strip()
        if not agy_id or not codex_id:
            raise ValueError("Both agy_session_id and codex_session_id are required.")

        now = utc_now_iso()
        clean_label = redact_secrets((label or "").strip())
        clean_cwd = (cwd or "").strip()

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "SELECT * FROM links WHERE agy_session_id = ? AND codex_session_id = ?",
                    (agy_id, codex_id),
                )
                existing = cur.fetchone()
                if existing:
                    row_dict = _row_to_dict(cur, existing)
                    new_label = clean_label if clean_label else row_dict["label"]
                    new_cwd = clean_cwd if clean_cwd else row_dict["cwd"]
                    conn.execute(
                        "UPDATE links SET label = ?, cwd = ?, updated_at = ? WHERE link_id = ?",
                        (new_label, new_cwd, now, row_dict["link_id"]),
                    )
                    conn.commit()
                    cur2 = conn.execute(
                        "SELECT * FROM links WHERE link_id = ?", (row_dict["link_id"],)
                    )
                    return _row_to_dict(cur2, cur2.fetchone())

                link_id = f"lnk_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO links (
                        link_id, agy_session_id, codex_session_id, label, cwd, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (link_id, agy_id, codex_id, clean_label, clean_cwd, now, now),
                )
                conn.commit()
                cur2 = conn.execute("SELECT * FROM links WHERE link_id = ?", (link_id,))
                return _row_to_dict(cur2, cur2.fetchone())
            finally:
                conn.close()

    def get_link(self, link_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "SELECT * FROM links WHERE link_id = ?", (link_id.strip(),)
                )
                row = cur.fetchone()
                return _row_to_dict(cur, row) if row else None
            finally:
                conn.close()

    def list_links(
        self, session_id: Optional[str] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if session_id:
                    sid = session_id.strip()
                    cur = conn.execute(
                        """
                        SELECT * FROM links
                        WHERE agy_session_id = ? OR codex_session_id = ?
                        ORDER BY updated_at DESC LIMIT ?
                        """,
                        (sid, sid, max(1, int(limit))),
                    )
                else:
                    cur = conn.execute(
                        "SELECT * FROM links ORDER BY updated_at DESC LIMIT ?",
                        (max(1, int(limit)),),
                    )
                return [_row_to_dict(cur, r) for r in cur.fetchall()]
            finally:
                conn.close()

    def post_message(
        self,
        sender_platform: str,
        recipient_platform: str,
        content: str,
        sender_session_id: Optional[str] = None,
        recipient_session_id: Optional[str] = None,
        link_id: Optional[str] = None,
        subject: Optional[str] = None,
        requires_reply: bool = False,
        hop_count: int = 0,
        reply_to_msg_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        sender = sender_platform.strip().lower()
        recipient = recipient_platform.strip().lower()
        if sender not in ("antigravity", "codex"):
            raise ValueError(f"Unsupported sender_platform: {sender_platform}")
        if recipient not in ("antigravity", "codex"):
            raise ValueError(f"Unsupported recipient_platform: {recipient_platform}")
        if int(hop_count) >= self.max_hops:
            raise HopLimitError(
                f"Cross-agent hop_count={hop_count} reached max_hops={self.max_hops}. "
                "Stop automatic forwarding and report the current state to the user."
            )
        if not content or not content.strip():
            raise ValueError("Message content cannot be empty.")

        clean_link_id = (link_id or "").strip()
        clean_sender_sid = (sender_session_id or "").strip()
        clean_recipient_sid = (recipient_session_id or "").strip()

        with self._lock:
            conn = self._connect()
            try:
                if clean_link_id:
                    cur = conn.execute(
                        "SELECT * FROM links WHERE link_id = ?", (clean_link_id,)
                    )
                    row = cur.fetchone()
                    if not row:
                        raise ValueError(f"Unknown link_id: {clean_link_id}")
                    link = _row_to_dict(cur, row)
                    if not clean_sender_sid:
                        clean_sender_sid = (
                            link["agy_session_id"]
                            if sender == "antigravity"
                            else link["codex_session_id"]
                        )
                    if not clean_recipient_sid:
                        clean_recipient_sid = (
                            link["codex_session_id"]
                            if recipient == "codex"
                            else link["agy_session_id"]
                        )
                    conn.execute(
                        "UPDATE links SET updated_at = ? WHERE link_id = ?",
                        (utc_now_iso(), clean_link_id),
                    )

                msg_id = f"msg_{uuid.uuid4().hex[:12]}"
                now = utc_now_iso()
                clean_content = redact_secrets(content.strip())
                clean_subject = redact_secrets((subject or "").strip())
                clean_reply_to = (reply_to_msg_id or "").strip()

                conn.execute(
                    """
                    INSERT INTO messages (
                        msg_id, link_id, sender_platform, sender_session_id,
                        recipient_platform, recipient_session_id, subject, content,
                        requires_reply, hop_count, status, reply_to_msg_id, created_at, read_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, ?, '')
                    """,
                    (
                        msg_id,
                        clean_link_id,
                        sender,
                        clean_sender_sid,
                        recipient,
                        clean_recipient_sid,
                        clean_subject,
                        clean_content,
                        1 if requires_reply else 0,
                        int(hop_count),
                        clean_reply_to,
                        now,
                    ),
                )

                if clean_reply_to:
                    conn.execute(
                        "UPDATE messages SET status = 'replied' WHERE msg_id = ?",
                        (clean_reply_to,),
                    )

                conn.commit()
                cur2 = conn.execute(
                    "SELECT * FROM messages WHERE msg_id = ?", (msg_id,)
                )
                return _row_to_dict(cur2, cur2.fetchone())
            finally:
                conn.close()

    def check_inbox(
        self,
        recipient_platform: str,
        session_id: Optional[str] = None,
        link_id: Optional[str] = None,
        unread_only: bool = True,
        mark_read: bool = True,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        recipient = recipient_platform.strip().lower()
        if recipient not in ("antigravity", "codex"):
            raise ValueError(f"Unsupported recipient_platform: {recipient_platform}")

        clauses = ["recipient_platform = ?"]
        params: List[Any] = [recipient]

        if unread_only:
            clauses.append("status = 'unread'")
        if link_id:
            clauses.append("link_id = ?")
            params.append(link_id.strip())
        if session_id:
            clauses.append("(recipient_session_id = ? OR recipient_session_id = '')")
            params.append(session_id.strip())

        where_sql = " AND ".join(clauses)
        params.append(max(1, int(limit)))

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    f"SELECT * FROM messages WHERE {where_sql} ORDER BY created_at ASC LIMIT ?",
                    params,
                )
                items = [_row_to_dict(cur, row) for row in cur.fetchall()]
                if mark_read and items:
                    unread_ids = [
                        item["msg_id"] for item in items if item["status"] == "unread"
                    ]
                    if unread_ids:
                        now = utc_now_iso()
                        placeholders = ",".join("?" for _ in unread_ids)
                        conn.execute(
                            f"UPDATE messages SET status = 'read', read_at = ? WHERE msg_id IN ({placeholders})",
                            [now] + unread_ids,
                        )
                        conn.commit()
                        for item in items:
                            if item["msg_id"] in unread_ids:
                                item["status"] = "read"
                                item["read_at"] = now
                return items
            finally:
                conn.close()

    def count_unread(
        self, recipient_platform: str, session_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Fast read-only unread message check designed for lifecycle hooks (<10ms)."""
        if not self.db_path.is_file():
            return {"count": 0, "previews": []}

        recipient = recipient_platform.strip().lower()
        clauses = ["recipient_platform = ?", "status = 'unread'"]
        params: List[Any] = [recipient]
        if session_id:
            clauses.append("(recipient_session_id = ? OR recipient_session_id = '')")
            params.append(session_id.strip())

        where_sql = " AND ".join(clauses)
        try:
            conn = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=0.5
            )
            try:
                cur = conn.execute(
                    f"""
                    SELECT msg_id, sender_platform, sender_session_id, link_id, subject, content, hop_count, created_at
                    FROM messages
                    WHERE {where_sql}
                    ORDER BY created_at ASC
                    LIMIT 5
                    """,
                    params,
                )
                rows = [_row_to_dict(cur, r) for r in cur.fetchall()]
                cnt_cur = conn.execute(
                    f"SELECT COUNT(*) FROM messages WHERE {where_sql}",
                    params,
                )
                total = int(cnt_cur.fetchone()[0])
                previews = []
                for row in rows:
                    snippet = row["content"].replace("\n", " ")[:120]
                    previews.append(
                        {
                            "msg_id": row["msg_id"],
                            "sender_platform": row["sender_platform"],
                            "sender_session_id": row["sender_session_id"],
                            "link_id": row["link_id"],
                            "subject": row["subject"],
                            "snippet": snippet,
                            "hop_count": row["hop_count"],
                        }
                    )
                return {"count": total, "previews": previews}
            finally:
                conn.close()
        except sqlite3.Error:
            return {"count": 0, "previews": []}

    def upsert_job(
        self,
        job_id: str,
        target_platform: str,
        session_id: str,
        turn_id: str = "",
        status: str = "running",
        prompt_preview: str = "",
        result_text: str = "",
        error_text: str = "",
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        clean_prompt = redact_secrets(prompt_preview[:300])
        clean_result = redact_secrets(result_text)
        clean_error = redact_secrets(error_text)

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "SELECT created_at FROM jobs WHERE job_id = ?", (job_id,)
                )
                existing = cur.fetchone()
                created_at = existing[0] if existing else now
                conn.execute(
                    """
                    INSERT INTO jobs (
                        job_id, target_platform, session_id, turn_id, status,
                        prompt_preview, result_text, error_text, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        turn_id = CASE WHEN excluded.turn_id != '' THEN excluded.turn_id ELSE jobs.turn_id END,
                        status = excluded.status,
                        result_text = CASE WHEN excluded.result_text != '' THEN excluded.result_text ELSE jobs.result_text END,
                        error_text = CASE WHEN excluded.error_text != '' THEN excluded.error_text ELSE jobs.error_text END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        job_id,
                        target_platform,
                        session_id,
                        turn_id,
                        status,
                        clean_prompt,
                        clean_result,
                        clean_error,
                        created_at,
                        now,
                    ),
                )
                conn.commit()
                cur2 = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,))
                return _row_to_dict(cur2, cur2.fetchone())
            finally:
                conn.close()

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ?", (job_id.strip(),)
                )
                row = cur.fetchone()
                return _row_to_dict(cur, row) if row else None
            finally:
                conn.close()

    def list_jobs(
        self,
        session_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        clauses = ["1=1"]
        params: List[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id.strip())
        if status:
            clauses.append("status = ?")
            params.append(status.strip())
        where_sql = " AND ".join(clauses)
        params.append(max(1, int(limit)))

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    f"SELECT * FROM jobs WHERE {where_sql} ORDER BY updated_at DESC LIMIT ?",
                    params,
                )
                return [_row_to_dict(cur, r) for r in cur.fetchall()]
            finally:
                conn.close()

    def set_session_policy(
        self,
        platform: str,
        session_id: str,
        permission_level: str,
        allowed_cwd: Optional[str] = None,
        thinking_level: Optional[str] = None,
    ) -> Dict[str, Any]:
        plat = platform.strip().lower()
        sid = session_id.strip()
        if plat not in ("antigravity", "codex"):
            raise ValueError(f"Unsupported platform: {platform}")
        if not sid:
            raise ValueError("session_id is required")
        now = utc_now_iso()
        clean_cwd = (allowed_cwd or "").strip()
        clean_thinking = (thinking_level or "").strip().lower()
        clean_perm = permission_level.strip().lower()

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "SELECT created_at FROM session_policies WHERE platform = ? AND session_id = ?",
                    (plat, sid),
                )
                existing = cur.fetchone()
                created_at = existing[0] if existing else now
                conn.execute(
                    """
                    INSERT INTO session_policies (
                        platform, session_id, permission_level, allowed_cwd,
                        thinking_level, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(platform, session_id) DO UPDATE SET
                        permission_level = excluded.permission_level,
                        allowed_cwd = CASE WHEN excluded.allowed_cwd != '' THEN excluded.allowed_cwd ELSE session_policies.allowed_cwd END,
                        thinking_level = CASE WHEN excluded.thinking_level != '' THEN excluded.thinking_level ELSE session_policies.thinking_level END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        plat,
                        sid,
                        clean_perm,
                        clean_cwd,
                        clean_thinking,
                        created_at,
                        now,
                    ),
                )
                conn.commit()
                cur2 = conn.execute(
                    "SELECT * FROM session_policies WHERE platform = ? AND session_id = ?",
                    (plat, sid),
                )
                return _row_to_dict(cur2, cur2.fetchone())
            finally:
                conn.close()

    def get_session_policy(
        self, platform: str, session_id: str
    ) -> Optional[Dict[str, Any]]:
        """Fast read-only policy lookup for PreInvocation hooks (returns None if DB absent)."""
        if not self.db_path.is_file() or not session_id or not session_id.strip():
            return None
        plat = platform.strip().lower()
        sid = session_id.strip()
        try:
            conn = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=0.5
            )
            try:
                cur = conn.execute(
                    "SELECT * FROM session_policies WHERE platform = ? AND session_id = ?",
                    (plat, sid),
                )
                row = cur.fetchone()
                return _row_to_dict(cur, row) if row else None
            finally:
                conn.close()
        except sqlite3.Error:
            return None
