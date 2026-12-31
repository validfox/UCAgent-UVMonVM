"""Persist the UI/CLI remote-pilot selection (host, Windows path, Linux path)."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

DEFAULTS: Dict[str, Any] = {
    "host": "felix@192.168.49.128",
    "shell": "tcsh",
    "connect_timeout": 15,
    "windows_path": "",
    "linux_path": "",
    "load_bashrc": False,
    "ssh_options": ["BatchMode=yes", "StrictHostKeyChecking=accept-new"],
}


@dataclass
class RemoteConfig:
    """Parameters for one remote (SSH + tcsh) invocation."""
    host: str
    shell: str = "tcsh"
    connect_timeout: int = 15
    ssh_options: List[str] = field(default_factory=list)


def preferences_path() -> Path:
    """User-level store: ``~/.ucagent/remote.json``."""
    return Path.home() / ".ucagent" / "remote.json"


def _setting_defaults() -> Dict[str, Any]:
    """Optional defaults from ``ucagent/setting.yaml``'s ``remote`` section."""
    try:
        import yaml
        from ucagent.util.config import UCAgentConfigLoader

        setting = Path(__file__).resolve().parents[2] / "setting.yaml"
        data = yaml.load(setting.read_text(encoding="utf-8"), Loader=UCAgentConfigLoader) or {}
        section = data.get("remote") if isinstance(data, dict) else None
        if isinstance(section, dict):
            return section
    except Exception:
        pass
    return {}


def defaults() -> Dict[str, Any]:
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in _setting_defaults().items() if v is not None})
    return merged


def load_preferences(path: Path | str | None = None) -> Dict[str, Any]:
    prefs = defaults()
    target = Path(path) if path is not None else preferences_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        data = {}
    if isinstance(data, dict):
        for key in DEFAULTS:
            value = data.get(key)
            if value is not None:
                prefs[key] = value
    return prefs


def save_preferences(values: Dict[str, Any], path: Path | str | None = None) -> Dict[str, Any]:
    """Merge ``values`` into the stored preferences atomically and return them."""
    target = Path(path) if path is not None else preferences_path()
    current = load_preferences(target)
    for key in ("host", "shell", "windows_path", "linux_path"):
        if key in values and isinstance(values[key], str):
            current[key] = values[key].strip()
    if "connect_timeout" in values:
        try:
            current["connect_timeout"] = int(values["connect_timeout"])
        except (TypeError, ValueError):
            pass
    if "load_bashrc" in values:
        current["load_bashrc"] = bool(values["load_bashrc"])
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".remote-", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(current, stream, ensure_ascii=False, indent=2)
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass
    return current