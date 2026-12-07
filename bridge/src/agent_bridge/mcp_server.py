"""Pure-stdlib Model Context Protocol (MCP) stdio JSON-RPC 2.0 server."""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, BinaryIO, Dict, Optional

from agent_bridge import __version__
from agent_bridge.config import BridgeConfig
from agent_bridge.tools import BridgeService

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)


class MCPServer:
    """Line-delimited JSON-RPC 2.0 MCP server over stdio."""

    def __init__(
        self,
        service: Optional[BridgeService] = None,
        config: Optional[BridgeConfig] = None,
    ) -> None:
        self.service = service or BridgeService(config=config)

    def handle_message(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        # Notifications have no id or None id (except ping/etc. which always carry id)
        if not isinstance(method, str):
            if req_id is not None:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32600, "message": "Invalid Request"},
                }
            return None

        if method == "notifications/initialized" or method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                client_proto = str(params.get("protocolVersion") or "")
                chosen_proto = (
                    client_proto
                    if client_proto in SUPPORTED_PROTOCOL_VERSIONS
                    else "2024-11-05"
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": chosen_proto,
                        "capabilities": {
                            "tools": {"listChanged": False},
                        },
                        "serverInfo": {
                            "name": "antigravity-codex-bridge",
                            "version": __version__,
                        },
                    },
                }

            if method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            if method == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": self.service.tool_definitions()},
                }

            if method == "resources/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}

            if method == "prompts/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}

            if method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments") or {}
                if not isinstance(tool_args, dict):
                    raise ValueError("Tool arguments must be a JSON object.")
                try:
                    payload = self.service.call_tool(tool_name, tool_args)
                    is_err = not bool(payload.get("ok", True))
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        payload, ensure_ascii=False, indent=2
                                    ),
                                }
                            ],
                            "isError": is_err,
                        },
                    }
                except Exception as exc:
                    err_payload = {
                        "ok": False,
                        "tool": tool_name,
                        "error": str(exc),
                    }
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        err_payload, ensure_ascii=False, indent=2
                                    ),
                                }
                            ],
                            "isError": True,
                        },
                    }

            if req_id is None:
                return None

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:
            print(
                f"[agent-bridge] MCP handler error on {method}: {exc}\n{traceback.format_exc()}",
                file=sys.stderr,
            )
            if req_id is None:
                return None
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": str(exc)},
            }

    def serve_streams(self, stdin: BinaryIO, stdout: BinaryIO) -> int:
        try:
            while True:
                raw_line = stdin.readline()
                if not raw_line:
                    break
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError as exc:
                    err_resp = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                    stdout.write((json.dumps(err_resp) + "\n").encode("utf-8"))
                    stdout.flush()
                    continue

                if not isinstance(msg, dict):
                    continue

                resp = self.handle_message(msg)
                if resp is not None:
                    out_bytes = (
                        json.dumps(resp, ensure_ascii=False) + "\n"
                    ).encode("utf-8")
                    stdout.write(out_bytes)
                    stdout.flush()
            return 0
        finally:
            self.service.close()


def serve_stdio(config: Optional[BridgeConfig] = None) -> int:
    server = MCPServer(config=config)
    return server.serve_streams(sys.stdin.buffer, sys.stdout.buffer)
