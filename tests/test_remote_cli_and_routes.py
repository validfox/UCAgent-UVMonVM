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