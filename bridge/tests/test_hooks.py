"""Unit tests for Antigravity PreInvocation and Codex UserPromptSubmit hooks."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent_bridge.config import BridgeConfig
from agent_bridge.hooks import build_hook_output
from agent_bridge.store import BridgeStore


class TestHooks(unittest.TestCase):
    def test_hooks_empty_and_unread_notifications(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = BridgeConfig(
                bridge_home=root / "bridge",
                db_path=root / "bridge" / "bridge.db",
                config_file=root / "bridge" / "config.json",
                codex_home=root / "codex",
            )

            # Empty/non-existent DB -> {}
            self.assertEqual(build_hook_output("antigravity", "{}", config=cfg), {})
            self.assertEqual(build_hook_output("codex", "not-json", config=cfg), {})

            store = BridgeStore(cfg.db_path)
            store.post_message(
                sender_platform="codex",
                recipient_platform="antigravity",
                recipient_session_id="agy-session-1",
                subject="PR review complete",
                content="Found 1 bug in handler.py",
                hop_count=0,
            )
            store.post_message(
                sender_platform="antigravity",
                recipient_platform="codex",
                recipient_session_id="codex-session-1",
                content="Please re-run pytest",
                hop_count=1,
            )

            agy_out = build_hook_output(
                "antigravity",
                json.dumps({"conversationId": "agy-session-1"}),
                config=cfg,
            )
            self.assertIn("injectSteps", agy_out)
            msg_text = agy_out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("PR review complete", msg_text)

            codex_out = build_hook_output(
                "codex",
                json.dumps({"threadId": "codex-session-1"}),
                config=cfg,
            )
            self.assertIn("hookSpecificOutput", codex_out)
            self.assertEqual(
                codex_out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit"
            )
            self.assertIn(
                "Please re-run pytest",
                codex_out["hookSpecificOutput"]["additionalContext"],
            )

    def test_antigravity_preinvocation_policy_reminders_and_removed_pretool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "workspace"
            ws.mkdir()
            cfg = BridgeConfig(
                bridge_home=root / "bridge",
                db_path=root / "bridge" / "bridge.db",
                config_file=root / "bridge" / "config.json",
                codex_home=root / "codex",
            )
            store = BridgeStore(cfg.db_path)

            # Removed/unknown platform returns {}
            self.assertEqual(
                build_hook_output(
                    "antigravity-pretool",
                    json.dumps({"conversationId": "any"}),
                    config=cfg,
                ),
                {},
            )

            # Normal user session without policy or unread -> {}
            self.assertEqual(
                build_hook_output(
                    "antigravity",
                    json.dumps({"conversationId": "unmanaged-1"}),
                    config=cfg,
                ),
                {},
            )

            # read_only policy emits policy reminder even when unread == 0
            store.set_session_policy(
                "antigravity", "agy-ro", "read_only", allowed_cwd=str(ws)
            )
            ro_out = build_hook_output(
                "antigravity",
                json.dumps({"conversationId": "agy-ro"}),
                config=cfg,
            )
            ro_msg = ro_out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[agent-bridge policy]", ro_msg)
            self.assertIn("permission_level=read_only", ro_msg)
            self.assertIn("do NOT edit files", ro_msg)
            self.assertIn(str(ws), ro_msg)

            # workspace_auto with allowed_cwd emits workspace reminder
            store.set_session_policy(
                "antigravity", "agy-ws", "workspace_auto", allowed_cwd=str(ws)
            )
            ws_out = build_hook_output(
                "antigravity",
                json.dumps({"conversationId": "agy-ws"}),
                config=cfg,
            )
            ws_msg = ws_out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("permission_level=workspace_auto", ws_msg)
            self.assertIn(str(ws), ws_msg)

            # full_access without allowed_cwd and unread == 0 -> {}
            store.set_session_policy("antigravity", "agy-full", "full_access")
            self.assertEqual(
                build_hook_output(
                    "antigravity",
                    json.dumps({"conversationId": "agy-full"}),
                    config=cfg,
                ),
                {},
            )

            # Policy reminder + unread mailbox message combine cleanly
            store.post_message(
                sender_platform="codex",
                recipient_platform="antigravity",
                recipient_session_id="agy-ro",
                subject="Sync check",
                content="Check latest diff",
                hop_count=0,
            )
            combined_out = build_hook_output(
                "antigravity",
                json.dumps({"conversationId": "agy-ro"}),
                config=cfg,
            )
            combined_msg = combined_out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[agent-bridge policy]", combined_msg)
            self.assertIn("unread mailbox message(s) from Codex", combined_msg)
            self.assertIn("\n\n", combined_msg)


if __name__ == "__main__":
    unittest.main()
