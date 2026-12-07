#!/usr/bin/env python3
"""Refresh repo payload from local installations and regenerate MANIFEST.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List


IGNORE_NAMES = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".mypy_cache", ".ruff_cache"}
IGNORE_SUFFIXES = (".pyc", ".pyo")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _should_skip(path: Path) -> bool:
    if any(part in IGNORE_NAMES for part in path.parts):
        return True
    return path.name.endswith(IGNORE_SUFFIXES)


def _read_bridge_version(repo_root: Path) -> str:
    init_py = repo_root / "bridge" / "src" / "agent_bridge" / "__init__.py"
    if init_py.is_file():
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_py.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return "0.1.0"


def _read_sop_version(repo_root: Path) -> str:
    pj = repo_root / "sop-engineering" / "plugin.json"
    if pj.is_file():
        data = json.loads(pj.read_text(encoding="utf-8"))
        return str(data.get("version") or "1.0.0")
    return "1.0.0"


def build_manifest(repo_root: Path) -> Dict[str, object]:
    bridge_skills = sorted(
        p.name for p in (repo_root / "bridge" / "skills").iterdir() if p.is_dir() and not _should_skip(p)
    )
    sop_skills = sorted(
        p.name
        for p in (repo_root / "sop-engineering" / "skills").iterdir()
        if p.is_dir() and not _should_skip(p)
    )

    files: Dict[str, Dict[str, object]] = {}
    for top in ("bridge", "sop-engineering"):
        base = repo_root / top
        for path in sorted(base.rglob("*")):
            if not path.is_file() or _should_skip(path):
                continue
            rel = path.relative_to(repo_root).as_posix()
            files[rel] = {
                "sha256": _sha256_file(path),
                "size": path.stat().st_size,
            }

    return {
        "bundle_name": "antigravity-codex-bridge-kit",
        "build_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "bridge_version": _read_bridge_version(repo_root),
        "sop_plugin_version": _read_sop_version(repo_root),
        "bridge_skills": bridge_skills,
        "sop_skills": sop_skills,
        "file_count": len(files),
        "files": files,
    }


def _copy_clean(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".DS_Store", ".git")
    shutil.copytree(src, dst, ignore=ignore, symlinks=True)


def main(argv: List[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Sync local bridge + SOP installations into this repo and regenerate MANIFEST.json."
    )
    parser.add_argument(
        "--manifest-only",
        action="store_true",
        help="Only regenerate MANIFEST.json from current repo files without copying from ~/Tools or ~/.gemini.",
    )
    parser.add_argument(
        "--bridge-src",
        default="~/Tools/antigravity-codex-bridge",
        help="Local bridge source directory (default: ~/Tools/antigravity-codex-bridge).",
    )
    parser.add_argument(
        "--sop-src",
        default="~/.gemini/config/plugins/codex-sop-engineering",
        help="Local SOP plugin directory (default: ~/.gemini/config/plugins/codex-sop-engineering).",
    )
    args = parser.parse_args(argv)

    if not args.manifest_only:
        bridge_src = Path(os.path.expanduser(args.bridge_src)).resolve()
        sop_src = Path(os.path.expanduser(args.sop_src)).resolve()
        if not bridge_src.is_dir():
            raise SystemExit(f"Bridge source directory not found: {bridge_src}")
        if not sop_src.is_dir():
            raise SystemExit(f"SOP plugin directory not found: {sop_src}")

        _copy_clean(bridge_src, repo_root / "bridge")
        _copy_clean(sop_src, repo_root / "sop-engineering")
        for rel in ("bridge/install.sh", "bridge/uninstall.sh", "bridge/bin/bridge-agentapi"):
            p = repo_root / rel
            if p.is_file():
                os.chmod(p, 0o755)

    manifest = build_manifest(repo_root)
    manifest_path = repo_root / "MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "ok": True,
                "manifest": str(manifest_path),
                "build_date": manifest["build_date"],
                "file_count": manifest["file_count"],
                "bridge_skills": manifest["bridge_skills"],
                "sop_skills_count": len(manifest["sop_skills"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
