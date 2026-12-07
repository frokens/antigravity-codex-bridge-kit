#!/usr/bin/env python3
"""Unified installer for antigravity-codex-bridge (MCP + Sidecar + Skills) and SOP skills."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _exists_or_symlink(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _remove_entry(path: Path, dry_run: bool) -> None:
    if dry_run or not _exists_or_symlink(path):
        return
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(str(path))


def _backup_entry(src: Path, dst: Path, dry_run: bool) -> Dict[str, str]:
    kind = "symlink" if src.is_symlink() else ("dir" if src.is_dir() else "file")
    if not dry_run:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if _exists_or_symlink(dst):
            _remove_entry(dst, dry_run=False)
        if src.is_symlink():
            target = os.readlink(str(src))
            os.symlink(target, str(dst))
        elif src.is_dir():
            shutil.copytree(str(src), str(dst), symlinks=True)
        else:
            shutil.copy2(str(src), str(dst))
    return {"src": str(src), "backup": str(dst), "kind": kind}


def _copy_tree(src: Path, dst: Path, dry_run: bool) -> None:
    if dry_run:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".DS_Store")
    shutil.copytree(str(src), str(dst), symlinks=True, ignore=ignore)


def _check_usr_bin_python3() -> bool:
    py = Path("/usr/bin/python3")
    if not py.is_file():
        return False
    try:
        proc = subprocess.run(
            [str(py), "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _patch_bridge_agentapi(bin_path: Path, python_exe: str, dry_run: bool) -> bool:
    content = bin_path.read_text(encoding="utf-8")
    target_line = 'exec /usr/bin/python3 -m agent_bridge.antigravity_sidecar "$@"'
    replacement = f'exec {shlex.quote(python_exe)} -m agent_bridge.antigravity_sidecar "$@"'
    if target_line not in content:
        lines = content.splitlines()
        new_lines: List[str] = []
        replaced = False
        for line in lines:
            if line.startswith("exec ") and "agent_bridge.antigravity_sidecar" in line:
                new_lines.append(replacement)
                replaced = True
            else:
                new_lines.append(line)
        if not replaced:
            return False
        updated = "\n".join(new_lines) + "\n"
    else:
        updated = content.replace(target_line, replacement, 1)

    if not dry_run:
        bin_path.write_text(updated, encoding="utf-8")
        os.chmod(str(bin_path), 0o755)
    return True


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _discover_bridge_paths(bundle_root: Path, eff_home: Path) -> Tuple[Path, Path]:
    src_path = str((bundle_root / "bridge" / "src").resolve())
    sys.path.insert(0, src_path)
    try:
        from agent_bridge.config import discover_config  # type: ignore

        cfg = discover_config(home=eff_home)
        return cfg.bridge_home, cfg.codex_home
    finally:
        if src_path in sys.path:
            sys.path.remove(src_path)


def _write_json(path: Path, payload: Dict[str, Any], dry_run: bool) -> None:
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _verify_manifest_tree(
    manifest_files: Dict[str, Dict[str, Any]],
    prefix: str,
    target_root: Path,
    skip_rel_paths: Optional[set] = None,
) -> List[str]:
    errors: List[str] = []
    skipped = skip_rel_paths or set()
    for rel_key, meta in manifest_files.items():
        if not rel_key.startswith(prefix):
            continue
        sub_rel = rel_key[len(prefix) :]
        if sub_rel in skipped:
            continue
        dst_file = target_root / sub_rel
        if not dst_file.is_file():
            errors.append(f"Missing installed file: {dst_file}")
            continue
        actual = _sha256_file(dst_file)
        if actual != meta["sha256"]:
            errors.append(f"SHA256 mismatch for {dst_file}: expected {meta['sha256']}, got {actual}")
    return errors


def main(argv: Optional[List[str]] = None) -> int:
    bundle_root = Path(__file__).resolve().parent
    manifest_path = bundle_root / "MANIFEST.json"
    if not manifest_path.is_file():
        print(f"Error: MANIFEST.json not found at {manifest_path}", file=sys.stderr)
        return 1
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sop_skills: List[str] = list(manifest["sop_skills"])
    manifest_files: Dict[str, Dict[str, Any]] = dict(manifest["files"])

    parser = argparse.ArgumentParser(
        prog="install-all.sh",
        description="Install and sync antigravity-codex-bridge (MCP + Sidecar + Skills) and 14 SOP skills.",
    )
    parser.add_argument(
        "--bridge-dir",
        default="~/Tools/antigravity-codex-bridge",
        help="Target directory for bridge runtime (default: ~/Tools/antigravity-codex-bridge).",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Backup directory (default: ~/.agent-bridge/backups/sync-<UTC-timestamp>).",
    )
    parser.add_argument(
        "--bridge-only",
        action="store_true",
        help="Install only antigravity-codex-bridge (MCP + Sidecar + Bridge Skills), skip the 14 SOP skills.",
    )
    parser.add_argument(
        "--with-hooks",
        action="store_true",
        help="Enable optional PreInvocation / UserPromptSubmit unread-inbox hooks.",
    )
    parser.add_argument(
        "--antigravity-only",
        action="store_true",
        help="Only install/update the Antigravity side.",
    )
    parser.add_argument(
        "--codex-only",
        action="store_true",
        help="Only install/update the Codex side.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview backups, replacements, and file writes without modifying anything.",
    )
    parser.add_argument(
        "--skip-doctor",
        action="store_true",
        help="Skip running 'agent_bridge doctor' after installation.",
    )
    args = parser.parse_args(argv)

    if args.antigravity_only and args.codex_only:
        print("Error: --antigravity-only and --codex-only cannot be used together.", file=sys.stderr)
        return 2

    eff_home = Path.home().expanduser().resolve()
    bridge_home, codex_home = _discover_bridge_paths(bundle_root, eff_home)
    bridge_dir = Path(os.path.expanduser(args.bridge_dir)).resolve()

    if _is_within(bundle_root, bridge_dir):
        print(
            f"Error: Repository directory ({bundle_root}) is inside target --bridge-dir ({bridge_dir}). "
            "Clone the repository to a separate folder before running.",
            file=sys.stderr,
        )
        return 2

    if args.backup_dir:
        backup_dir = Path(os.path.expanduser(args.backup_dir)).resolve()
    else:
        backup_dir = (bridge_home / "backups" / f"sync-{_utc_stamp()}").resolve()

    python_exe = os.path.abspath(sys.executable)
    dry_run = bool(args.dry_run)
    include_sop = not bool(args.bridge_only)

    report: Dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "bridge_only": bool(args.bridge_only),
        "python": python_exe,
        "home": str(eff_home),
        "bridge_dir": str(bridge_dir),
        "bridge_home": str(bridge_home),
        "codex_home": str(codex_home),
        "backup_dir": str(backup_dir),
        "backups": [],
        "duplicates_removed": [],
        "notes": [],
        "steps": {},
    }

    # Step 1: Install/Replace bridge runtime at <bridge_dir>
    usr_py_ok = _check_usr_bin_python3()
    patched_agentapi = False
    bridge_src_dir = bundle_root / "bridge"
    if _exists_or_symlink(bridge_dir):
        report["backups"].append(
            _backup_entry(bridge_dir, backup_dir / "bridge-prev", dry_run=dry_run)
        )
        _remove_entry(bridge_dir, dry_run=dry_run)
    _copy_tree(bridge_src_dir, bridge_dir, dry_run=dry_run)

    if not dry_run:
        for rel_exec in ("install.sh", "uninstall.sh", "bin/bridge-agentapi"):
            p = bridge_dir / rel_exec
            if p.is_file():
                os.chmod(str(p), 0o755)
        if not usr_py_ok:
            patched_agentapi = _patch_bridge_agentapi(
                bridge_dir / "bin" / "bridge-agentapi", python_exe, dry_run=False
            )
    elif not usr_py_ok:
        patched_agentapi = True

    report["steps"]["bridge_runtime"] = {
        "target": str(bridge_dir),
        "usr_bin_python3_ok": usr_py_ok,
        "bridge_agentapi_python_patched": patched_agentapi,
    }
    if not usr_py_ok:
        report["notes"].append(
            f"/usr/bin/python3 is unavailable or < 3.9; bridge-agentapi {'would be' if dry_run else 'was'} configured to use {python_exe}."
        )

    # Pre-clean Antigravity bridge plugin & loose duplicates + Codex bridge skill before running installer
    agy_plugins_dir = eff_home / ".gemini" / "config" / "plugins"
    agy_bridge_plugin = agy_plugins_dir / "antigravity-codex-bridge"

    if not args.codex_only:
        if _exists_or_symlink(agy_bridge_plugin):
            report["backups"].append(
                _backup_entry(
                    agy_bridge_plugin,
                    backup_dir / "antigravity-plugins" / "antigravity-codex-bridge",
                    dry_run=dry_run,
                )
            )
            _remove_entry(agy_bridge_plugin, dry_run=dry_run)

        for tag, skills_parent in (
            ("gemini-config", eff_home / ".gemini" / "config" / "skills"),
            ("gemini-antigravity", eff_home / ".gemini" / "antigravity" / "skills"),
        ):
            loose_cb = skills_parent / "codex-bridge"
            if _exists_or_symlink(loose_cb):
                bkp = _backup_entry(
                    loose_cb,
                    backup_dir / "antigravity-loose-skills" / tag / "codex-bridge",
                    dry_run=dry_run,
                )
                report["backups"].append(bkp)
                report["duplicates_removed"].append(str(loose_cb))
                _remove_entry(loose_cb, dry_run=dry_run)

    if not args.antigravity_only:
        codex_bridge_skill = codex_home / "skills" / "antigravity-bridge"
        if _exists_or_symlink(codex_bridge_skill):
            report["backups"].append(
                _backup_entry(
                    codex_bridge_skill,
                    backup_dir / "codex-skills" / "antigravity-bridge",
                    dry_run=dry_run,
                )
            )
            _remove_entry(codex_bridge_skill, dry_run=dry_run)

        codex_toml_path = codex_home / "config.toml"
        if codex_toml_path.is_file():
            report["backups"].append(
                _backup_entry(
                    codex_toml_path,
                    backup_dir / "codex-config.toml",
                    dry_run=dry_run,
                )
            )

    # Step 2: Run bridge official installer
    installer_src = (bundle_root / "bridge" / "src") if dry_run else (bridge_dir / "src")
    cmd = [python_exe, "-m", "agent_bridge", "install", "--json"]
    if args.with_hooks:
        cmd.append("--with-hooks")
    if args.antigravity_only:
        cmd.append("--antigravity-only")
    if args.codex_only:
        cmd.append("--codex-only")
    if dry_run:
        cmd.append("--dry-run")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(installer_src)
    env["HOME"] = str(eff_home)

    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        report["ok"] = False
        report["steps"]["bridge_installer"] = {
            "ok": False,
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    try:
        installer_res = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        report["ok"] = False
        report["steps"]["bridge_installer"] = {
            "ok": False,
            "error": f"Failed to parse installer JSON output: {exc}",
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    report["steps"]["bridge_installer"] = installer_res

    # Step 3: Install Antigravity Sidecar & ~/.agent-bridge/config.json
    if not args.codex_only:
        bridge_agentapi_bin = str(bridge_dir / "bin" / "bridge-agentapi")
        sidecar_path = agy_bridge_plugin / "sidecars" / "agentapi" / "sidecar.json"
        sidecar_payload = {
            "display_name": "Antigravity\u2013Codex agentapi",
            "description": "Forwards explicit bridge calls to Antigravity over a private Unix socket.",
            "command": bridge_agentapi_bin,
            "args": ["serve"],
            "restart_policy": "on-failure",
        }
        _write_json(sidecar_path, sidecar_payload, dry_run=dry_run)

        agent_cfg_path = bridge_home / "config.json"
        existing_cfg: Dict[str, Any] = {}
        if agent_cfg_path.is_file():
            try:
                loaded = json.loads(agent_cfg_path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    raise ValueError("config.json must be a JSON object")
                existing_cfg = loaded
            except Exception as exc:
                report["ok"] = False
                report["steps"]["sidecar_and_config"] = {
                    "ok": False,
                    "error": f"Existing {agent_cfg_path} is not valid JSON object: {exc}",
                }
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 1
            report["backups"].append(
                _backup_entry(
                    agent_cfg_path,
                    backup_dir / "agent-bridge-config.json",
                    dry_run=dry_run,
                )
            )

        updated_cfg = dict(existing_cfg)
        updated_cfg["agentapi_bin"] = bridge_agentapi_bin
        _write_json(agent_cfg_path, updated_cfg, dry_run=dry_run)

        report["steps"]["sidecar_and_config"] = {
            "ok": True,
            "sidecar_json": str(sidecar_path),
            "sidecar_command": bridge_agentapi_bin,
            "agent_bridge_config": str(agent_cfg_path),
            "preserved_keys": sorted(k for k in existing_cfg.keys() if k != "agentapi_bin"),
        }

    # Step 4: Install/Replace codex-sop-engineering in Antigravity
    if include_sop and not args.codex_only:
        sop_plugin_dst = agy_plugins_dir / "codex-sop-engineering"
        if _exists_or_symlink(sop_plugin_dst):
            report["backups"].append(
                _backup_entry(
                    sop_plugin_dst,
                    backup_dir / "antigravity-plugins" / "codex-sop-engineering",
                    dry_run=dry_run,
                )
            )
            _remove_entry(sop_plugin_dst, dry_run=dry_run)
        _copy_tree(bundle_root / "sop-engineering", sop_plugin_dst, dry_run=dry_run)

        for tag, skills_parent in (
            ("gemini-config", eff_home / ".gemini" / "config" / "skills"),
            ("gemini-antigravity", eff_home / ".gemini" / "antigravity" / "skills"),
        ):
            for skill_name in sop_skills:
                loose = skills_parent / skill_name
                if _exists_or_symlink(loose):
                    bkp = _backup_entry(
                        loose,
                        backup_dir / "antigravity-loose-skills" / tag / skill_name,
                        dry_run=dry_run,
                    )
                    report["backups"].append(bkp)
                    report["duplicates_removed"].append(str(loose))
                    _remove_entry(loose, dry_run=dry_run)

        report["steps"]["antigravity_sop"] = {
            "ok": True,
            "plugin_dir": str(sop_plugin_dst),
            "skills_count": len(sop_skills),
        }

    # Step 5: Install/Replace the 14 SOP skills in Codex
    if include_sop and not args.antigravity_only:
        codex_skills_dir = codex_home / "skills"
        replaced_codex_skills: List[str] = []
        installed_codex_skills: List[str] = []
        for skill_name in sop_skills:
            src_skill = bundle_root / "sop-engineering" / "skills" / skill_name
            dst_skill = codex_skills_dir / skill_name
            if _exists_or_symlink(dst_skill):
                report["backups"].append(
                    _backup_entry(
                        dst_skill,
                        backup_dir / "codex-skills" / skill_name,
                        dry_run=dry_run,
                    )
                )
                _remove_entry(dst_skill, dry_run=dry_run)
                replaced_codex_skills.append(skill_name)
            else:
                installed_codex_skills.append(skill_name)
            _copy_tree(src_skill, dst_skill, dry_run=dry_run)

        agents_skills_dir = eff_home / ".agents" / "skills"
        for skill_name in sop_skills:
            dup = agents_skills_dir / skill_name
            if _exists_or_symlink(dup):
                report["backups"].append(
                    _backup_entry(
                        dup,
                        backup_dir / "agents-skills-duplicates" / skill_name,
                        dry_run=dry_run,
                    )
                )
                report["duplicates_removed"].append(str(dup))
                _remove_entry(dup, dry_run=dry_run)

        agents_bridge_skill = agents_skills_dir / "antigravity-bridge"
        if _exists_or_symlink(agents_bridge_skill):
            report["notes"].append(
                f"Detected {agents_bridge_skill} alongside {codex_skills_dir / 'antigravity-bridge'} "
                "(written automatically by agent_bridge installer when ~/.agents exists)."
            )

        report["steps"]["codex_sop"] = {
            "ok": True,
            "skills_dir": str(codex_skills_dir),
            "replaced_existing": replaced_codex_skills,
            "newly_installed": installed_codex_skills,
        }

    # Step 6: Verification & Doctor
    verification_errors: List[str] = []
    if not dry_run:
        skip_bridge = {"bin/bridge-agentapi"} if patched_agentapi else set()
        verification_errors.extend(
            _verify_manifest_tree(manifest_files, "bridge/", bridge_dir, skip_rel_paths=skip_bridge)
        )
        if patched_agentapi:
            ba = bridge_dir / "bin" / "bridge-agentapi"
            if not ba.is_file() or not os.access(str(ba), os.X_OK):
                verification_errors.append(f"Patched script missing or not executable: {ba}")

        if not args.codex_only:
            if include_sop:
                sop_plugin_dst = agy_plugins_dir / "codex-sop-engineering"
                verification_errors.extend(
                    _verify_manifest_tree(manifest_files, "sop-engineering/", sop_plugin_dst)
                )
            required_agy_bridge = [
                (agy_bridge_plugin / "plugin.json", None),
                (agy_bridge_plugin / "mcp_config.json", None),
                (agy_bridge_plugin / "skills" / "codex-bridge" / "SKILL.md", "bridge/skills/codex-bridge/SKILL.md"),
                (agy_bridge_plugin / "agents" / "bridge-readonly.md", "bridge/agents/bridge-readonly.md"),
                (agy_bridge_plugin / "sidecars" / "agentapi" / "sidecar.json", None),
            ]
            for fpath, mkey in required_agy_bridge:
                if not fpath.is_file():
                    verification_errors.append(f"Missing Antigravity bridge file: {fpath}")
                elif mkey and _sha256_file(fpath) != manifest_files[mkey]["sha256"]:
                    verification_errors.append(f"SHA256 mismatch for {fpath}")

            try:
                mcp_cfg = json.loads((agy_bridge_plugin / "mcp_config.json").read_text(encoding="utf-8"))
                actual_pp = mcp_cfg["mcpServers"]["agent-bridge"]["env"]["PYTHONPATH"]
                expected_pp = str(bridge_dir / "src")
                if actual_pp != expected_pp:
                    verification_errors.append(
                        f"mcp_config.json PYTHONPATH mismatch: expected {expected_pp}, got {actual_pp}"
                    )
            except Exception as exc:
                verification_errors.append(f"Failed to verify mcp_config.json: {exc}")

            try:
                sc_cfg = json.loads(
                    (agy_bridge_plugin / "sidecars" / "agentapi" / "sidecar.json").read_text(encoding="utf-8")
                )
                expected_cmd = str(bridge_dir / "bin" / "bridge-agentapi")
                if sc_cfg.get("command") != expected_cmd:
                    verification_errors.append(
                        f"sidecar.json command mismatch: expected {expected_cmd}, got {sc_cfg.get('command')}"
                    )
            except Exception as exc:
                verification_errors.append(f"Failed to verify sidecar.json: {exc}")

            try:
                ab_cfg = json.loads((bridge_home / "config.json").read_text(encoding="utf-8"))
                ab_bin = Path(str(ab_cfg.get("agentapi_bin") or ""))
                expected_cmd = str(bridge_dir / "bin" / "bridge-agentapi")
                if str(ab_bin) != expected_cmd or not os.access(str(ab_bin), os.X_OK):
                    verification_errors.append(
                        f"~/.agent-bridge/config.json agentapi_bin invalid: {ab_bin}"
                    )
            except Exception as exc:
                verification_errors.append(f"Failed to verify {bridge_home / 'config.json'}: {exc}")

        if not args.antigravity_only:
            codex_skills_dir = codex_home / "skills"
            if include_sop:
                for skill_name in sop_skills:
                    verification_errors.extend(
                        _verify_manifest_tree(
                            manifest_files,
                            f"sop-engineering/skills/{skill_name}/",
                            codex_skills_dir / skill_name,
                        )
                    )
            ab_skill = codex_skills_dir / "antigravity-bridge" / "SKILL.md"
            if not ab_skill.is_file():
                verification_errors.append(f"Missing Codex bridge skill: {ab_skill}")
            elif _sha256_file(ab_skill) != manifest_files["bridge/skills/antigravity-bridge/SKILL.md"]["sha256"]:
                verification_errors.append(f"SHA256 mismatch for {ab_skill}")

            codex_toml = codex_home / "config.toml"
            if not codex_toml.is_file():
                verification_errors.append(f"Missing Codex config.toml: {codex_toml}")
            else:
                toml_text = codex_toml.read_text(encoding="utf-8")
                if "[mcp_servers.agent_bridge]" not in toml_text or str(bridge_dir / "src") not in toml_text:
                    verification_errors.append(
                        f"{codex_toml} missing [mcp_servers.agent_bridge] or PYTHONPATH={bridge_dir / 'src'}"
                    )

        report["verification"] = {
            "ok": len(verification_errors) == 0,
            "errors": verification_errors,
        }
        if verification_errors:
            report["ok"] = False

        if not args.skip_doctor:
            doc_env = dict(os.environ)
            doc_env["PYTHONPATH"] = str(bridge_dir / "src")
            doc_env["HOME"] = str(eff_home)
            doc_proc = subprocess.run(
                [python_exe, "-m", "agent_bridge", "doctor", "--json"],
                env=doc_env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            try:
                report["doctor"] = json.loads(doc_proc.stdout)
            except json.JSONDecodeError:
                report["doctor"] = {
                    "ok": False,
                    "returncode": doc_proc.returncode,
                    "stdout": doc_proc.stdout,
                    "stderr": doc_proc.stderr,
                }
    else:
        report["verification"] = {"ok": True, "skipped": "dry_run"}

    plugins_note = (
        "'antigravity-codex-bridge' and 'codex-sop-engineering' plugins"
        if include_sop
        else "'antigravity-codex-bridge' plugin"
    )
    report["notes"].extend(
        [
            "NOT synced intentionally: Codex/Antigravity logins & auth, .env files, ~/.agent-bridge/bridge.db, ~/.codex/AGENTS.md, unrelated skills/MCPs, ~/.gemini/config/config.json.",
            f"Next in Antigravity UI: open Customizations, verify {plugins_note} AND 'Antigravity\u2013Codex agentapi' sidecar are enabled (do NOT hand-edit ~/.gemini/config/config.json).",
            "Finally: restart or reload MCP servers in both Antigravity and Codex Desktop App so new tools and skills take effect.",
        ]
    )

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
