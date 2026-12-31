"""CLI adapter for ``ucagent remote check`` (P1 preflight) and ``ucagent remote run`` (P3)."""
from __future__ import annotations

import json
from typing import Any, Dict

from ucagent.core.remote import load_preferences, save_preferences
from ucagent.core.remote.preflight import preflight
from ucagent.core.remote.run import run_gsim_receipt

_USAGE = (
    "Usage:\n"
    "  ucagent remote check [--host HOST] [--windows-path DIR] [--linux-path DIR] [--timeout S] [--save] [--json]\n"
    "  ucagent remote run --mode single|regression [--test NAME | --regr-list LIST --group G] "
    "[--block B] [--cov] [--wave] [--clean] [--seed N] [--timeout S] "
    "[--receipt-name compile|smoke|case_run|coverage|final_regression] [--output-dir ai-docs] [--no-save] "
    "[--host HOST] [--windows-path DIR] [--linux-path DIR] [--load-bashrc] [--json]\n"
)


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


def _format_run_report(result: Dict[str, Any]) -> str:
    lines = [f"Remote gsim run: {'OK' if result.get('ok') else 'FAILED'}  (run_id: {result.get('run_id', '') or '-'})"]
    lines.append(f"  mode={result.get('mode')}  args={' '.join(str(a) for a in (result.get('args') or []))}")
    lines.append(
        f"  exit_code={result.get('exit_code')} timed_out={bool(result.get('timed_out'))} "
        f"duration_s={result.get('duration_s')}"
    )
    if result.get("receipt_name"):
        where = result.get("receipt_rel_path") or result.get("receipt_path") or ""
        lines.append(f"  receipt: {result.get('receipt_name')} -> {where or '(not saved)'}")
    review = result.get("review") or {}
    summary = review.get("summary") or {}
    lines.append(f"  review: ok={bool(review.get('ok'))} kind={summary.get('kind')} status={summary.get('status')}")
    if summary.get("summary"):
        lines.append(f"  summary: {summary.get('summary')}")
    coverage = summary.get("coverage") or {}
    if coverage:
        lines.append(f"  coverage: overall_percent={coverage.get('overall_percent')} metrics={coverage.get('metrics')}")
    for item in review.get("issues") or []:
        lines.append(f"  issue: {item}")
    for item in review.get("warnings") or []:
        lines.append(f"  warning: {item}")
    return "\n".join(lines)


def _resolve_target(args, prefs: Dict[str, Any]):
    host = (getattr(args, "host", "") or prefs.get("host") or "").strip()
    windows_path = (getattr(args, "windows_path", "") or prefs.get("windows_path") or "").strip()
    linux_path = (getattr(args, "linux_path", "") or prefs.get("linux_path") or "").strip()
    if not windows_path:
        print("missing --windows-path (or saved preference); e.g. --windows-path C:/Users/wufei/Documents/ai-rules-0/projects/mcuplus")
    if not linux_path:
        print("missing --linux-path (or saved preference); e.g. --linux-path ~/projects/mcuplus")
    if not host:
        print("missing --host (or saved preference); e.g. --host felix@192.168.49.128")
    return host, windows_path, linux_path


def _run_command(args) -> int:
    prefs = load_preferences()
    host, windows_path, linux_path = _resolve_target(args, prefs)
    if not (host and windows_path and linux_path):
        return 2
    try:
        result = run_gsim_receipt(
            host, windows_path, linux_path,
            mode=str(getattr(args, "mode", "single") or "single"),
            test=str(getattr(args, "test", "") or "").strip(),
            regr_list=str(getattr(args, "regr_list", "") or "").strip(),
            group=str(getattr(args, "group", "") or "").strip(),
            block=str(getattr(args, "block", "") or "").strip(),
            seed=str(getattr(args, "seed", "") or "").strip(),
            cov=bool(getattr(args, "cov", False)),
            wave=bool(getattr(args, "wave", False)),
            clean=bool(getattr(args, "clean", False)),
            load_bashrc=bool(getattr(args, "load_bashrc", False) or prefs.get("load_bashrc")),
            timeout=float(getattr(args, "timeout", 1200.0) or 1200.0),
            connect_timeout=int(prefs.get("connect_timeout") or 15) or 15,
            receipt_name=str(getattr(args, "receipt_name", "") or "").strip(),
            output_dir=str(getattr(args, "output_dir", "ai-docs") or "ai-docs").strip() or "ai-docs",
            save=not bool(getattr(args, "no_save", False)),
        )
    except (FileNotFoundError, OSError, ValueError) as error:
        print(f"remote run failed: {error}")
        return 2
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_run_report(result))
    return 0 if result.get("ok") else 1


def remote_main(args) -> int:
    """Dispatch ``ucagent remote ...`` subcommands."""
    command = getattr(args, "remote_command", None)
    if command == "run":
        return _run_command(args)
    if command != "check":
        print(_USAGE)
        return 2
    prefs = load_preferences()
    host, windows_path, linux_path = _resolve_target(args, prefs)
    if not (host and windows_path and linux_path):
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