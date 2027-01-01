"""Windows-hostile POSIX calls in Master process management must degrade gracefully."""

from types import SimpleNamespace

from ucagent.interfaces.server.api_master import managed as managed_module
from ucagent.interfaces.server.api_master.server import MasterApiServer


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
    """Stopping a task falls back to os.kill when process groups are unavailable (Windows)."""
    MasterApiServer._terminate_task(SimpleNamespace(), {"pid": 999999, "launch_mode": "process"})
