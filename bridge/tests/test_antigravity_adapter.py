"""Unit tests for AntigravityAdapter (transcript, full lazy load, artifacts, agentapi, agy)."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from agent_bridge.adapters.antigravity import AntigravityAdapter
from agent_bridge.config import BridgeConfig
from agent_bridge.store import BridgeStore

MOCK_AGENTAPI_SCRIPT = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

app_brain = Path(os.environ["MOCK_AGY_APP_BRAIN"])
args = sys.argv[1:]
if args == ["--help"]:
    print("Usage: agentapi <command>")
    raise SystemExit(0)

if args and args[0] == "get-conversation-metadata":
    sid = args[1]
    print(json.dumps({{
        "response": {{
            "conversationMetadata": {{
                "metadata": {{
                    "workspaces": [],
                    "workspaceUris": ["file:///tmp/ws"],
                    "mendelExperimentIds": [101, 102, 103],
                    "projectId": "proj-1",
                }}
            }}
        }}
    }}))
    raise SystemExit(0)

if args and args[0] == "new-conversation":
    log_path = os.environ.get("MOCK_AGY_ARGS_LOG")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as log_fh:
            log_fh.write(json.dumps(args) + "\\n")
    reject_profile = os.environ.get("MOCK_AGY_REJECT_PROFILE")
    if reject_profile and f"--profile={{reject_profile}}" in args:
        print(json.dumps({{"error": f"Unknown profile: {{reject_profile}}"}}))
        raise SystemExit(1)
    cid = "11111111-2222-3333-4444-555555555555"
    logs_dir = app_brain / cid / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    prompt = args[-1]
    steps = [
        {{"step_index": 0, "type": "USER_INPUT", "status": "DONE", "created_at": "2026-11-23T10:00:00Z", "content": prompt}},
        {{"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": "2026-11-23T10:00:01Z", "content": "Reply from Antigravity App!"}},
    ]
    (logs_dir / "transcript.jsonl").write_text("\\n".join(json.dumps(s) for s in steps) + "\\n", encoding="utf-8")
    print(json.dumps({{"response": {{"newConversation": {{"prompt": prompt, "conversationId": cid}}}}}}))
    raise SystemExit(0)

if args and args[0] == "send-message":
    cid = [a for a in args[1:] if not a.startswith("--")][0]
    msg = args[-1]
    tpath = app_brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
    existing = tpath.read_text(encoding="utf-8").splitlines() if tpath.is_file() else []
    idx = len(existing)
    new_steps = [
        {{"step_index": idx, "type": "USER_INPUT", "status": "DONE", "created_at": "2026-11-23T10:01:00Z", "content": msg}},
        {{"step_index": idx + 1, "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": "2026-11-23T10:01:01Z", "content": f"Followup reply to: {{msg}}"}},
    ]
    with tpath.open("a", encoding="utf-8") as fh:
        for s in new_steps:
            fh.write(json.dumps(s) + "\\n")
    print(json.dumps({{"ok": True}}))
    raise SystemExit(0)
"""


