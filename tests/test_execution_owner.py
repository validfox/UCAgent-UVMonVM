"""Owner-file liveness checks: a stale PID must read as a finished execution, never break discovery."""

import json

from ucagent.runtime import executions
from ucagent.runtime.executions import execution_owner, workspace_key


def _owner_file(tmp_path, monkeypatch, pid):
    workspace = tmp_path / "task-1@mcuplus@uvmonvm@uvm-ut"
    workspace.mkdir()
    storage = tmp_path / "storage"
    monkeypatch.setattr(executions, "execution_storage", lambda: storage)
    directory = storage / workspace_key(workspace)
    directory.mkdir(parents=True)
    data = {"workspace": str(workspace.resolve()), "client_id": "c" * 32, "role": "single",
            "task_id": "task-1", "pid": pid, "port": 1234, "password": "x"}
    (directory / "owner.json").write_text(json.dumps(data), encoding="utf-8")
    return workspace, data


def test_windows_stale_pid_error_reads_as_not_running(tmp_path, monkeypatch):
    """Windows raises a plain OSError (WinError 87) for a missing PID instead of ProcessLookupError."""
    workspace, data = _owner_file(tmp_path, monkeypatch, pid=4321)

    def kill(pid, sig):
        raise OSError(22, "The parameter is incorrect", None, 87)

    monkeypatch.setattr(executions.os, "kill", kill)
    owner = execution_owner(workspace)
    assert owner == {"workspace": data["workspace"], "client_id": data["client_id"], "role": "single"}


def test_process_lookup_error_reads_as_not_running(tmp_path, monkeypatch):
    workspace, data = _owner_file(tmp_path, monkeypatch, pid=4321)

    def kill(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(executions.os, "kill", kill)
    assert execution_owner(workspace) == {
        "workspace": data["workspace"], "client_id": data["client_id"], "role": "single"}


def test_access_denied_and_live_pid_keep_the_owner_alive(tmp_path, monkeypatch):
    workspace, data = _owner_file(tmp_path, monkeypatch, pid=4321)
    monkeypatch.setattr(executions.os, "kill", lambda pid, sig: None)
    assert execution_owner(workspace) == data

    def denied(pid, sig):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(executions.os, "kill", denied)
    assert execution_owner(workspace) == data
