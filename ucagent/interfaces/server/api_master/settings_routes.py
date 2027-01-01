"""Web Master routes for model/API settings (user-level ``~/.ucagent/setting.yaml``).

* ``GET  /settings/``            – the settings page
* ``GET  /api/settings/model``   – current model config (api_key masked)
* ``POST /api/settings/model``   – save backend/model/API fields (api_key never echoed back)
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import yaml

from ucagent.interfaces.server.api_master.common import (
    Body,
    Depends,
    HTMLResponse,
    HTTPException,
)

MODEL_BACKENDS = ("langchain", "opencode", "claude", "copilot", "qwen", "kilo", "codex", "blank")
API_MODES = ("auto", "responses", "chat_completions")


def _user_setting_path() -> Path:
    """User-level UCAgent settings file (``~/.ucagent/setting.yaml``)."""
    return Path.home() / ".ucagent" / "setting.yaml"


def _mask_secret(value: str) -> str:
    """Show only a small prefix/suffix of the API key; never return the raw value."""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 4:
        return "*" * len(text)
    return text[:2] + "*" * max(1, len(text) - 6) + text[-4:]


def _read_yaml(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_yaml(path: Path, data: Dict[str, Any]) -> None:
    """Atomically write the user setting YAML (comments in the file are not preserved)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    fd, tmp = tempfile.mkstemp(prefix=".setting-", suffix=".yaml", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _section(data: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    node: Dict[str, Any] = data
    for key in keys:
        nxt = node.get(key)
        if not isinstance(nxt, dict):
            nxt = {}
            node[key] = nxt
        node = nxt
    return node


def _model_state() -> Dict[str, Any]:
    path = _user_setting_path()
    data = _read_yaml(path)
    agent = _section(data, "common", "agent")
    backend = agent.get("backend") if isinstance(agent.get("backend"), dict) else {}
    openai_cfg = agent.get("openai") if isinstance(agent.get("openai"), dict) else {}
    api_key = str(openai_cfg.get("openai_api_key") or "")
    env_keys = ("OPENAI_MODEL", "OPENAI_API_BASE", "OPENAI_API_KEY", "OPENAI_API_MODE")
    return {
        "path": str(path),
        "backend": str(backend.get("key_name") or "opencode"),
        "model_type": str(agent.get("model_type") or "openai"),
        "model_name": str(openai_cfg.get("model_name") or ""),
        "api_base": str(openai_cfg.get("openai_api_base") or ""),
        "api_mode": str(openai_cfg.get("api_mode") or "auto"),
        "reasoning_effort": str(openai_cfg.get("reasoning_effort") or ""),
        "api_key_set": bool(api_key),
        "api_key_masked": _mask_secret(api_key),
        "env_override": {key: bool(os.environ.get(key)) for key in env_keys},
        "backends": list(MODEL_BACKENDS),
        "api_modes": list(API_MODES),
    }


def register_settings_routes(app, master, check_password) -> None:
    """Register the model/API settings page and its JSON API on the Master app."""
    template_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

    @app.get("/settings/", response_class=HTMLResponse, dependencies=[Depends(check_password)])
    def settings_page():
        """Serve the model/API settings page."""
        path = os.path.join(template_dir, "settings.html")
        with open(path, "r", encoding="utf-8") as stream:
            return HTMLResponse(content=stream.read())

    @app.get("/api/settings/model", dependencies=[Depends(check_password)])
    def settings_get_model():
        """Return the saved model configuration (API key masked)."""
        return {"status": "ok", "data": _model_state()}

    @app.post("/api/settings/model", dependencies=[Depends(check_password)])
    def settings_set_model(body: Dict[str, Any] = Body(default_factory=dict)):
        """Persist backend/model/API settings into the user-level setting.yaml."""
        path = _user_setting_path()
        data = _read_yaml(path)
        agent = _section(data, "common", "agent")

        backend = str(body.get("backend") or agent.get("backend", {}).get("key_name") or "opencode").strip()
        if backend not in MODEL_BACKENDS:
            raise HTTPException(400, f"backend must be one of {list(MODEL_BACKENDS)}")
        api_mode = str(body.get("api_mode") or "auto").strip()
        if api_mode not in API_MODES:
            raise HTTPException(400, f"api_mode must be one of {list(API_MODES)}")

        backend_section = _section(agent, "backend")
        backend_section["key_name"] = backend
        agent["model_type"] = "openai"
        openai_cfg = _section(agent, "openai")
        openai_cfg["model_name"] = str(body.get("model_name") or "").strip()
        openai_cfg["openai_api_base"] = str(body.get("api_base") or "").strip()
        openai_cfg["api_mode"] = api_mode
        if "reasoning_effort" in body:
            openai_cfg["reasoning_effort"] = str(body.get("reasoning_effort") or "").strip()
        api_key = body.get("api_key")
        if body.get("clear_api_key"):
            openai_cfg["openai_api_key"] = ""
        elif api_key not in (None, ""):
            openai_cfg["openai_api_key"] = str(api_key).strip()
        _write_yaml(path, data)
        return {"status": "ok", "data": _model_state()}