"""Windows-hostile POSIX calls in Master process management must degrade gracefully."""

import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from ucagent.interfaces.server.api_master import managed as managed_module
from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.util.functions import process_alive


def test_single_web_console_default_only_on_posix(monkeypatch):
    """--web-console needs fcntl/pty; on Windows the flag must be dropped, even if recorded before."""
    monkeypatch.setattr(managed_module.os, "name", "nt")
    stripped = managed_module.single_launch_defaults({"web_console": True, "tui": True})
    assert "web_console" not in stripped and "tui" not in stripped

    monkeypatch.setattr(managed_module.os, "name", "posix")
    assert managed_module.single_launch_defaults({})["web_console"] is True
    request = {"web_console": "127.0.0.1:9000", "tui": True}
    kept = managed_module.single_launch_defaults(request)
    assert kept["web_console"] == "127.0.0.1:9000" and kept["tui"] is True


def test_terminate_task_does_not_require_killpg():
    """Stopping a task falls back to os.kill without POSIX-only signals (Windows has no SIGKILL)."""
    MasterApiServer._terminate_task(SimpleNamespace(), {"pid": 999999, "launch_mode": "process"})
    MasterApiServer._terminate_task(SimpleNamespace(), {"pid": 999999, "launch_mode": "process"}, force=True)


def test_process_alive_reports_running_and_finished_child():
    assert process_alive(999999) is False
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert process_alive(child.pid) is True
    finally:
        child.kill()
        child.wait()
    assert process_alive(child.pid) is False


@pytest.mark.skipif(os.name != "nt", reason="Windows os.kill(pid, 0) dispatches CTRL_C_EVENT")
def test_process_alive_never_signals_the_console(monkeypatch):
    """os.kill(pid, 0) sends Ctrl+C to the console on Windows; liveness must not use it."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    original = os.kill

    def forbidden(pid, sig):
        raise AssertionError("os.kill must not be used for liveness on Windows")

    monkeypatch.setattr(os, "kill", forbidden)
    try:
        assert process_alive(child.pid) is True
    finally:
        monkeypatch.setattr(os, "kill", original)
        child.kill()
        child.wait()
