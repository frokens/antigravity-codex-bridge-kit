"""Dynamic, portable configuration and binary discovery for antigravity-codex-bridge."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple


def _is_executable(path: Path) -> bool:
    try:
        return path.is_file() and os.access(str(path), os.X_OK)
    except OSError:
        return False


def _first_executable(candidates: List[Path]) -> Optional[str]:
    for candidate in candidates:
        if _is_executable(candidate):
            return str(candidate)
    return None


def _parse_version_tuple(name: str) -> Tuple[int, ...]:
    parts = re.findall(r"\d+", name)
    return tuple(int(p) for p in parts) if parts else (0,)


def _discover_nvm_binaries(home: Path, binary_name: str) -> List[Path]:
    nvm_root = home / ".nvm" / "versions" / "node"
    if not nvm_root.is_dir():
        return []
    try:
        dirs = [d for d in nvm_root.iterdir() if d.is_dir()]
    except OSError:
        return []
    dirs.sort(key=lambda p: _parse_version_tuple(p.name), reverse=True)
    return [d / "bin" / binary_name for d in dirs]


def _load_user_config(config_file: Path) -> Dict[str, Any]:
    if not config_file.is_file():
        return {}
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception as exc:
        print(
            f"[agent-bridge] Warning: failed to parse {config_file}: {exc}",
            file=sys.stderr,
        )
    return {}


def _discover_codex_bin(
    env: Mapping[str, str],
    home: Path,
    user_cfg: Mapping[str, Any],
) -> Optional[str]:
    override = env.get("BRIDGE_CODEX_BIN") or user_cfg.get("codex_bin")
    if isinstance(override, str) and override.strip():
        expanded = Path(os.path.expanduser(override.strip()))
        if _is_executable(expanded):
            return str(expanded)

    which_hit = shutil.which("codex", path=env.get("PATH"))
    if which_hit:
        return which_hit

    candidates: List[Path] = [
        Path("/opt/homebrew/bin/codex"),
        Path("/usr/local/bin/codex"),
        home / ".local" / "bin" / "codex",
        home / ".npm-global" / "bin" / "codex",
        home / ".volta" / "bin" / "codex",
    ]
    candidates.extend(_discover_nvm_binaries(home, "codex"))
    candidates.extend(
        [
            Path("/Applications/Codex.app/Contents/Resources/codex"),
            Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"),
            home / "Applications" / "Codex.app" / "Contents" / "Resources" / "codex",
            home
            / "Applications"
            / "Codex.app"
            / "Contents"
            / "Resources"
            / "codex-cli"
            / "bin"
            / "codex",
            Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
            home
            / "Applications"
            / "ChatGPT.app"
            / "Contents"
            / "Resources"
            / "codex-cli"
            / "bin"
            / "codex",
        ]
    )
    return _first_executable(candidates)


def _discover_agentapi_bin(
    env: Mapping[str, str],
    home: Path,
    user_cfg: Mapping[str, Any],
) -> Optional[str]:
    override = env.get("BRIDGE_AGENTAPI_BIN") or user_cfg.get("agentapi_bin")
    if isinstance(override, str) and override.strip():
        expanded = Path(os.path.expanduser(override.strip()))
        if _is_executable(expanded):
            return str(expanded)

    which_hit = shutil.which("agentapi", path=env.get("PATH"))
    if which_hit:
        return which_hit

    candidates = [
        home / ".gemini" / "antigravity" / "bin" / "agentapi",
        home / "Library" / "Application Support" / "Antigravity" / "bin" / "agentapi",
        Path("/opt/homebrew/bin/agentapi"),
        Path("/usr/local/bin/agentapi"),
    ]
    return _first_executable(candidates)


def _discover_agy_bin(
    env: Mapping[str, str],
    home: Path,
    user_cfg: Mapping[str, Any],
) -> Optional[str]:
    override = env.get("BRIDGE_AGY_BIN") or user_cfg.get("agy_bin")
    if isinstance(override, str) and override.strip():
        expanded = Path(os.path.expanduser(override.strip()))
        if _is_executable(expanded):
            return str(expanded)

    which_hit = shutil.which("agy", path=env.get("PATH"))
    if which_hit:
        return which_hit

    candidates: List[Path] = [
        Path("/opt/homebrew/bin/agy"),
        Path("/usr/local/bin/agy"),
        home / ".local" / "bin" / "agy",
        home / ".gemini" / "antigravity" / "bin" / "agy",
        home / "Library" / "Application Support" / "Antigravity" / "bin" / "agy",
        Path("/Applications/Antigravity.app/Contents/Resources/app/bin/agy"),
        Path("/Applications/Antigravity.app/Contents/Resources/bin/agy"),
    ]
    candidates.extend(_discover_nvm_binaries(home, "agy"))
    return _first_executable(candidates)


def _surface_name_from_dir(parent_name: str) -> str:
    if parent_name == "antigravity":
        return "app"
    if parent_name == "antigravity-cli":
        return "cli"
    if parent_name == "antigravity-ide":
        return "ide"
    if parent_name.startswith("antigravity-"):
        return parent_name[len("antigravity-") :] or "other"
    return parent_name


def _discover_antigravity_brain_dirs(
    env: Mapping[str, str],
    home: Path,
    user_cfg: Mapping[str, Any],
) -> Dict[str, Path]:
    found: Dict[str, Path] = {}

    gemini_dir = home / ".gemini"
    if gemini_dir.is_dir():
        try:
            entries = sorted(gemini_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            entries = []
        for entry in entries:
            if entry.is_dir() and entry.name.startswith("antigravity"):
                brain = entry / "brain"
                if brain.is_dir():
                    surface = _surface_name_from_dir(entry.name)
                    found[surface] = brain

    cfg_dirs = user_cfg.get("antigravity_brain_dirs")
    if isinstance(cfg_dirs, dict):
        for k, v in cfg_dirs.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                p = Path(os.path.expanduser(v.strip()))
                if p.is_dir():
                    found[k] = p
    elif isinstance(cfg_dirs, list):
        for idx, v in enumerate(cfg_dirs):
            if isinstance(v, str) and v.strip():
                p = Path(os.path.expanduser(v.strip()))
                if p.is_dir():
                    surface = _surface_name_from_dir(p.parent.name)
                    if surface in found:
                        surface = f"{surface}-{idx}"
                    found[surface] = p

    env_dirs = env.get("BRIDGE_AGY_DIRS", "").strip()
    if env_dirs:
        for idx, raw in enumerate(env_dirs.split(os.pathsep)):
            raw = raw.strip()
            if not raw:
                continue
            p = Path(os.path.expanduser(raw))
            if p.is_dir():
                surface = _surface_name_from_dir(p.parent.name)
                if surface in found and found[surface] != p:
                    surface = f"{surface}-env{idx}"
                found[surface] = p

    order = {"app": 0, "cli": 1, "ide": 2}
    ordered_keys = sorted(found.keys(), key=lambda k: (order.get(k, 99), k))
    return {k: found[k] for k in ordered_keys}


def find_latest_codex_sqlite(codex_home: Path, prefix: str) -> Optional[Path]:
    """Find highest-versioned SQLite file for a Codex store prefix (e.g. state_5.sqlite)."""
    search_dirs = [codex_home]
    sqlite_subdir = codex_home / "sqlite"
    if sqlite_subdir.is_dir():
        search_dirs.append(sqlite_subdir)

    pattern = re.compile(rf"^{re.escape(prefix)}_(\d+)\.sqlite$")
    candidates: List[Tuple[int, float, Path]] = []

    for directory in search_dirs:
        if not directory.is_dir():
            continue
        try:
            for item in directory.iterdir():
                if not item.is_file():
                    continue
                match = pattern.match(item.name)
                if match:
                    ver = int(match.group(1))
                    try:
                        mtime = item.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    candidates.append((ver, mtime, item))
        except OSError:
            continue

    if candidates:
        candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return candidates[0][2]

    for directory in search_dirs:
        fallback = directory / f"{prefix}.sqlite"
        if fallback.is_file():
            return fallback
    return None


@dataclass
class BridgeConfig:
    """Resolved runtime configuration for antigravity-codex-bridge."""

    bridge_home: Path
    db_path: Path
    config_file: Path
    codex_home: Path
    codex_bin: Optional[str] = None
    agentapi_bin: Optional[str] = None
    agy_bin: Optional[str] = None
    antigravity_brain_dirs: Dict[str, Path] = field(default_factory=dict)
    antigravity_thinking_models: Dict[str, str] = field(default_factory=dict)
    max_hops: int = 3
    default_timeout_sec: int = 120
    client_platform: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "bridge_home": str(self.bridge_home),
            "db_path": str(self.db_path),
            "config_file": str(self.config_file),
            "codex_home": str(self.codex_home),
            "codex_bin": self.codex_bin,
            "agentapi_bin": self.agentapi_bin,
            "agy_bin": self.agy_bin,
            "antigravity_brain_dirs": {
                k: str(v) for k, v in self.antigravity_brain_dirs.items()
            },
            "antigravity_thinking_models": dict(self.antigravity_thinking_models),
            "max_hops": self.max_hops,
            "default_timeout_sec": self.default_timeout_sec,
            "client_platform": self.client_platform,
        }


def _safe_int(value: Any, default: int, minimum: int = 1) -> int:
    try:
        parsed = int(value)
        return parsed if parsed >= minimum else default
    except (TypeError, ValueError):
        return default


def discover_config(
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> BridgeConfig:
    """Discover local binaries, directories, and bridge overrides dynamically."""
    effective_env = os.environ if env is None else env
    effective_home = (home or Path.home()).expanduser().resolve()

    raw_bridge_home = effective_env.get("BRIDGE_HOME")
    bridge_home = (
        Path(os.path.expanduser(raw_bridge_home)).resolve()
        if raw_bridge_home
        else effective_home / ".agent-bridge"
    )
    config_file = bridge_home / "config.json"
    user_cfg = _load_user_config(config_file)

    db_override = effective_env.get("BRIDGE_DB_PATH") or user_cfg.get("db_path")
    db_path = (
        Path(os.path.expanduser(str(db_override))).resolve()
        if db_override
        else bridge_home / "bridge.db"
    )

    raw_codex_home = (
        effective_env.get("BRIDGE_CODEX_HOME")
        or effective_env.get("CODEX_HOME")
        or user_cfg.get("codex_home")
    )
    codex_home = (
        Path(os.path.expanduser(str(raw_codex_home))).resolve()
        if raw_codex_home
        else effective_home / ".codex"
    )

    codex_bin = _discover_codex_bin(effective_env, effective_home, user_cfg)
    agentapi_bin = _discover_agentapi_bin(effective_env, effective_home, user_cfg)
    agy_bin = _discover_agy_bin(effective_env, effective_home, user_cfg)
    brain_dirs = _discover_antigravity_brain_dirs(
        effective_env, effective_home, user_cfg
    )

    max_hops = _safe_int(
        effective_env.get("BRIDGE_MAX_HOPS", user_cfg.get("max_hops")),
        default=3,
        minimum=1,
    )
    default_timeout_sec = _safe_int(
        effective_env.get(
            "BRIDGE_DEFAULT_TIMEOUT", user_cfg.get("default_timeout_sec")
        ),
        default=120,
        minimum=5,
    )

    client_platform = effective_env.get("BRIDGE_CLIENT_PLATFORM")
    if client_platform:
        client_platform = client_platform.strip().lower() or None

    raw_models = user_cfg.get("antigravity_thinking_models")
    thinking_models: Dict[str, str] = {}
    if isinstance(raw_models, dict):
        for k, v in raw_models.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                thinking_models[k.strip().lower()] = v.strip()

    return BridgeConfig(
        bridge_home=bridge_home,
        db_path=db_path,
        config_file=config_file,
        codex_home=codex_home,
        codex_bin=codex_bin,
        agentapi_bin=agentapi_bin,
        agy_bin=agy_bin,
        antigravity_brain_dirs=brain_dirs,
        antigravity_thinking_models=thinking_models,
        max_hops=max_hops,
        default_timeout_sec=default_timeout_sec,
        client_platform=client_platform,
    )
