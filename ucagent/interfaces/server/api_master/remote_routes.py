"""Web Master routes for the Remote pilot page (P1).

* ``GET  /remote/``                  – the page itself
* ``GET  /api/remote/config``        – saved host/paths + parsed project.cshrc
* ``POST /api/remote/config``        – save host/paths
* ``POST /api/remote/pick-folder``   – native Windows folder dialog (server side)
* ``POST /api/remote/check``         – SSH/tcsh/python3/gsim preflight + env
* ``POST /api/remote/result``        – read + validate a remote gsim result.json
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict

from ucagent.core.remote import load_preferences, save_preferences
from ucagent.core.remote.cshrc import locate_local_project
from ucagent.core.remote.preflight import preflight
from ucagent.core.remote.result import parse_result_json, review_gsim_result
from ucagent.core.remote.run import run_gsim, run_gsim_receipt
from ucagent.core.remote.ssh import RemoteError, build_ssh_command, run_remote, tcsh_quote
from ucagent.interfaces.server.api_master.common import (
    Body,
    Depends,
    HTMLResponse,
    HTTPException,
)


def _pick_folder(initial_dir: str = "") -> str:
    """Open a native folder chooser; runs on the control plane (Windows)."""
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception as error:  # pragma: no cover - headless/CI
        raise HTTPException(501, "图形文件夹选择对话框不可用，请直接在输入框填写路径") from error
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            path = filedialog.askdirectory(initialdir=initial_dir or None, title="选择 Windows 项目目录")
        finally:
            root.destroy()
    except Exception as error:  # pragma: no cover - no desktop session
        raise HTTPException(501, f"无法打开文件夹对话框：{error}") from error
    return path or ""


def register_remote_routes(app, master, check_password) -> None:
    """Register the Remote pilot routes on the Master FastAPI app."""
    template_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

    def _project_info(windows_path: str) -> Dict[str, Any]:
        info = locate_local_project(windows_path)
        return {
            "project_root": info["project_root"],
            "digital_dir": info["digital_dir"],
            "cshrc_path": info["cshrc_path"],
            "env": info["env"],
            "aliases": info["aliases"],
            "missing_env": info["missing_env"],
        }

    @app.get("/remote/", response_class=HTMLResponse, dependencies=[Depends(check_password)])
    def remote_page():
        path = os.path.join(template_dir, "remote.html")
        with open(path, "r", encoding="utf-8") as stream:
            return HTMLResponse(content=stream.read())

    @app.get("/api/remote/config", dependencies=[Depends(check_password)])
    def remote_get_config():
        prefs = load_preferences()
        project = None
        project_error = ""
        if prefs.get("windows_path"):
            try:
                project = _project_info(prefs["windows_path"])
            except Exception as error:
                project_error = str(error)
        return {"status": "ok", "data": {"preferences": prefs, "project": project, "project_error": project_error}}

    @app.post("/api/remote/config", dependencies=[Depends(check_password)])
    def remote_set_config(body: Dict[str, Any] = Body(default_factory=dict)):
        windows_path = str(body.get("windows_path") or "").strip()
        if windows_path and not os.path.isdir(os.path.expanduser(windows_path)):
            raise HTTPException(400, f"Windows 项目目录不存在：{windows_path}")
        values = {key: body[key] for key in ("host", "windows_path", "linux_path") if key in body}
        if "load_bashrc" in body:
            values["load_bashrc"] = bool(body["load_bashrc"])
        saved = save_preferences(values)
        project = None
        project_error = ""
        if saved.get("windows_path"):
            try:
                project = _project_info(saved["windows_path"])
            except Exception as error:
                project_error = str(error)
        return {"status": "ok", "data": {"preferences": saved, "project": project, "project_error": project_error}}

    @app.post("/api/remote/pick-folder", dependencies=[Depends(check_password)])
    def remote_pick_folder(body: Dict[str, Any] = Body(default_factory=dict)):
        path = _pick_folder(str(body.get("initial") or "").strip())
        return {"status": "ok", "data": {"path": path}}

    @app.post("/api/remote/check", dependencies=[Depends(check_password)])
    def remote_check(body: Dict[str, Any] = Body(default_factory=dict)):
        prefs = load_preferences()
        host = str(body.get("host") or prefs.get("host") or "").strip()
        windows_path = str(body.get("windows_path") or prefs.get("windows_path") or "").strip()
        linux_path = str(body.get("linux_path") or prefs.get("linux_path") or "").strip()
        post = str(body.get("load_bashrc") if "load_bashrc" in body else prefs.get("load_bashrc"))
        load_bashrc = post.lower() in ("1", "true", "yes", "on") if isinstance(post, str) else bool(post)
        if body.get("save", True):
            save_preferences({"host": host, "windows_path": windows_path, "linux_path": linux_path, "load_bashrc": load_bashrc})
        timeout = float(body.get("timeout") or 30.0)
        result = preflight(
            host, windows_path, linux_path,
            connect_timeout=int(prefs.get("connect_timeout") or 15) or 15,
            timeout=timeout,
            load_bashrc=load_bashrc,
        )
        return {"status": "ok", "data": result}

    def _as_bool(value: Any) -> bool:
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)

    _SAFE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")

    @app.post("/api/remote/run", dependencies=[Depends(check_password)])
    def remote_run(body: Dict[str, Any] = Body(default_factory=dict)):
        prefs = load_preferences()
        host = str(body.get("host") or prefs.get("host") or "").strip()
        windows_path = str(body.get("windows_path") or prefs.get("windows_path") or "").strip()
        linux_path = str(body.get("linux_path") or prefs.get("linux_path") or "").strip()
        if not (host and windows_path and linux_path):
            raise HTTPException(400, "请先在 Remote 页填好 SSH/host、Windows 项目目录与 Linux 路径并保存")
        mode = str(body.get("mode") or "single").strip().lower()
        if mode not in ("single", "regression"):
            raise HTTPException(400, "mode 必须是 single 或 regression")
        test = str(body.get("test") or "").strip()
        block = str(body.get("block") or "").strip()
        regr_list = str(body.get("regr_list") or "").strip()
        group = str(body.get("group") or "default").strip() or "default"
        seed = str(body.get("seed") or "").strip()
        if mode == "single":
            if not test:
                raise HTTPException(400, "单测需要填写 test 名称（顶层不加 -b）")
            if not _SAFE_NAME.match(test):
                raise HTTPException(400, f"test 名称不合法：{test!r}")
        else:
            if not regr_list:
                raise HTTPException(400, "回归需要填写 dv/regr 下的回归列表文件名")
            if not _SAFE_NAME.match(regr_list):
                raise HTTPException(400, f"回归列表文件名不合法：{regr_list!r}")
            if not _SAFE_NAME.match(group):
                raise HTTPException(400, f"group 名称不合法：{group!r}")
        if block and not _SAFE_NAME.match(block):
            raise HTTPException(400, f"block 名称不合法：{block!r}")
        if seed and not re.fullmatch(r"[0-9]+", seed):
            raise HTTPException(400, "seed 必须是非负整数")
        try:
            timeout = float(body.get("timeout") or 1200.0)
        except (TypeError, ValueError):
            timeout = 1200.0
        timeout = min(max(timeout, 10.0), 7200.0)
        load_bashrc = _as_bool(body.get("load_bashrc")) if "load_bashrc" in body else _as_bool(prefs.get("load_bashrc"))
        receipt_name = str(body.get("receipt_name") or "").strip()
        output_dir = str(body.get("output_dir") or "ai-docs").strip() or "ai-docs"
        try:
            if receipt_name:
                # uvmonvm receipt semantics: archive into {OUT}/receipts/<receipt_name>/ (same-name overwrite).
                result = run_gsim_receipt(
                    host, windows_path, linux_path, mode=mode, test=test, seed=seed,
                    wave=_as_bool(body.get("wave")), clean=_as_bool(body.get("clean")), block=block,
                    regr_list=regr_list, group=group, cov=_as_bool(body.get("cov")),
                    load_bashrc=load_bashrc, timeout=timeout,
                    connect_timeout=int(prefs.get("connect_timeout") or 15) or 15,
                    receipt_name=receipt_name, output_dir=output_dir, save=True,
                )
            else:
                result = run_gsim(
                    host, windows_path, linux_path, mode=mode, test=test, seed=seed,
                    wave=_as_bool(body.get("wave")), clean=_as_bool(body.get("clean")), block=block,
                    regr_list=regr_list, group=group, cov=_as_bool(body.get("cov")),
                    load_bashrc=load_bashrc, timeout=timeout,
                    connect_timeout=int(prefs.get("connect_timeout") or 15) or 15,
                )
        except (FileNotFoundError, OSError, ValueError) as error:
            raise HTTPException(400, str(error)) from error
        return {"status": "ok", "data": result}

    @app.post("/api/remote/result", dependencies=[Depends(check_password)])
    def remote_read_result(body: Dict[str, Any] = Body(default_factory=dict)):
        prefs = load_preferences()
        host = str(body.get("host") or prefs.get("host") or "").strip()
        path = str(body.get("path") or "").strip()
        if not host:
            raise HTTPException(400, "host 不能为空")
        load_bashrc = _as_bool(body["load_bashrc"]) if "load_bashrc" in body else _as_bool(prefs.get("load_bashrc"))
        config = {
            "host": host,
            "connect_timeout": int(prefs.get("connect_timeout") or 15) or 15,
            "load_bashrc": load_bashrc,
        }
        if not path:
            # Empty path: find the newest result.json under the project's SIM_ROOT on the VM.
            linux = str(prefs.get("linux_path") or "").strip().rstrip("/")
            digital = linux if linux.endswith("/digital") else (linux + "/digital" if linux else "")
            if not digital:
                raise HTTPException(400, "请填写 result.json 路径（或先在 Remote 页保存 Linux 路径以自动查找最新结果）")
            script = (
                f"cd {tcsh_quote(digital)} && source project.cshrc && "
                'find "$SIM_ROOT" -maxdepth 3 -name result.json -printf "%T@ %p\\n" | sort -nr | head -1'
            )
            try:
                found = run_remote(config, script, timeout=30.0)
            except RemoteError as error:
                raise HTTPException(502, str(error)) from error
            if found.exit_code != 0 or found.timed_out:
                raise HTTPException(400, f"自动查找 result.json 失败：{found.stderr.strip() or found.stdout.strip() or 'ssh error'}")
            candidate = ""
            for line in found.stdout.splitlines():
                parts = line.strip().split(" ", 1)
                if len(parts) == 2 and parts[1].rstrip().endswith("result.json"):
                    candidate = parts[1].strip()
            if not candidate:
                raise HTTPException(404, "SIM_ROOT 下没有找到 result.json（先在 VM 上跑一次 gsim）")
            path = candidate
        try:
            executed = run_remote(config, f"cat {tcsh_quote(path)}", timeout=30.0)
        except RemoteError as error:
            raise HTTPException(502, str(error)) from error
        if executed.exit_code != 0 or executed.timed_out:
            raise HTTPException(400, f"读取失败：{executed.stderr.strip() or executed.stdout.strip() or 'ssh error'}")
        try:
            obj = parse_result_json(executed.stdout)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return {"status": "ok", "data": {"path": path, "auto_found": not bool(str(body.get("path") or "").strip()), "review": review_gsim_result(obj)}}