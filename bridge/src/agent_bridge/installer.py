"""Portable installer, uninstaller, and doctor diagnostics for Antigravity & Codex."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from agent_bridge.config import BridgeConfig, discover_config
from agent_bridge.tools import BridgeService

PLUGIN_NAME = "antigravity-codex-bridge"
MCP_SERVER_KEY_AGY = "agent-bridge"
MCP_SERVER_KEY_CODEX = "agent_bridge"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _src_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _backup_file(path: Path, dry_run: bool = False) -> Optional[Path]:
    if not path.is_file():
        return None
    backup = path.with_name(f"{path.name}.bak-agent-bridge-{_timestamp()}")
    if not dry_run:
        shutil.copy2(str(path), str(backup))
    return backup


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _strip_toml_table(text: str, section_prefix: str) -> str:
    """Remove a TOML table and its direct dotted sub-tables cleanly."""
    lines = text.splitlines(keepends=True)
    out: List[str] = []
    skipping = False
    header_re = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")

    for line in lines:
        m = header_re.match(line)
        if m:
            sec_name = m.group(1).strip().strip('"').strip("'")
            if sec_name == section_prefix or sec_name.startswith(f"{section_prefix}."):
                skipping = True
                continue
            skipping = False
        if not skipping:
            out.append(line)

    cleaned = "".join(out).rstrip()
    return (cleaned + "\n") if cleaned else ""


def upsert_codex_toml_mcp(
    toml_text: str,
    python_exe: str,
    src_dir: str,
    server_key: str = MCP_SERVER_KEY_CODEX,
) -> str:
    """Idempotently replace or append `[mcp_servers.agent_bridge]` in Codex config.toml."""
    base = _strip_toml_table(toml_text, f"mcp_servers.{server_key}")
    block = (
        f"\n[mcp_servers.{server_key}]\n"
        f"command = {_toml_quote(python_exe)}\n"
        f'args = ["-m", "agent_bridge", "serve"]\n'
        f"\n[mcp_servers.{server_key}.env]\n"
        f"PYTHONPATH = {_toml_quote(src_dir)}\n"
        f'BRIDGE_CLIENT_PLATFORM = "codex"\n'
    )
    if not base:
        return block.lstrip("\n")
    return base + block


def remove_codex_toml_mcp(
    toml_text: str, server_key: str = MCP_SERVER_KEY_CODEX
) -> str:
    return _strip_toml_table(toml_text, f"mcp_servers.{server_key}")


def _merge_codex_hooks(
    hooks_path: Path,
    hook_command: str,
    dry_run: bool = False,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    if hooks_path.is_file():
        try:
            loaded = json.loads(hooks_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception as exc:
            return {"ok": False, "error": f"Existing {hooks_path} is invalid JSON: {exc}"}

    _backup_file(hooks_path, dry_run=dry_run)

    # Clean up legacy root-level UserPromptSubmit if present from older installs
    legacy_root = data.pop("UserPromptSubmit", None)
    hooks_root = data.get("hooks")
    if not isinstance(hooks_root, dict):
        hooks_root = {}

    entries = hooks_root.get("UserPromptSubmit")
    if not isinstance(entries, list):
        entries = list(legacy_root) if isinstance(legacy_root, list) else []

    # Remove any previous agent_bridge entry cleanly
    filtered: List[Any] = []
    for group in entries:
        if not isinstance(group, dict):
            filtered.append(group)
            continue
        hooks_list = group.get("hooks")
        if isinstance(hooks_list, list) and any(
            isinstance(h, dict) and "agent_bridge hook codex" in str(h.get("command") or "")
            for h in hooks_list
        ):
            continue
        filtered.append(group)

    filtered.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": hook_command,
                    "timeout": 5,
                }
            ]
        }
    )
    hooks_root["UserPromptSubmit"] = filtered
    if "description" not in data:
        data["description"] = "Codex lifecycle hooks (managed with antigravity-codex-bridge)"
    data["hooks"] = hooks_root

    if not dry_run:
        hooks_path.parent.mkdir(parents=True, exist_ok=True)
        hooks_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return {"ok": True, "path": str(hooks_path)}


def _remove_codex_hooks(hooks_path: Path, dry_run: bool = False) -> bool:
    if not hooks_path.is_file():
        return False
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False

    changed = False
    for container in (data, data.get("hooks")):
        if not isinstance(container, dict) or not isinstance(
            container.get("UserPromptSubmit"), list
        ):
            continue
        orig_len = len(container["UserPromptSubmit"])
        new_entries = []
        for group in container["UserPromptSubmit"]:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                if any(
                    isinstance(h, dict)
                    and "agent_bridge hook codex" in str(h.get("command") or "")
                    for h in group["hooks"]
                ):
                    continue
            new_entries.append(group)
        if len(new_entries) != orig_len:
            changed = True
            if new_entries:
                container["UserPromptSubmit"] = new_entries
            else:
                container.pop("UserPromptSubmit", None)

    if not changed:
        return False

    if not dry_run:
        _backup_file(hooks_path, dry_run=False)
        hooks_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return True


def install_bridge(
    home: Optional[Path] = None,
    config: Optional[BridgeConfig] = None,
    python_exe: Optional[str] = None,
    src_dir: Optional[Path] = None,
    skills_root: Optional[Path] = None,
    agents_root: Optional[Path] = None,
    with_hooks: bool = False,
    antigravity_only: bool = False,
    codex_only: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    eff_home = (home or Path.home()).expanduser().resolve()
    cfg = config or discover_config(home=eff_home)
    py_path = python_exe or os.path.abspath(sys.executable)
    resolved_src = str((src_dir or _src_dir()).resolve())
    resolved_skills = (skills_root or (_repo_root() / "skills")).resolve()
    resolved_agents = (agents_root or (_repo_root() / "agents")).resolve()

    report: Dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "python": py_path,
        "src_dir": resolved_src,
        "with_hooks": with_hooks,
        "antigravity": {},
        "codex": {},
        "notes": [],
    }

    # 1. Antigravity Plugin Installation
    if not codex_only:
        plugin_dir = eff_home / ".gemini" / "config" / "plugins" / PLUGIN_NAME
        plugin_json = {
            "name": PLUGIN_NAME,
            "displayName": "Antigravity <-> Codex Bridge",
            "version": "0.1.0",
            "description": "Bidirectional MCP bridge and skills connecting Google Antigravity and OpenAI Codex (Desktop App & CLI).",
        }
        mcp_cfg = {
            "mcpServers": {
                MCP_SERVER_KEY_AGY: {
                    "command": py_path,
                    "args": ["-m", "agent_bridge", "serve"],
                    "env": {
                        "PYTHONPATH": resolved_src,
                        "BRIDGE_CLIENT_PLATFORM": "antigravity",
                    },
                }
            }
        }
        agy_skill_src = resolved_skills / "codex-bridge" / "SKILL.md"
        agy_skill_dst = plugin_dir / "skills" / "codex-bridge" / "SKILL.md"
        agy_agent_src = resolved_agents / "bridge-readonly.md"
        agy_agent_dst = plugin_dir / "agents" / "bridge-readonly.md"
        hooks_dst = plugin_dir / "hooks.json"

        if not dry_run:
            plugin_dir.mkdir(parents=True, exist_ok=True)
            (plugin_dir / "plugin.json").write_text(
                json.dumps(plugin_json, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            (plugin_dir / "mcp_config.json").write_text(
                json.dumps(mcp_cfg, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            agy_skill_dst.parent.mkdir(parents=True, exist_ok=True)
            if agy_skill_src.is_file():
                shutil.copy2(str(agy_skill_src), str(agy_skill_dst))
            if agy_agent_src.is_file():
                agy_agent_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(agy_agent_src), str(agy_agent_dst))

            if with_hooks:
                inbox_cmd = (
                    f"PYTHONPATH={shlex.quote(resolved_src)} "
                    f"{shlex.quote(py_path)} -m agent_bridge hook antigravity"
                )
                hooks_payload = {
                    "agent-bridge-inbox": {
                        "PreInvocation": [
                            {
                                "type": "command",
                                "command": inbox_cmd,
                                "timeout": 5,
                            }
                        ]
                    }
                }
                hooks_dst.write_text(
                    json.dumps(hooks_payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            elif hooks_dst.is_file():
                hooks_dst.unlink()

        report["antigravity"] = {
            "ok": True,
            "plugin_dir": str(plugin_dir),
            "mcp_config": str(plugin_dir / "mcp_config.json"),
            "skill_path": str(agy_skill_dst),
            "readonly_profile": str(agy_agent_dst),
            "hooks_enabled": with_hooks,
        }

    # 2. Codex MCP + Skill Installation
    if not antigravity_only:
        codex_home = cfg.codex_home
        codex_toml = codex_home / "config.toml"
        backup_path = _backup_file(codex_toml, dry_run=dry_run)

        mcp_method = "toml"
        if cfg.codex_bin and not dry_run:
            try:
                subprocess.run(
                    [cfg.codex_bin, "mcp", "remove", MCP_SERVER_KEY_CODEX],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                add_proc = subprocess.run(
                    [
                        cfg.codex_bin,
                        "mcp",
                        "add",
                        MCP_SERVER_KEY_CODEX,
                        "--env",
                        f"PYTHONPATH={resolved_src}",
                        "--env",
                        "BRIDGE_CLIENT_PLATFORM=codex",
                        "--",
                        py_path,
                        "-m",
                        "agent_bridge",
                        "serve",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if add_proc.returncode == 0:
                    mcp_method = "codex-cli"
                else:
                    report["notes"].append(
                        f"codex mcp add fell back to config.toml writer: {(add_proc.stderr or add_proc.stdout).strip()}"
                    )
            except Exception as exc:
                report["notes"].append(
                    f"codex mcp add exception ({exc}); fell back to config.toml writer."
                )

        if mcp_method != "codex-cli" and not dry_run:
            codex_home.mkdir(parents=True, exist_ok=True)
            existing_toml = (
                codex_toml.read_text(encoding="utf-8") if codex_toml.is_file() else ""
            )
            updated_toml = upsert_codex_toml_mcp(
                existing_toml, python_exe=py_path, src_dir=resolved_src
            )
            codex_toml.write_text(updated_toml, encoding="utf-8")

        codex_skill_src = resolved_skills / "antigravity-bridge" / "SKILL.md"
        codex_skill_dst = codex_home / "skills" / "antigravity-bridge" / "SKILL.md"
        installed_skill_paths = [str(codex_skill_dst)]
        if not dry_run and codex_skill_src.is_file():
            codex_skill_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(codex_skill_src), str(codex_skill_dst))

            agents_dir = eff_home / ".agents"
            if agents_dir.is_dir():
                agents_skill_dst = (
                    agents_dir / "skills" / "antigravity-bridge" / "SKILL.md"
                )
                agents_skill_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(codex_skill_src), str(agents_skill_dst))
                installed_skill_paths.append(str(agents_skill_dst))

        codex_hooks_res: Dict[str, Any] = {"enabled": False}
        codex_hooks_path = codex_home / "hooks.json"
        if with_hooks:
            hook_cmd = (
                f"PYTHONPATH={shlex.quote(resolved_src)} "
                f"{shlex.quote(py_path)} -m agent_bridge hook codex"
            )
            codex_hooks_res = _merge_codex_hooks(
                codex_hooks_path, hook_cmd, dry_run=dry_run
            )
        elif not dry_run and codex_hooks_path.is_file():
            _remove_codex_hooks(codex_hooks_path, dry_run=False)

        report["codex"] = {
            "ok": True,
            "codex_home": str(codex_home),
            "config_toml": str(codex_toml),
            "config_backup": str(backup_path) if backup_path else None,
            "mcp_install_method": mcp_method,
            "skill_paths": installed_skill_paths,
            "hooks": codex_hooks_res,
        }

    report["notes"].append(
        "Restart or reload MCP servers in Antigravity and Codex Desktop App if already running so the new MCP tools and skills take effect."
    )
    return report


def uninstall_bridge(
    home: Optional[Path] = None,
    config: Optional[BridgeConfig] = None,
    purge: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    eff_home = (home or Path.home()).expanduser().resolve()
    cfg = config or discover_config(home=eff_home)
    removed: List[str] = []

    plugin_dir = eff_home / ".gemini" / "config" / "plugins" / PLUGIN_NAME
    if plugin_dir.exists():
        if not dry_run:
            shutil.rmtree(str(plugin_dir))
        removed.append(str(plugin_dir))

    # Remove Codex MCP server
    codex_toml = cfg.codex_home / "config.toml"
    cli_removed = False
    if cfg.codex_bin and not dry_run:
        try:
            proc = subprocess.run(
                [cfg.codex_bin, "mcp", "remove", MCP_SERVER_KEY_CODEX],
                capture_output=True,
                text=True,
                timeout=10,
            )
            cli_removed = proc.returncode == 0
        except Exception:
            cli_removed = False

    if not cli_removed and codex_toml.is_file():
        existing = codex_toml.read_text(encoding="utf-8")
        cleaned = remove_codex_toml_mcp(existing)
        if cleaned != existing:
            if not dry_run:
                _backup_file(codex_toml, dry_run=False)
                codex_toml.write_text(cleaned, encoding="utf-8")
            removed.append(f"{codex_toml}#[mcp_servers.{MCP_SERVER_KEY_CODEX}]")
    elif cli_removed:
        removed.append(f"codex mcp remove {MCP_SERVER_KEY_CODEX}")

    for skill_dir in (
        cfg.codex_home / "skills" / "antigravity-bridge",
        eff_home / ".agents" / "skills" / "antigravity-bridge",
    ):
        if skill_dir.exists():
            if not dry_run:
                shutil.rmtree(str(skill_dir))
            removed.append(str(skill_dir))

    if _remove_codex_hooks(cfg.codex_home / "hooks.json", dry_run=dry_run):
        removed.append(f"{cfg.codex_home / 'hooks.json'}#UserPromptSubmit")

    if purge and cfg.bridge_home.exists():
        if not dry_run:
            shutil.rmtree(str(cfg.bridge_home))
        removed.append(str(cfg.bridge_home))

    return {"ok": True, "dry_run": dry_run, "purge": purge, "removed": removed}


def run_doctor(
    home: Optional[Path] = None, config: Optional[BridgeConfig] = None
) -> Dict[str, Any]:
    eff_home = (home or Path.home()).expanduser().resolve()
    cfg = config or discover_config(home=eff_home)
    service = BridgeService(config=cfg)
    try:
        health = service.call_tool("bridge_health", {})
    finally:
        service.close()

    plugin_dir = eff_home / ".gemini" / "config" / "plugins" / PLUGIN_NAME
    agy_installed = {
        "plugin_dir": str(plugin_dir),
        "plugin_json": (plugin_dir / "plugin.json").is_file(),
        "mcp_config": (plugin_dir / "mcp_config.json").is_file(),
        "skill": (plugin_dir / "skills" / "codex-bridge" / "SKILL.md").is_file(),
        "readonly_profile": (plugin_dir / "agents" / "bridge-readonly.md").is_file(),
        "hooks_json": (plugin_dir / "hooks.json").is_file(),
    }

    codex_toml = cfg.codex_home / "config.toml"
    toml_has_bridge = False
    if codex_toml.is_file():
        try:
            txt = codex_toml.read_text(encoding="utf-8")
            toml_has_bridge = f"mcp_servers.{MCP_SERVER_KEY_CODEX}" in txt
        except OSError:
            pass

    codex_installed = {
        "config_toml": str(codex_toml),
        "mcp_registered": toml_has_bridge,
        "skill": (cfg.codex_home / "skills" / "antigravity-bridge" / "SKILL.md").is_file(),
        "hooks_json": (cfg.codex_home / "hooks.json").is_file(),
    }

    return {
        "ok": bool(health.get("ok")),
        "health": health,
        "install_status": {
            "antigravity": agy_installed,
            "codex": codex_installed,
        },
    }
