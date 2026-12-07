"""Unit tests for dynamic config discovery and SQLite BridgeStore."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from agent_bridge.config import discover_config, find_latest_codex_sqlite
from agent_bridge.store import BridgeStore, HopLimitError, redact_secrets


def _make_exec(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class TestConfigAndStore(unittest.TestCase):
    def test_discover_config_nvm_and_brain_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            _make_exec(home / ".nvm" / "versions" / "node" / "v20.1.0" / "bin" / "codex")
            _make_exec(home / ".nvm" / "versions" / "node" / "v22.5.0" / "bin" / "codex")
            _make_exec(home / ".gemini" / "antigravity" / "bin" / "agentapi")
            (home / ".gemini" / "antigravity" / "brain").mkdir(parents=True)
            (home / ".gemini" / "antigravity-cli" / "brain").mkdir(parents=True)
            (home / ".gemini" / "antigravity-ide" / "brain").mkdir(parents=True)
            (home / ".agent-bridge").mkdir(parents=True)
            (home / ".agent-bridge" / "config.json").write_text(
                '{"antigravity_thinking_models": {"xhigh": "gemini-custom-xhigh"}}',
                encoding="utf-8",
            )

            cfg = discover_config(env={"PATH": ""}, home=home)
            self.assertEqual(
                cfg.antigravity_thinking_models.get("xhigh"),
                "gemini-custom-xhigh",
            )
            self.assertEqual(
                cfg.codex_bin,
                str((home / ".nvm" / "versions" / "node" / "v22.5.0" / "bin" / "codex").resolve()),
            )
            self.assertEqual(
                cfg.agentapi_bin,
                str((home / ".gemini" / "antigravity" / "bin" / "agentapi").resolve()),
            )
            self.assertEqual(list(cfg.antigravity_brain_dirs.keys()), ["app", "cli", "ide"])

    def test_find_latest_codex_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            codex_home = Path(tmp)
            (codex_home / "state_4.sqlite").write_bytes(b"")
            (codex_home / "state_5.sqlite").write_bytes(b"")
            (codex_home / "state_10.sqlite").write_bytes(b"")
            latest = find_latest_codex_sqlite(codex_home, "state")
            self.assertIsNotNone(latest)
            self.assertEqual(latest.name, "state_10.sqlite")

    def test_redact_secrets(self) -> None:
        sample = (
            "Authorization: Bearer abcdef1234567890 "
            "key=sk-proj-1234567890abcdef1234 "
            "gh=ghp_1234567890abcdef123456 "
            "google=AIzaSyDummyKey123456789012345"
        )
        redacted = redact_secrets(sample)
        self.assertNotIn("abcdef1234567890", redacted)
        self.assertNotIn("sk-proj-1234567890abcdef1234", redacted)
        self.assertNotIn("ghp_1234567890abcdef123456", redacted)
        self.assertNotIn("AIzaSyDummyKey123456789012345", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_store_links_mailbox_hops_and_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "bridge.db"
            store = BridgeStore(db_path, max_hops=3)

            # Non-existent DB fast check must not create the file
            empty_count = store.count_unread("codex")
            self.assertEqual(empty_count["count"], 0)
            self.assertFalse(db_path.exists())

            link1 = store.create_or_update_link(
                "agy-1", "codex-1", label="Test Pair", cwd="/tmp/proj"
            )
            link2 = store.create_or_update_link("agy-1", "codex-1", label="Updated Pair")
            self.assertEqual(link1["link_id"], link2["link_id"])
            self.assertEqual(link2["label"], "Updated Pair")

            msg = store.post_message(
                sender_platform="antigravity",
                recipient_platform="codex",
                link_id=link1["link_id"],
                subject="Review ready",
                content="Check token sk-ant-abcdefghijklmnopqrst",
                requires_reply=True,
                hop_count=0,
            )
            self.assertEqual(msg["recipient_session_id"], "codex-1")
            self.assertNotIn("abcdefghijklmnopqrst", msg["content"])

            unread = store.count_unread("codex", session_id="codex-1")
            self.assertEqual(unread["count"], 1)

            inbox = store.check_inbox(
                recipient_platform="codex", session_id="codex-1", mark_read=True
            )
            self.assertEqual(len(inbox), 1)
            self.assertEqual(inbox[0]["status"], "read")
            self.assertEqual(store.count_unread("codex", session_id="codex-1")["count"], 0)

            with self.assertRaises(HopLimitError):
                store.post_message(
                    sender_platform="codex",
                    recipient_platform="antigravity",
                    content="Loop bounce",
                    hop_count=3,
                )

            job = store.upsert_job(
                job_id="job_abc",
                target_platform="codex",
                session_id="codex-1",
                status="running",
                prompt_preview="Hello",
            )
            self.assertEqual(job["status"], "running")
            store.upsert_job(
                job_id="job_abc",
                target_platform="codex",
                session_id="codex-1",
                status="completed",
                result_text="Done!",
            )
            self.assertEqual(store.get_job("job_abc")["result_text"], "Done!")

            pol = store.set_session_policy(
                platform="antigravity",
                session_id="agy-pol-1",
                permission_level="workspace_auto",
                allowed_cwd="/tmp/repo",
                thinking_level="high",
            )
            self.assertEqual(pol["permission_level"], "workspace_auto")
            fetched = store.get_session_policy("antigravity", "agy-pol-1")
            self.assertIsNotNone(fetched)
            self.assertEqual(fetched["allowed_cwd"], "/tmp/repo")
            self.assertEqual(fetched["thinking_level"], "high")


if __name__ == "__main__":
    unittest.main()
