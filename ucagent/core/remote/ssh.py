"""SSH executor for the shared Linux VM (tcsh login shell)."""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


class RemoteError(RuntimeError):
    """Raised when the local SSH transport itself is unavailable."""


@dataclass
class ExecResult:
    """One remote command execution result."""
    script: str
    exit_code: int
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "script": self.script, "exit_code": self.exit_code,
            "stdout": self.stdout, "stderr": self.stderr,
            "duration_s": round(self.duration_s, 3), "timed_out": self.timed_out,
        }


def tcsh_quote(value: str) -> str:
    """Quote a literal string for use inside tcsh double quotes.

    ``$``, backtick and ``!`` are escaped so the literal path is not expanded.
    """
    if "\n" in value or "\r" in value:
        raise ValueError("path/argument must not contain newlines")
    escaped = (
        str(value).replace("\\", "\\\\").replace('"', '\\"')
        .replace("$", "\\$").replace("`", "\\`").replace("!", "\\!")
    )
    return '"' + escaped + '"'


def _single_quote(value: str) -> str:
    """POSIX/tcsh single-quote escaping (works for bash/sh/zsh/tcsh login shells)."""
    return "'" + str(value).replace("'", "'\\''") + "'"


def build_ssh_command(config: Dict[str, Any], script: str) -> List[str]:
    """Build the ``ssh`` argv for a single tcsh script.

    The login shell on a VM may be bash/sh/zsh (not tcsh).  We therefore never
    rely on the login shell language: the command sent over SSH is always
    ``<shell> -c '<script>'`` (default shell: tcsh), which any POSIX-like
    login shell parses.  The script itself is tcsh syntax.  No local shell is
    involved.
    """
    host = str(config.get("host") or "").strip()
    if not host:
        raise RemoteError("remote host is empty (set host, e.g. felix@192.168.49.128)")
    shell = str(config.get("shell") or "tcsh").strip() or "tcsh"
    if "\n" in shell or "\r" in shell or " " in shell:
        raise RemoteError(f"invalid remote shell: {shell!r}")
    connect_timeout = int(config.get("connect_timeout") or 15)
    options: Dict[str, str] = {
        "BatchMode": "yes",
        "ConnectTimeout": str(connect_timeout),
        "StrictHostKeyChecking": "accept-new",
    }
    for item in config.get("ssh_options") or []:
        if isinstance(item, str) and "=" in item:
            key, value = item.split("=", 1)
            options[key.strip()] = value.strip()
    argv: List[str] = ["ssh"]
    for key, value in options.items():
        argv.extend(["-o", f"{key}={value}"])
    remote_command = f"{shell} -c {_single_quote(script)}"
    if config.get("load_bashrc"):
        # VM default shell may be bash and keep EDA env vars in ~/.bashrc.
        # Let an interactive bash load ~/.bashrc first, then exec tcsh so all
        # exported variables (PATH, VCS_HOME, license vars, ...) are inherited.
        inner = f"exec {shell} -c {_single_quote(script)}"
        remote_command = f"bash -ic {_single_quote(inner)}"
    argv.extend([host, remote_command])
    return argv


def _decode(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_remote(config: Dict[str, Any], script: str, timeout: float = 60.0) -> ExecResult:
    """Run a tcsh script on the remote host over passwordless SSH."""
    argv = build_ssh_command(config, script)
    started = time.monotonic()
    try:
        # Feed an explicitly closed stdin pipe.  Windows OpenSSH with
        # stdin=DEVNULL does not deliver EOF to the remote command, and URG's
        # parallel merge ends with ``more ./final_results.log`` which then
        # blocks until the SSH channel closes (regression appears to hang
        # ~3-4 min until the master console is closed).  A closed pipe sends
        # CHANNEL_EOF immediately, so ``more`` exits at once.
        proc = subprocess.run(
            argv, input="", capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except FileNotFoundError as error:  # pragma: no cover - platform dependent
        raise RemoteError("ssh client not found on PATH (install Windows OpenSSH Client)") from error
    except OSError as error:  # pragma: no cover - platform dependent
        raise RemoteError(f"failed to start ssh: {error}") from error
    except subprocess.TimeoutExpired as error:
        return ExecResult(
            script=script, exit_code=-1,
            stdout=_decode(error.stdout), stderr=_decode(error.stderr),
            duration_s=time.monotonic() - started, timed_out=True,
        )
    return ExecResult(
        script=script, exit_code=int(proc.returncode or 0),
        stdout=proc.stdout or "", stderr=proc.stderr or "",
        duration_s=time.monotonic() - started,
    )