class TestAntigravityAdapter(unittest.TestCase):
    def test_transcript_artifacts_and_agentapi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_brain = root / "app_brain"
            cli_brain = root / "cli_brain"
            sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            sdir = app_brain / sid
            logs = sdir / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            cli_brain.mkdir(parents=True)

            compact = [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "status": "DONE",
                    "created_at": "2026-11-23T09:00:00Z",
                    "content": "<USER_REQUEST>\nDesign the bridge\n</USER_REQUEST>\n<ADDITIONAL_METADATA>meta</ADDITIONAL_METADATA>",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-23T09:00:05Z",
                    "model": "gemini-pro",
                    "content": "Truncated summary...",
                    "truncated_fields": ["content"],
                },
            ]
            full = [
                compact[0],
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-23T09:00:05Z",
                    "model": "gemini-pro",
                    "content": "FULL EXPANDED CONTENT FROM TRANSCRIPT_FULL",
                },
            ]
            (logs / "transcript.jsonl").write_text(
                "\n".join(json.dumps(x) for x in compact) + "\n", encoding="utf-8"
            )
            (logs / "transcript_full.jsonl").write_text(
                "\n".join(json.dumps(x) for x in full) + "\n", encoding="utf-8"
            )
            (sdir / "implementation_plan.md").write_text(
                "# Plan\nLine 2\nLine 3\n", encoding="utf-8"
            )
            (sdir / "scratch").mkdir()
            (sdir / "scratch" / "note.txt").write_text("scratch note\n", encoding="utf-8")

            mock_agentapi = root / "agentapi"
            mock_agentapi.write_text(MOCK_AGENTAPI_SCRIPT, encoding="utf-8")
            mock_agentapi.chmod(mock_agentapi.stat().st_mode | stat.S_IXUSR)

            old_env = os.environ.get("MOCK_AGY_APP_BRAIN")
            os.environ["MOCK_AGY_APP_BRAIN"] = str(app_brain)
            try:
                cfg = BridgeConfig(
                    bridge_home=root / "bridge",
                    db_path=root / "bridge" / "bridge.db",
                    config_file=root / "bridge" / "config.json",
                    codex_home=root / "codex_home",
                    agentapi_bin=str(mock_agentapi),
                    antigravity_brain_dirs={"app": app_brain, "cli": cli_brain},
                )
                adapter = AntigravityAdapter(cfg, BridgeStore(cfg.db_path))

                listed = adapter.list_sessions()
                self.assertTrue(listed["ok"])
                self.assertEqual(listed["sessions"][0]["session_id"], sid)
                self.assertEqual(listed["sessions"][0]["title"], "Design the bridge")

                detail_full = adapter.read_session(sid, mode="full")
                self.assertTrue(detail_full["ok"])
                self.assertEqual(detail_full["cwd"], "/tmp/ws")
                self.assertNotIn("mendelExperimentIds", detail_full["extra"]["metadata"])
                self.assertIn(
                    "FULL EXPANDED CONTENT",
                    detail_full["turns"][0]["assistant_text"],
                )
                self.assertIn("implementation_plan.md", detail_full["artifacts"])
                self.assertIn("scratch/note.txt", detail_full["artifacts"])

                art_list = adapter.read_artifacts(sid)
                self.assertTrue(art_list["ok"])
                art_read = adapter.read_artifacts(sid, "implementation_plan.md", 1, 2)
                self.assertEqual(art_read["content"], "# Plan\nLine 2")

                traversal = adapter.read_artifacts(sid, "../../etc/passwd")
                self.assertFalse(traversal["ok"])

                created = adapter.create_session(
                    prompt="Hello Antigravity",
                    cwd="/tmp/proj",
                    thinking_level="high",
                    permission_level="read_only",
                    profile="reviewer",
                    wait=True,
                    timeout_sec=10,
                )
                self.assertTrue(created.ok)
                self.assertEqual(
                    created.session_id, "11111111-2222-3333-4444-555555555555"
                )
                self.assertEqual(created.reply_text, "Reply from Antigravity App!")
                agy_settings = created.data["applied_settings"]
                self.assertEqual(agy_settings["model"], "pro")
                self.assertEqual(agy_settings["permission_level"], "read_only")
                self.assertEqual(agy_settings["profile"], "reviewer")
                pol = adapter.store.get_session_policy(
                    "antigravity", "11111111-2222-3333-4444-555555555555"
                )
                self.assertIsNotNone(pol)
                self.assertEqual(pol["permission_level"], "read_only")
                self.assertEqual(pol["thinking_level"], "high")

                sent = adapter.send_message(
                    session_id="11111111-2222-3333-4444-555555555555",
                    message="Ping 2",
                    wait=True,
                    timeout_sec=10,
                )
                self.assertTrue(sent.ok)
                self.assertEqual(sent.reply_text, "Followup reply to: Ping 2")

                # Auto-select --profile=bridge-readonly when readonly profile is installed
                ro_profile_file = (
                    root
                    / ".gemini"
                    / "config"
                    / "plugins"
                    / "antigravity-codex-bridge"
                    / "agents"
                    / "bridge-readonly.md"
                )
                ro_profile_file.parent.mkdir(parents=True, exist_ok=True)
                ro_profile_file.write_text("name: bridge-readonly\n", encoding="utf-8")

                args_log = root / "args_log.jsonl"
                os.environ["MOCK_AGY_ARGS_LOG"] = str(args_log)
                try:
                    auto_ro = adapter.create_session(
                        prompt="Inspect safely",
                        cwd="/tmp/proj",
                        thinking_level="low",
                        permission_level="read_only",
                        wait=True,
                        timeout_sec=10,
                    )
                    self.assertTrue(auto_ro.ok)
                    auto_settings = auto_ro.data["applied_settings"]
                    self.assertEqual(auto_settings["profile"], "bridge-readonly")
                    self.assertIn("profile(bridge-readonly)", auto_settings["enforcement"])
                    logged_calls = [
                        json.loads(line)
                        for line in args_log.read_text(encoding="utf-8").splitlines()
                    ]
                    self.assertIn("--profile=bridge-readonly", logged_calls[-1])

                    # Fallback retry without --profile when agentapi rejects bridge-readonly
                    args_log.unlink()
                    os.environ["MOCK_AGY_REJECT_PROFILE"] = "bridge-readonly"
                    fb_ro = adapter.create_session(
                        prompt="Inspect with fallback",
                        cwd="/tmp/proj",
                        thinking_level="low",
                        permission_level="read_only",
                        wait=True,
                        timeout_sec=10,
                    )
                    self.assertTrue(fb_ro.ok)
                    fb_settings = fb_ro.data["applied_settings"]
                    self.assertIsNone(fb_settings["profile"])
                    self.assertIn("profile_fallback", fb_settings)
                    self.assertIn("Unknown profile", fb_settings["profile_fallback"])
                    fb_calls = [
                        json.loads(line)
                        for line in args_log.read_text(encoding="utf-8").splitlines()
                    ]
                    self.assertEqual(len(fb_calls), 2)
                    self.assertIn("--profile=bridge-readonly", fb_calls[0])
                    self.assertFalse(
                        any(a.startswith("--profile=") for a in fb_calls[1])
                    )
                finally:
                    os.environ.pop("MOCK_AGY_ARGS_LOG", None)
                    os.environ.pop("MOCK_AGY_REJECT_PROFILE", None)
            finally:
                if old_env is None:
                    os.environ.pop("MOCK_AGY_APP_BRAIN", None)
                else:
                    os.environ["MOCK_AGY_APP_BRAIN"] = old_env


if __name__ == "__main__":
    unittest.main()
