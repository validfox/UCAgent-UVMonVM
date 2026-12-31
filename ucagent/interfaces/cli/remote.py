"""CLI adapter for ``ucagent remote check`` (P1 pilot preflight)."""
from __future__ import annotations

import json
from typing import Any, Dict

from ucagent.core.remote import load_preferences, save_preferences
from ucagent.core.remote.preflight import preflight


def _format_report(result: Dict[str, Any]) -> str:
    lines = [f"Remote preflight: {'PASS' if result.get('ok') else 'FAIL'}  (host: {result.get('host', '') or '-'})"]
    for item in result.get("checks", []):
        mark = "OK  " if item.get("ok") else "FAIL"
        lines.append(f"  [{mark}] {item.get('name', ''):<20} {item.get('detail', '')}")
    env = result.get("env_local") or {}
    if env:
        lines.append("project.cshrc env (read locally, not executed):")
        lines.extend(f"  {key}={value}" for key, value in env.items())
    remote_env = result.get("env_remote") or {}
    if remote_env:
        lines.append("remote sourced env (VM values):")
        lines.extend(f"  {key}={value}" for key, value in remote_env.items())
    linux = result.get("linux") or {}
    if linux.get("digital_dir"):
        lines.append(f"Linux digital dir: {linux['digital_dir']}")
    return "\n".join(lines)


def remote_main(args) -> int:
    """Dispatch ``ucagent remote ...`` subcommands."""
    command = getattr(args, "remote_command", None)
    if command != "check":
        print("Usage: ucagent remote check [--host HOST] [--windows-path DIR] [--linux-path DIR] [--timeout S] [--save] [--json]")
        return 2
    prefs = load_preferences()
    host = (getattr(args, "host", "") or prefs.get("host") or "").strip()
    windows_path = (getattr(args, "windows_path", "") or prefs.get("windows_path") or "").strip()
    linux_path = (getattr(args, "linux_path", "") or prefs.get("linux_path") or "").strip()
    if not windows_path:
        print("missing --windows-path (or saved preference); e.g. --windows-path C:/Users/wufei/Documents/ai-rules-0/projects/mcuplus")
        return 2
    if not linux_path:
        print("missing --linux-path (or saved preference); e.g. --linux-path ~/projects/mcuplus")
        return 2
    load_bashrc = bool(getattr(args, "load_bashrc", False) or prefs.get("load_bashrc"))
    if getattr(args, "save", False):
        save_preferences({"host": host, "windows_path": windows_path, "linux_path": linux_path, "load_bashrc": load_bashrc})
    result = preflight(
        host, windows_path, linux_path,
        connect_timeout=int(prefs.get("connect_timeout") or 15),
        timeout=float(getattr(args, "timeout", 30.0) or 30.0),
        load_bashrc=load_bashrc,
    )
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_report(result))
    return 0 if result.get("ok") else 1