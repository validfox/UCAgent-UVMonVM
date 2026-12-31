"""UvmRun tool tests: argument validation, remote config resolution, receipt archiving (mocked SSH run)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from helpers import REGRESSION_RESULT, SIM_RESULT, build_valid_workspace
from uvmonvm.tools import UvmRun


def _install_fake_remote(monkeypatch, prefs, *, ok=True, seen=None, workspace=None):
    """Patch remote_load_preferences / remote_run_gsim_receipt in the uvm_run module."""
    calls = seen if seen is not None else []

    def fake(host, windows_path, linux_path, *, receipt_name="", output_dir="ai-docs", save=True, **kwargs):
        from ucagent.core.remote.run import clear_receipt_files
        name = (receipt_name or "").strip() or ("smoke" if kwargs.get("mode") == "single" else "case_run")
        if save and workspace is not None:
            archive = Path(workspace) / output_dir / "receipts" / name
            archive.mkdir(parents=True, exist_ok=True)
            clear_receipt_files(archive)
        else:
            import tempfile
            archive = Path(tempfile.mkdtemp(prefix="uvmonvm_run_fake_"))
        receipt_rel = ""
        if ok:
            source = REGRESSION_RESULT if kwargs.get("mode") == "regression" else SIM_RESULT
            shutil.copyfile(source, archive / "result.json")
            (archive / "receipt.json").write_text(json.dumps({
                "run_id": "20261231_140000_fake", "mode": kwargs.get("mode"), "input_fingerprint": "fp",
            }), encoding="utf-8")
            if save and workspace is not None:
                receipt_rel = (archive / "receipt.json").relative_to(Path(workspace)).as_posix()
        calls.append({"host": host, "windows_path": windows_path, "linux_path": linux_path,
                      "receipt_name": name, "output_dir": output_dir, "save": save, **kwargs})
        return {
            "ok": ok, "run_id": "20261231_140000_fake", "args": ["-t", str(kwargs.get("test") or "")],
            "exit_code": 0 if ok else 1, "timed_out": False, "duration_s": 1.5,
            "review": {"ok": ok, "issues": [] if ok else ["no valid result.json produced by this run"],
                       "warnings": [], "summary": {}},
            "stdout_tail": "GSIM_RESULT_JSON=/home/felix/sim/mcuplus/hello_world/result.json",
            "receipt_name": name, "receipt_dir": str(archive), "receipt_rel_path": receipt_rel,
        }

    monkeypatch.setattr("uvmonvm.tools.uvm_run.remote_run_gsim_receipt", fake)
    monkeypatch.setattr("uvmonvm.tools.uvm_run.remote_load_preferences", lambda: dict(prefs))
    return calls


PREFS = {"host": "felix@192.168.49.128", "windows_path": "", "linux_path": "/home/felix/projects/mcuplus",
         "load_bashrc": False}


def test_uvm_run_requires_configured_remote_host(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    _install_fake_remote(monkeypatch, {"host": "", "windows_path": "", "linux_path": ""}, workspace=workspace)
    out = tool._run(mode="single", test="hello_world")
    assert out["ok"] is False
    assert out["error_code"] == "REMOTE_NOT_CONFIGURED"
    assert "/remote/" in out["next_action"]


@pytest.mark.parametrize("kwargs, fragment", [
    ({"mode": "single", "test": ""}, "test is required"),
    ({"mode": "regression", "regr_list": ""}, "regr_list is required"),
    ({"mode": "single", "test": "-t bad"}, "must not start with '-'"),
    ({"mode": "single", "test": "hello_world", "group": "-g"}, "must not start with '-'"),
    ({"mode": "single", "test": "hello_world", "receipt_name": "not_a_receipt"}, "receipt_name must be one of"),
])
def test_uvm_run_validates_arguments(tmp_path, monkeypatch, kwargs, fragment):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    _install_fake_remote(monkeypatch, PREFS, workspace=workspace)
    out = tool._run(**kwargs)
    assert out["ok"] is False
    assert out["error_code"] == "INVALID_ARGUMENTS"
    assert fragment in out["error"]


def test_uvm_run_single_archives_smoke_receipt(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    calls = _install_fake_remote(monkeypatch, PREFS, workspace=workspace)
    out = tool._run(mode="single", test="hello_world", wave=True, clean=True)
    assert out["ok"] is True, out
    assert out["receipt"] == "ai-docs/receipts/smoke/receipt.json"
    assert (workspace / "ai-docs/receipts/smoke/result.json").is_file()
    assert (workspace / "ai-docs/receipts/smoke/receipt.json").is_file()
    assert out["result_review"]["ok"] is True
    assert out["result_review"]["summary"]["kind"] == "sim"
    assert calls[0]["host"] == "felix@192.168.49.128"
    assert calls[0]["linux_path"] == "/home/felix/projects/mcuplus"
    assert calls[0]["windows_path"] == str(workspace)
    assert calls[0]["wave"] is True and calls[0]["clean"] is True
    assert calls[0]["receipt_name"] == "smoke" and calls[0]["output_dir"] == "ai-docs" and calls[0]["save"] is True


def test_uvm_run_regression_archives_case_run_receipt(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    calls = _install_fake_remote(monkeypatch, PREFS, workspace=workspace)
    out = tool._run(mode="regression", regr_list="ai.lst", group="A", cov=True, receipt_name="case_run")
    assert out["ok"] is True, out
    assert out["receipt"] == "ai-docs/receipts/case_run/receipt.json"
    assert out["result_review"]["summary"]["kind"] == "regression"
    assert calls[0]["cov"] is True and calls[0]["regr_list"] == "ai.lst" and calls[0]["group"] == "A"


def test_uvm_run_default_linux_path_uses_host_user_and_prj_name(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    calls = _install_fake_remote(monkeypatch, {"host": "felix@192.168.49.128", "windows_path": "", "linux_path": ""}, workspace=workspace)
    out = tool._run(mode="single", test="hello_world")
    assert out["ok"] is True, out
    assert calls[0]["linux_path"] == "/home/felix/projects/mcuplus"  # PRJ_NAME from project.cshrc


def test_uvm_run_without_save_leaves_no_receipt_folder(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    before = (workspace / "ai-docs/receipts/compile/receipt.json").read_text(encoding="utf-8")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    _install_fake_remote(monkeypatch, PREFS, workspace=workspace)
    out = tool._run(mode="single", test="hello_world", receipt_name="compile", save=False)
    assert out["ok"] is True
    assert out["receipt"] == ""
    assert (workspace / "ai-docs/receipts/compile/receipt.json").read_text(encoding="utf-8") == before


def test_uvm_run_reports_remote_failure(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    _install_fake_remote(monkeypatch, PREFS, ok=False, workspace=workspace)
    out = tool._run(mode="single", test="hello_world")
    assert out["ok"] is False
    assert out["error_code"] == "REMOTE_RUN_FAILED"
    assert "no valid result.json" in out["error"]
    # same-name overwrite: the previous receipt must not survive a failed rerun
    assert not (workspace / "ai-docs/receipts/smoke/result.json").exists()


def test_uvm_run_uses_configured_windows_path_when_present(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    calls = _install_fake_remote(monkeypatch, {**PREFS, "windows_path": r"C:\Users\wufei\Documents\ai-rules-0\projects\mcuplus"}, workspace=workspace)
    out = tool._run(mode="single", test="hello_world")
    assert out["ok"] is True
    assert calls[0]["windows_path"] == r"C:\Users\wufei\Documents\ai-rules-0\projects\mcuplus"