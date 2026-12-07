"""Unit tests for the pure-stdlib MCP stdio JSON-RPC 2.0 server."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from agent_bridge.config import BridgeConfig
from agent_bridge.mcp_server import MCPServer


class TestMCPServer(unittest.TestCase):
    def test_mcp_stdio_protocol_and_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = BridgeConfig(
                bridge_home=root / "bridge",
                db_path=root / "bridge" / "bridge.db",
                config_file=root / "bridge" / "config.json",
                codex_home=root / "codex",
                client_platform="antigravity",
            )
            server = MCPServer(config=cfg)

            requests = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18"},
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "bridge_link_sessions",
                        "arguments": {
                            "agy_session_id": "agy-100",
                            "codex_session_id": "codex-200",
                            "label": "Smoke",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "bridge_post_message",
                        "arguments": {
                            "recipient_platform": "codex",
                            "recipient_session_id": "codex-200",
                            "content": "Ping from Antigravity",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "bridge_check_inbox",
                        "arguments": {
                            "recipient_platform": "codex",
                            "session_id": "codex-200",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "nonexistent_tool", "arguments": {}},
                },
            ]
            stdin_bytes = (
                "\n".join(json.dumps(r) for r in requests) + "\n{bad json\n"
            ).encode("utf-8")
            in_stream = io.BytesIO(stdin_bytes)
            out_stream = io.BytesIO()

            exit_code = server.serve_streams(in_stream, out_stream)
            self.assertEqual(exit_code, 0)

            lines = [
                json.loads(line)
                for line in out_stream.getvalue().decode("utf-8").splitlines()
                if line.strip()
            ]
            # 7 id'd requests + 1 parse error (notification emits nothing)
            self.assertEqual(len(lines), 8)

            self.assertEqual(lines[0]["result"]["protocolVersion"], "2025-06-18")
            tools = lines[2]["result"]["tools"]
            self.assertEqual(len(tools), 11)
            tool_map = {t["name"]: t for t in tools}
            self.assertIn("bridge_read_artifacts", tool_map)
            self.assertIn("bridge_create_session", tool_map)
            self.assertEqual(
                tool_map["bridge_create_session"]["inputSchema"]["properties"]["service_tier"]["enum"],
                ["default", "fast", "priority", "flex"],
            )
            self.assertEqual(
                tool_map["bridge_send_message"]["inputSchema"]["properties"]["service_tier"]["enum"],
                ["default", "fast", "priority", "flex"],
            )
            self.assertTrue(tool_map["bridge_health"]["annotations"]["readOnlyHint"])
            self.assertTrue(tool_map["bridge_list_sessions"]["annotations"]["readOnlyHint"])
            self.assertFalse(tool_map["bridge_create_session"]["annotations"]["readOnlyHint"])

            inbox_payload = json.loads(lines[5]["result"]["content"][0]["text"])
            self.assertEqual(inbox_payload["count"], 1)
            self.assertEqual(
                inbox_payload["messages"][0]["content"], "Ping from Antigravity"
            )

            self.assertTrue(lines[6]["result"]["isError"])
            self.assertEqual(lines[7]["error"]["code"], -32700)


if __name__ == "__main__":
    unittest.main()
