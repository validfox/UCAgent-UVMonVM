"""Remote pilot preflight: validate Windows/Linux paths, read project.cshrc,
check SSH + tcsh + python3 + gsim on the shared Linux VM.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List

from .cshrc import PROJECT_ENV_KEYS, locate_local_project
from .ssh import ExecResult, RemoteError, run_remote, tcsh_quote

_KEYS_ORDER = ("PRJ_NAME", "PRJ_ROOT", "DESIGN_ROOT", "DIG_ROOT", "DV_ROOT", "SIM_ROOT")


def _check(name: str, ok: bool, detail: str = "") -> Dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": str(detail or "")[-2000:]}


def _tail(text: str, limit: int = 400) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return (lines[-1] if lines else "")[:limit]


def _result(ok: bool, host: str, checks: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "ok": bool(ok),
        "host": host,
        "shell": "tcsh",
        "checks": checks,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    data.update(extra)
    return data


def preflight(
    host: str,
    windows_path: str,
    linux_path: str,
    *,
    connect_timeout: int = 15,
    timeout: float = 30.0,
    load_bashrc: bool = False,
    runner: Callable[[Dict[str, Any], str, float], ExecResult] = run_remote,
) -> Dict[str, Any]:
    """Validate the project paths and the remote SSH/tcsh/gsim environment.

    ``runner`` is injectable so tests can simulate the VM without SSH.
    """
    host = (host or "").strip()
    windows_path = (windows_path or "").strip()
    linux_path = (linux_path or "").strip()
    checks: List[Dict[str, Any]] = []

    # 1. Windows project dir + project.cshrc (read only, no execution)
    local: Dict[str, Any] = {}
    if not windows_path:
        checks.append(_check("windows_path", False, "Windows project directory is empty"))
        return _result(False, host, checks)
    try:
        local = locate_local_project(windows_path)
        checks.append(_check("windows_path", True, local["digital_dir"]))
    except (FileNotFoundError, OSError, ValueError) as error:
        checks.append(_check("windows_path", False, str(error)))
        return _result(False, host, checks)

    env_local = local.get("env", {})
    missing = local.get("missing_env", [])
    checks.append(_check(
        "project_cshrc",
        not missing,
        "missing: " + ", ".join(missing) if missing
        else "PRJ_NAME=" + str(env_local.get("PRJ_NAME", "")),
    ))

    if not host:
        checks.append(_check("ssh", False, "remote host is empty (e.g. felix@192.168.49.128)"))
        return _result(False, host, checks, windows={
            "project_root": local.get("project_root"), "digital_dir": local.get("digital_dir"),
            "cshrc_path": local.get("cshrc_path"),
        }, env_local=env_local, aliases=local.get("aliases", {}))
    if not linux_path:
        checks.append(_check("linux_path", False, "Linux shared project path is empty"))
        return _result(False, host, checks, windows={
            "project_root": local.get("project_root"), "digital_dir": local.get("digital_dir"),
            "cshrc_path": local.get("cshrc_path"),
        }, env_local=env_local, aliases=local.get("aliases", {}))

    config: Dict[str, Any] = {"host": host, "connect_timeout": connect_timeout, "load_bashrc": bool(load_bashrc)}

    def run(script: str, limit: float = timeout) -> ExecResult:
        return runner(config, script, limit)

    # 2. SSH connectivity
    try:
        result = run("echo UCA_REMOTE_OK")
    except RemoteError as error:
        checks.append(_check("ssh", False, str(error)))
        return _result(False, host, checks, windows={"project_root": local.get("project_root"), "digital_dir": local.get("digital_dir"), "cshrc_path": local.get("cshrc_path")}, env_local=env_local, aliases=local.get("aliases", {}))
    ssh_ok = (not result.timed_out) and result.exit_code == 0 and "UCA_REMOTE_OK" in result.stdout
    ssh_detail = _tail(result.stdout) if ssh_ok else (_tail(result.stderr or result.stdout) or ("timeout" if result.timed_out else ""))
    checks.append(_check("ssh", ssh_ok, ssh_detail))
    base_extra: Dict[str, Any] = {
        "windows": {
            "project_root": local.get("project_root"),
            "digital_dir": local.get("digital_dir"),
            "cshrc_path": local.get("cshrc_path"),
        },
        "linux": {"input": linux_path},
        "env_local": env_local,
        "aliases": local.get("aliases", {}),
    }
    if not ssh_ok:
        return _result(False, host, checks, **base_extra)

    if load_bashrc:
        result = run("echo UCA_BASHRC_OK")
        bashrc_ok = result.exit_code == 0 and "UCA_BASHRC_OK" in result.stdout
        checks.append(_check("bashrc", bashrc_ok, "bash -ic (~/.bashrc) -> tcsh" if bashrc_ok else _tail(result.stderr or result.stdout)))
        if not bashrc_ok:
            return _result(False, host, checks, **base_extra)

    # 3. tcsh/csh responds (we always invoke tcsh -c, regardless of login shell)
    result = run("echo $shell")
    shell_value = _tail(result.stdout)
    checks.append(_check("shell_tcsh", result.exit_code == 0 and "csh" in shell_value.lower(), shell_value or _tail(result.stderr)))

    # 4. python3 available
    result = run("python3 --version")
    if result.exit_code == 0:
        detail = _tail(result.stdout) or _tail(result.stderr)
    else:
        detail = _tail(result.stderr or result.stdout) or "python3 not found"
    checks.append(_check("python3", result.exit_code == 0, detail))

    # 5. Locate the digital dir on Linux: <linux>/digital/project.cshrc or <linux>/project.cshrc
    linux_clean = linux_path.rstrip("/") or "/"
    digital_dir = ""
    candidates = [linux_clean] if linux_clean.endswith("/digital") else [linux_clean + "/digital", linux_clean]
    for candidate in candidates:
        result = run(f"test -f {tcsh_quote(candidate + '/project.cshrc')} && echo UCA_OK")
        if result.exit_code == 0 and "UCA_OK" in result.stdout:
            digital_dir = candidate
            break
    checks.append(_check("linux_project_cshrc", bool(digital_dir), digital_dir or f"project.cshrc not found under {linux_clean} (tried {', '.join(candidates)})"))
    if not digital_dir:
        return _result(False, host, checks, **base_extra)
    base_extra["linux"] = {
        "input": linux_path,
        "digital_dir": digital_dir,
        "project_root": digital_dir[:-len("/digital")] if digital_dir.endswith("/digital") else digital_dir,
    }

    # 6. source project.cshrc remotely + read env values
    env_remote: Dict[str, str] = {}
    script = (
        f"cd {tcsh_quote(digital_dir)} && source project.cshrc && "
        'echo "UCA_ENV|$PRJ_NAME|$PRJ_ROOT|$DESIGN_ROOT|$DIG_ROOT|$DV_ROOT|$SIM_ROOT"'
    )
    result = run(script)
    env_line = next((line for line in result.stdout.splitlines() if line.startswith("UCA_ENV|")), "")
    if env_line:
        values = env_line.split("|")[1:]
        env_remote = dict(zip(_KEYS_ORDER, values))
    remote_env_ok = result.exit_code == 0 and all(env_remote.get(key) for key in PROJECT_ENV_KEYS)
    checks.append(_check("remote_env", remote_env_ok, " ".join(f"{k}={env_remote.get(k, '')}" for k in _KEYS_ORDER) if remote_env_ok else _tail(result.stderr or result.stdout)))
    base_extra["env_remote"] = env_remote

    # 7. sim.setup and gsim script present (relative to sourced env)
    for name, relpath in (("sim_setup", "$DV_ROOT/sim.setup"), ("grievous_py", "$DV_ROOT/script/grievous.py")):
        script = f"cd {tcsh_quote(digital_dir)} && source project.cshrc && test -f \"{relpath}\" && echo UCA_OK"
        result = run(script)
        checks.append(_check(name, result.exit_code == 0 and "UCA_OK" in result.stdout, relpath))

    # 8. disk info (informational)
    result = run("df -Pk ~ | tail -1")
    checks.append(_check("disk", result.exit_code == 0, _tail(result.stdout)))

    ok = all(item["ok"] for item in checks)
    return _result(ok, host, checks, **base_extra)