"""Unit tests for installer idempotency, TOML updates, and uninstaller."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent_bridge.config import BridgeConfig
from agent_bridge.installer import (
    PLUGIN_NAME,
    install_bridge,
    run_doctor,
    uninstall_bridge,
    upsert_codex_toml_mcp,
)


class TestInstaller(unittest.TestCase):
    def test_toml_upsert_is_idempotent(self) -> None:
        original = 'model = "gpt-5-codex"\n\n[mcp_servers.other]\ncommand = "foo"\n'
        once = upsert_codex_toml_mcp(original, "/usr/bin/python3", "/repo/src")
        twice = upsert_codex_toml_mcp(once, "/usr/bin/python3", "/repo/src")
        self.assertEqual(once, twice)
        self.assertIn("[mcp_servers.other]", twice)
        self.assertIn("[mcp_servers.agent_bridge]", twice)

    def test_install_doctor_and_uninstall_in_temp_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            codex_home = home / ".codex"
            codex_home.mkdir()
            (codex_home / "config.toml").write_text(
                'model = "gpt-5-codex"\n', encoding="utf-8"
            )
            (codex_home / "hooks.json").write_text(
                json.dumps(
                    {
                        "UserPromptSubmit": [
                            {"hooks": [{"type": "command", "command": "echo existing"}]}
                        ]
                    }
                ),
                encoding="utf-8",
            )

            cfg = BridgeConfig(
                bridge_home=home / ".agent-bridge",
                db_path=home / ".agent-bridge" / "bridge.db",
                config_file=home / ".agent-bridge" / "config.json",
                codex_home=codex_home,
                codex_bin=None,
            )

            res1 = install_bridge(home=home, config=cfg, with_hooks=True)
            self.assertTrue(res1["ok"])
            res2 = install_bridge(home=home, config=cfg, with_hooks=True)
            self.assertTrue(res2["ok"])

            plugin_dir = home / ".gemini" / "config" / "plugins" / PLUGIN_NAME
            self.assertTrue((plugin_dir / "plugin.json").is_file())
            self.assertTrue((plugin_dir / "mcp_config.json").is_file())
            self.assertTrue((plugin_dir / "skills" / "codex-bridge" / "SKILL.md").is_file())
            self.assertTrue((plugin_dir / "agents" / "bridge-readonly.md").is_file())
            self.assertTrue((plugin_dir / "hooks.json").is_file())

            self.assertTrue(
                (codex_home / "skills" / "antigravity-bridge" / "SKILL.md").is_file()
            )
            agy_hooks_raw = (plugin_dir / "hooks.json").read_text(encoding="utf-8")
            agy_hooks = json.loads(agy_hooks_raw)
            self.assertIn("PreInvocation", agy_hooks["agent-bridge-inbox"])
            self.assertNotIn("agent-bridge-policy", agy_hooks)
            self.assertNotIn("PreToolUse", agy_hooks_raw)

            hooks_data = json.loads((codex_home / "hooks.json").read_text(encoding="utf-8"))
            self.assertNotIn("UserPromptSubmit", hooks_data)
            self.assertIn("hooks", hooks_data)
            self.assertEqual(len(hooks_data["hooks"]["UserPromptSubmit"]), 2)

            doc = run_doctor(home=home, config=cfg)
            self.assertTrue(doc["install_status"]["antigravity"]["mcp_config"])
            self.assertTrue(doc["install_status"]["antigravity"]["readonly_profile"])
            self.assertTrue(doc["install_status"]["codex"]["mcp_registered"])

            unres = uninstall_bridge(home=home, config=cfg, purge=True)
            self.assertTrue(unres["ok"])
            self.assertFalse(plugin_dir.exists())
            self.assertFalse(
                (codex_home / "skills" / "antigravity-bridge").exists()
            )
            hooks_after = json.loads((codex_home / "hooks.json").read_text(encoding="utf-8"))
            self.assertEqual(len(hooks_after["hooks"]["UserPromptSubmit"]), 1)
            self.assertNotIn(
                "[mcp_servers.agent_bridge]",
                (codex_home / "config.toml").read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
