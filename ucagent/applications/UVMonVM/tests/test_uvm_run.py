"""UvmRun tool tests: argument validation, remote config resolution, receipt archiving (mocked SSH run)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from helpers import REGRESSION_RESULT, SIM_RESULT, build_valid_workspace
from uvmonvm.tools import UvmResult, UvmRun


def _install_fake_remote(monkeypatch, prefs, *, ok=True, seen=None, workspace=None):
    """Patch remote_load_preferences / remote_run_gsim_receipt in the uvm_run module."""
    calls = seen if seen is not None else []

    def fake(host, windows_path, linux_path, *, receipt_name="", output_dir="ai-docs", save=True, **kwargs):
        from ucagent.core.remote.run import retire_receipt_files
        name = (receipt_name or "").strip() or ("smoke" if kwargs.get("mode") == "single" else "case_run")
        previous = ""
        if save and workspace is not None:
            archive = Path(workspace) / output_dir / "receipts" / name
            archive.mkdir(parents=True, exist_ok=True)
            retire_receipt_files(archive)  # same pre-run retirement as run_gsim_receipt
            retired = archive / ".previous"
            if retired.is_dir() and any(retired.iterdir()):
                previous = retired.relative_to(Path(workspace)).as_posix()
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
            "previous_receipt_dir": previous,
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
    # same-name overwrite: the previous receipt must not survive a failed rerun as a stale receipt
    assert not (workspace / "ai-docs/receipts/smoke/result.json").exists()


def test_uvm_run_unknown_block_rejected_without_remote_call(tmp_path, monkeypatch):
    """A missing block directory fails gsim in seconds with no clue; reject it before the run."""
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    calls = _install_fake_remote(monkeypatch, PREFS, ok=True, workspace=workspace)
    out = tool._run(mode="single", test="hello_world", block="mcuplus_uart_uvc")
    assert out["ok"] is False and out["error_code"] == "UNKNOWN_BLOCK", out
    assert "mcuplus_uart_uvc" in out["error"] and "block" in out["next_action"]
    assert calls == []  # no remote run was attempted


def test_uvm_run_failure_diff_and_identical_retry_guard(tmp_path, monkeypatch):
    """Failure returns the diff vs the last success; an identical rerun is rejected with guidance."""
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    flags = {"ok": True}
    seen = []

    def fake(host, windows_path, linux_path, *, receipt_name="", output_dir="ai-docs", save=True, **kwargs):
        seen.append(dict(kwargs))
        name = (receipt_name or "").strip() or "smoke"
        archive = Path(workspace) / output_dir / "receipts" / name
        archive.mkdir(parents=True, exist_ok=True)
        from ucagent.core.remote.run import retire_receipt_files
        retire_receipt_files(archive)
        previous = ""
        retired = archive / ".previous"
        if retired.is_dir() and any(retired.iterdir()):
            previous = retired.relative_to(workspace).as_posix()
        if flags["ok"]:
            shutil.copyfile(SIM_RESULT, archive / "result.json")
        else:
            (archive / "failed_run.json").write_text(json.dumps({
                "run_id": "fake", "exit_code": 1, "args": ["-t", kwargs.get("test") or ""],
            }), encoding="utf-8")
        return {"ok": flags["ok"], "run_id": "fake", "args": ["-t", kwargs.get("test") or ""],
                "exit_code": 0 if flags["ok"] else 1, "timed_out": False, "duration_s": 1.0,
                "review": {"ok": flags["ok"], "issues": [] if flags["ok"] else ["no valid result.json produced by this run"],
                           "warnings": [], "summary": {}},
                "stdout_tail": "out", "receipt_name": name, "receipt_dir": str(archive),
                "receipt_rel_path": "", "previous_receipt_dir": previous}

    monkeypatch.setattr("uvmonvm.tools.uvm_run.remote_run_gsim_receipt", fake)
    monkeypatch.setattr("uvmonvm.tools.uvm_run.remote_load_preferences", lambda: dict(PREFS))

    first = tool._run(mode="single", test="hello_world", receipt_name="compile")
    assert first["ok"] is True, first

    flags["ok"] = False  # deterministic failure with one drifted parameter
    second = tool._run(mode="single", test="hello_world", receipt_name="compile", wave=True)
    assert second["ok"] is False
    assert second["changed_since_last_success"] == {"wave": [False, True]}
    assert second["previous_receipt_dir"] == "ai-docs/receipts/compile/.previous"
    assert ".previous" in second["next_action"]
    # the successful receipt is preserved as evidence
    assert (workspace / "ai-docs/receipts/compile/.previous/result.json").is_file()
    assert (workspace / "ai-docs/receipts/compile/failed_run.json").is_file()

    third = tool._run(mode="single", test="hello_world", receipt_name="compile", wave=True)
    assert third["ok"] is False and third["error_code"] == "IDENTICAL_FAILED_RETRY", third
    assert third["changed_since_last_success"] == {"wave": [False, True]}
    assert len(seen) == 2  # the identical retry never reached the remote

    flags["ok"] = True
    fourth = tool._run(mode="single", test="hello_world", receipt_name="compile")  # reverted wave
    assert fourth["ok"] is True, fourth


def test_uvm_result_show_works_through_workspace_link(tmp_path):
    """Adopt-mode {OUT} is a junction/symlink: receipt paths must not be resolved through it.

    Regression for the PATH_OUTSIDE_WORKSPACE bug that left task-6 unable to see a passing receipt.
    """
    real = tmp_path / "real_project_ai_docs"
    (real / "receipts" / "compile").mkdir(parents=True)
    shutil.copyfile(SIM_RESULT, real / "receipts" / "compile" / "result.json")
    workspace = tmp_path / "ws"
    (workspace / "digital" / "dv").mkdir(parents=True)
    link = workspace / "ai-docs"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)],
                       check=True, capture_output=True)
    else:
        os.symlink(real, link)

    tool = UvmResult(workspace=str(workspace), output_dir="ai-docs")
    out = tool._run(action="show", receipt="ai-docs/receipts/compile/result.json")
    assert out["ok"] is True, out
    assert out["summary"]["status"] == "pass"
    listed = tool._run(action="list")
    assert listed["ok"] is True and listed["receipts"], listed
    for bad in ("../outside/result.json", "C:/nope/result.json" if os.name == "nt" else "/nope/result.json"):
        rejected = tool._run(action="show", receipt=bad)
        assert rejected["ok"] is False and rejected["error_code"] == "PATH_OUTSIDE_WORKSPACE"


def test_uvm_run_uses_configured_windows_path_when_present(tmp_path, monkeypatch):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmRun(workspace=str(workspace), output_dir="ai-docs")
    calls = _install_fake_remote(monkeypatch, {**PREFS, "windows_path": r"C:\Users\wufei\Documents\ai-rules-0\projects\mcuplus"}, workspace=workspace)
    out = tool._run(mode="single", test="hello_world")
    assert out["ok"] is True
    assert calls[0]["windows_path"] == r"C:\Users\wufei\Documents\ai-rules-0\projects\mcuplus"