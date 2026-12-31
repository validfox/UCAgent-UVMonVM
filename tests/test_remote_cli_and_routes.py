"""Remote pilot CLI parsing and Web Master route registration tests."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.server.api_master import remote_routes


def test_remote_check_arguments_parse():
    args = get_args(["remote", "check", "--host", "felix@192.168.49.128",
                     "--windows-path", "C:/p/demo", "--linux-path", "/home/nemo/projects/demo",
                     "--timeout", "12", "--save", "--json"])
    assert args.subcommand == "remote"
    assert args.remote_command == "check"
    assert args.host == "felix@192.168.49.128"
    assert args.linux_path == "/home/nemo/projects/demo"
    assert args.timeout == 12 and args.save and args.json


def test_remote_routes_serve_page_and_saved_config(monkeypatch):
    monkeypatch.setattr(remote_routes, "load_preferences", lambda: {
        "host": "felix@192.168.49.128", "shell": "tcsh", "connect_timeout": 15,
        "windows_path": "", "linux_path": "",
    })
    app = FastAPI()
    remote_routes.register_remote_routes(app, None, lambda: None)
    client = TestClient(app)
    page = client.get("/remote/")
    assert page.status_code == 200 and "Remote" in page.text
    config = client.get("/api/remote/config")
    assert config.status_code == 200
    assert config.json()["data"]["preferences"]["shell"] == "tcsh"
    assert config.json()["data"]["project"] is None


def test_pick_folder_endpoint_reports_dialog_errors(monkeypatch):
    monkeypatch.setattr(remote_routes, "_pick_folder", lambda initial="": (_ for _ in ()).throw(
        remote_routes.HTTPException(501, "no dialog")))

    app = FastAPI()
    remote_routes.register_remote_routes(app, None, lambda: None)
    client = TestClient(app)
    response = client.post("/api/remote/pick-folder", json={})
    assert response.status_code == 501

def test_remote_run_api_arguments_parse():
    args = get_args(["remote", "run", "--mode", "regression", "--regr-list", "ai.lst", "--group", "A",
                     "--cov", "--receipt-name", "case_run", "--output-dir", "ai-docs", "--json"])
    assert args.remote_command == "run"
    assert args.mode == "regression" and args.regr_list == "ai.lst" and args.group == "A"
    assert args.cov is True and args.receipt_name == "case_run" and args.json is True


def test_remote_run_endpoint_uses_receipt_semantics_with_receipt_name(monkeypatch):
    prefs = {"host": "felix@h", "shell": "tcsh", "connect_timeout": 15,
             "windows_path": "C:/p/demo", "linux_path": "/home/felix/projects/demo"}
    seen = {}

    def fake_receipt(host, windows_path, linux_path, **kwargs):
        seen.update(kwargs, host=host)
        return {"ok": True, "run_id": "r1", "receipt_name": kwargs.get("receipt_name"),
                "receipt_rel_path": "ai-docs/receipts/smoke/receipt.json"}

    monkeypatch.setattr(remote_routes, "load_preferences", lambda: dict(prefs))
    monkeypatch.setattr(remote_routes, "run_gsim_receipt", fake_receipt)
    monkeypatch.setattr(remote_routes, "run_gsim", lambda *a, **k: (_ for _ in ()).throw(AssertionError("plain run")))
    app = FastAPI()
    remote_routes.register_remote_routes(app, None, lambda: None)
    client = TestClient(app)
    response = client.post("/api/remote/run", json={"mode": "single", "test": "hello_world", "receipt_name": "smoke"})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["receipt_name"] == "smoke"
    assert seen["receipt_name"] == "smoke" and seen["output_dir"] == "ai-docs" and seen["save"] is True


def test_remote_run_endpoint_keeps_plain_run_gsim_without_receipt_name(monkeypatch):
    prefs = {"host": "felix@h", "shell": "tcsh", "connect_timeout": 15,
             "windows_path": "C:/p/demo", "linux_path": "/home/felix/projects/demo"}
    monkeypatch.setattr(remote_routes, "load_preferences", lambda: dict(prefs))
    monkeypatch.setattr(remote_routes, "run_gsim_receipt", lambda *a, **k: (_ for _ in ()).throw(AssertionError("receipt")))
    monkeypatch.setattr(remote_routes, "run_gsim", lambda *a, **k: {"ok": True, "run_id": "r2"})
    app = FastAPI()
    remote_routes.register_remote_routes(app, None, lambda: None)
    client = TestClient(app)
    response = client.post("/api/remote/run", json={"mode": "single", "test": "hello_world"})
    assert response.status_code == 200
    assert response.json()["data"]["run_id"] == "r2"


def test_remote_run_cli_calls_shared_receipt_helper(monkeypatch, capsys):
    from ucagent.interfaces.cli import remote as cli_remote
    monkeypatch.setattr(cli_remote, "load_preferences", lambda: {
        "host": "felix@h", "windows_path": "C:/p/demo", "linux_path": "/home/felix/projects/demo"})
    seen = {}

    def fake(host, windows_path, linux_path, **kwargs):
        seen.update(kwargs)
        return {"ok": True, "run_id": "r1", "mode": "single", "args": ["-t", "hello_world"],
                "receipt_name": "smoke", "receipt_rel_path": "ai-docs/receipts/smoke/receipt.json",
                "review": {"ok": True, "summary": {"kind": "sim", "status": "pass"}}}

    monkeypatch.setattr(cli_remote, "run_gsim_receipt", fake)
    args = get_args(["remote", "run", "--test", "hello_world"])
    rc = cli_remote.remote_main(args)
    out = capsys.readouterr().out
    assert rc == 0 and seen["test"] == "hello_world" and seen["mode"] == "single"
    assert "receipt: smoke -> ai-docs/receipts/smoke/receipt.json" in out
