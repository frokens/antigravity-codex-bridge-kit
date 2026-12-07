"""CLI entrypoint for antigravity-codex-bridge."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from agent_bridge import __version__
from agent_bridge.config import discover_config
from agent_bridge.hooks import run_hook
from agent_bridge.installer import install_bridge, run_doctor, uninstall_bridge
from agent_bridge.mcp_server import serve_stdio
from agent_bridge.tools import BridgeService


def _print_json(data: object) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="antigravity-codex-bridge",
        description="Zero-dependency portable MCP bridge between Google Antigravity and OpenAI Codex.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )

    sub = parser.add_subparsers(dest="command")

    sub.add_parser("serve", help="Run the MCP stdio server.")

    p_install = sub.add_parser(
        "install",
        help="Install MCP config and Skills into Antigravity and Codex on this machine.",
    )
    p_install.add_argument(
        "--with-hooks",
        action="store_true",
        help="Also install optional PreInvocation / UserPromptSubmit unread-inbox hooks.",
    )
    p_install.add_argument(
        "--antigravity-only",
        action="store_true",
        help="Install only the Antigravity plugin and skill.",
    )
    p_install.add_argument(
        "--codex-only",
        action="store_true",
        help="Install only the Codex MCP registration and skill.",
    )
    p_install.add_argument(
        "--dry-run",
        action="store_true",
        help="Show planned installation changes without writing files.",
    )
    p_install.add_argument("--json", action="store_true", help="Output JSON.")

    p_uninstall = sub.add_parser(
        "uninstall",
        help="Remove MCP config, hooks, and Skills installed by the bridge.",
    )
    p_uninstall.add_argument(
        "--purge",
        action="store_true",
        help="Also delete ~/.agent-bridge/bridge.db and local bridge state.",
    )
    p_uninstall.add_argument("--dry-run", action="store_true")
    p_uninstall.add_argument("--json", action="store_true")

    p_doctor = sub.add_parser(
        "doctor",
        help="Diagnose binaries, databases, MCP registrations, and live connectivity.",
    )
    p_doctor.add_argument("--json", action="store_true")

    p_hook = sub.add_parser("hook", help="Internal lifecycle hook entrypoint.")
    p_hook.add_argument(
        "platform", choices=["antigravity", "codex"]
    )

    p_call = sub.add_parser(
        "call",
        help="Invoke a bridge MCP tool directly from the terminal for testing/automation.",
    )
    p_call.add_argument("tool_name", help="Tool name (e.g. bridge_list_sessions)")
    p_call.add_argument(
        "args_json",
        nargs="?",
        default="{}",
        help="JSON object of tool arguments (default: '{}')",
    )

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    if args.command == "serve":
        return serve_stdio()

    if args.command == "hook":
        return run_hook(args.platform)

    if args.command == "install":
        res = install_bridge(
            with_hooks=args.with_hooks,
            antigravity_only=args.antigravity_only,
            codex_only=args.codex_only,
            dry_run=args.dry_run,
        )
        if args.json:
            _print_json(res)
        else:
            print("=== antigravity-codex-bridge install ===")
            print(f"Python: {res['python']}")
            print(f"Source: {res['src_dir']}")
            if res.get("antigravity"):
                agy = res["antigravity"]
                print(f"[Antigravity] plugin -> {agy.get('plugin_dir')} (hooks={agy.get('hooks_enabled')})")
            if res.get("codex"):
                cdx = res["codex"]
                print(
                    f"[Codex] method={cdx.get('mcp_install_method')} config={cdx.get('config_toml')} skills={cdx.get('skill_paths')}"
                )
            for note in res.get("notes", []):
                print(f"Note: {note}")
            if not args.dry_run:
                print("\n--- Doctor Check ---")
                _print_json(run_doctor())
        return 0

    if args.command == "uninstall":
        res = uninstall_bridge(purge=args.purge, dry_run=args.dry_run)
        if args.json:
            _print_json(res)
        else:
            print("Removed:")
            for item in res.get("removed", []):
                print(f"  - {item}")
            if not res.get("removed"):
                print("  (nothing to remove)")
        return 0

    if args.command == "doctor":
        res = run_doctor()
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.command == "call":
        try:
            parsed_args = json.loads(args.args_json)
            if not isinstance(parsed_args, dict):
                raise ValueError("args_json must decode to a JSON object")
        except Exception as exc:
            _print_json({"ok": False, "error": f"Invalid JSON arguments: {exc}"})
            return 2

        cfg = discover_config()
        service = BridgeService(config=cfg)
        try:
            res = service.call_tool(args.tool_name, parsed_args)
            _print_json(res)
            return 0 if res.get("ok", True) else 1
        except Exception as exc:
            _print_json({"ok": False, "tool": args.tool_name, "error": str(exc)})
            return 1
        finally:
            service.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
