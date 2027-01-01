"""Web settings page: model/API configuration saved into the user-level setting.yaml."""

from __future__ import annotations

import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ucagent.interfaces.server.api_master import settings_routes


def _make_client(tmp_path, monkeypatch):
    target = tmp_path / "ucagent_home" / "setting.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings_routes, "_user_setting_path", lambda: target)
    for key in ("OPENAI_MODEL", "OPENAI_API_BASE", "OPENAI_API_KEY", "OPENAI_API_MODE"):
        monkeypatch.delenv(key, raising=False)
    app = FastAPI()
    settings_routes.register_settings_routes(app, None, lambda: None)
    return TestClient(app), target


def test_settings_page_and_defaults(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path, monkeypatch)
    page = client.get("/settings/")
    assert page.status_code == 200 and "模型" in page.text and "backend" in page.text
    # page chrome (shared theme/script must be loaded, save button present; no stale JS id typo)
    assert "/static/share/ucagent-shell.js" in page.text and "UCAgentShell.init" in page.text
    assert 'id="saveBtn"' in page.text and "cleanKey" not in page.text
    config = client.get("/api/settings/model")
    assert config.status_code == 200
    data = config.json()["data"]
    # usable defaults (local Ollama Qwen) are shown when nothing is saved yet
    assert data["backend"] == "langchain" and data["api_mode"] == "chat_completions"
    assert data["model_name"] == "qwen3:8b" and data["api_base"] == "http://127.0.0.1:11434/v1"
    assert data["configured"]["backend"] is False and data["configured"]["model_name"] is False
    assert data["defaults"]["model_name"] == "qwen3:8b"
    assert data["api_key_set"] is False and data["api_key_masked"] == ""
    assert "langchain" in data["backends"] and "chat_completions" in data["api_modes"]


def test_save_model_settings_writes_user_yaml_and_masks_key(tmp_path, monkeypatch):
    client, target = _make_client(tmp_path, monkeypatch)
    target.write_text("lang: zh\ncommon:\n  agent:\n    recursion_limit: 123\n", encoding="utf-8")
    response = client.post("/api/settings/model", json={
        "backend": "langchain", "model_name": "qwen3:8b", "api_base": "http://127.0.0.1:11434/v1",
        "api_key": "sk-secret-1234567890", "api_mode": "chat_completions", "reasoning_effort": "",
    })
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["backend"] == "langchain" and data["model_name"] == "qwen3:8b"
    assert data["api_base"] == "http://127.0.0.1:11434/v1" and data["api_mode"] == "chat_completions"
    assert data["api_key_set"] is True and data["api_key_masked"] != "sk-secret-1234567890"
    assert "sk-secret-1234567890" not in response.text
    saved = yaml.safe_load(target.read_text(encoding="utf-8"))
    agent = saved["common"]["agent"]
    assert saved["lang"] == "zh" and agent["recursion_limit"] == 123          # unrelated keys preserved
    assert agent["backend"]["key_name"] == "langchain"
    assert agent["openai"]["model_name"] == "qwen3:8b"
    assert agent["openai"]["openai_api_base"] == "http://127.0.0.1:11434/v1"
    assert agent["openai"]["openai_api_key"] == "sk-secret-1234567890"
    assert agent["openai"]["api_mode"] == "chat_completions"
    assert agent["openai"]["reasoning_effort"] == ""


def test_empty_api_key_keeps_saved_key_and_clear_flag_removes_it(tmp_path, monkeypatch):
    client, target = _make_client(tmp_path, monkeypatch)
    client.post("/api/settings/model", json={
        "backend": "langchain", "model_name": "m", "api_base": "http://h/v1", "api_key": "abc123456", "api_mode": "auto"})
    client.post("/api/settings/model", json={
        "backend": "langchain", "model_name": "m2", "api_base": "http://h/v1", "api_key": "", "api_mode": "auto"})
    saved = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert saved["common"]["agent"]["openai"]["openai_api_key"] == "abc123456"
    client.post("/api/settings/model", json={
        "backend": "langchain", "model_name": "m2", "api_base": "http://h/v1", "api_mode": "auto", "clear_api_key": True})
    saved = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert saved["common"]["agent"]["openai"]["openai_api_key"] == ""
    state = client.get("/api/settings/model").json()["data"]
    assert state["api_key_set"] is False


def test_invalid_backend_or_api_mode_is_rejected(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path, monkeypatch)
    bad_backend = client.post("/api/settings/model", json={"backend": "nope", "model_name": "m"})
    assert bad_backend.status_code == 400 and "backend must be one of" in bad_backend.json()["detail"]
    bad_mode = client.post("/api/settings/model", json={"backend": "langchain", "api_mode": "bogus"})
    assert bad_mode.status_code == 400 and "api_mode must be one of" in bad_mode.json()["detail"]


def test_disable_default_stop_checkbox_round_trip(tmp_path, monkeypatch):
    """The settings page can opt out of the framework default stop '.' for non-loopback endpoints."""
    client, target = _make_client(tmp_path, monkeypatch)
    saved = client.post("/api/settings/model", json={
        "backend": "langchain", "model_name": "qwen3-8b-32k", "api_base": "http://192.168.1.9:11434/v1",
        "api_mode": "chat_completions", "disable_default_stop": True}).json()["data"]
    assert saved["disable_default_stop"] is True and saved["local_endpoint"] is False
    assert yaml.safe_load(target.read_text(encoding="utf-8"))["common"]["agent"]["openai"]["model_kwargs"] == {
        "stop": "@delete"}

    saved = client.post("/api/settings/model", json={
        "backend": "langchain", "model_name": "qwen3-8b-32k", "api_base": "http://192.168.1.9:11434/v1",
        "api_mode": "chat_completions", "disable_default_stop": False}).json()["data"]
    assert saved["disable_default_stop"] is False
    assert "model_kwargs" not in yaml.safe_load(target.read_text(encoding="utf-8"))["common"]["agent"]["openai"]


def test_local_endpoint_reported_for_loopback_base(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path, monkeypatch)
    data = client.get("/api/settings/model").json()["data"]
    assert data["local_endpoint"] is True and data["disable_default_stop"] is False
    client.post("/api/settings/model", json={
        "backend": "langchain", "model_name": "m", "api_base": "https://api.example.com/v1", "api_mode": "auto"})
    assert client.get("/api/settings/model").json()["data"]["local_endpoint"] is False


def test_env_override_flags_reported(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path, monkeypatch)
    monkeypatch.setenv("OPENAI_MODEL", "qwen3:8b")
    data = client.get("/api/settings/model").json()["data"]
    assert data["env_override"]["OPENAI_MODEL"] is True
    assert data["env_override"]["OPENAI_API_KEY"] is False