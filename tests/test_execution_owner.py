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


def test_dead_pid_reads_as_not_running(tmp_path, monkeypatch):
    """A finished process keeps only its identity fields; liveness goes through process_alive."""
    workspace, data = _owner_file(tmp_path, monkeypatch, pid=4321)
    monkeypatch.setattr(executions, "process_alive", lambda pid: False)
    assert execution_owner(workspace) == {
        "workspace": data["workspace"], "client_id": data["client_id"], "role": "single"}


def test_live_pid_keeps_the_owner_alive(tmp_path, monkeypatch):
    workspace, data = _owner_file(tmp_path, monkeypatch, pid=4321)
    monkeypatch.setattr(executions, "process_alive", lambda pid: True)
    assert execution_owner(workspace) == data
