"""Plugin descriptor, gsim result validation and wrapper profile tests."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import REGRESSION_RESULT, SIM_LOG, SIM_RESULT
from ucagent.core.plugins import load_plugin
from uvmonvm.wrapper import gsim
from uvmonvm.wrapper import result as gsim_result

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_plugin_descriptor_declares_uvm_ut_workflow_and_stage_checkers():
    loaded = load_plugin("uvmonvm", check_dependencies=False)
    plugin = loaded.plugin
    assert plugin.name == "uvmonvm"
    assert plugin.kind == "application"
    assert plugin.default_workflow == "uvm-ut"
    assert [flow.name for flow in plugin.workflows] == ["uvm-ut"]
    assert [checker.__name__ for checker in plugin.checkers] == [
        "UvmPreflightChecker", "UvmSpecChecker", "UvmPlanChecker", "UvmTemplateChecker",
        "UvmCompileChecker", "UvmSmokeChecker", "UvmCasePlanChecker", "UvmCaseWriteChecker",
        "UvmCaseRunChecker", "UvmRegrListChecker", "UvmCoverageChecker", "UvmFinalRegressionChecker", "UvmDeliveryChecker",
    ]
    assert plugin.tool_factories


def test_list_apps_shows_uvmonvm():
    completed = subprocess.run(
        [sys.executable, "-m", "ucagent", "--list-apps"], cwd=REPO_ROOT,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
    )
    rows = [line for line in completed.stdout.splitlines() if line.startswith("uvmonvm\t")]
    assert rows, completed.stdout + completed.stderr
    assert "application" in rows[0]


def test_real_sim_fixture_is_valid():
    review = gsim_result.review_receipt(SIM_RESULT)
    assert review["ok"] is True
    assert review["issues"] == []
    assert review["summary"]["kind"] == "sim"
    assert review["summary"]["status"] == "pass"
    assert review["summary"]["test"] == "hello_world"


def test_real_regression_fixture_is_valid_with_order_hint_only():
    review = gsim_result.review_receipt(REGRESSION_RESULT)
    assert review["ok"] is True
    assert review["issues"] == []
    assert any("not sorted by repeat_index" in item for item in review["warnings"])
    assert review["summary"]["coverage"]["overall_percent"] == 46.25
    assert review["summary"]["summary"] == {"total": 2, "pass": 2, "warn": 0, "error": 0}


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda data: data.update(schema_version=2), "schema_version must be 1"),
        (lambda data: data["summary"].update(total=3), "summary.total"),
        (lambda data: data["tests"][0].update(status="error"), "summary.error"),
    ],
)
def test_regression_tampering_is_rejected(mutate, expected):
    data = json.loads(REGRESSION_RESULT.read_text(encoding="utf-8"))
    mutate(data)
    review = gsim_result.validate_result(data)
    assert review["ok"] is False
    assert any(expected in issue for issue in review["issues"])


def test_status_inconsistent_with_tests_is_rejected():
    data = json.loads(REGRESSION_RESULT.read_text(encoding="utf-8"))
    for item in data["tests"]:
        item["status"] = "warn"
    data["summary"].update({"pass": 0, "warn": 2})
    review = gsim_result.validate_result(data)
    assert review["ok"] is False
    assert any("inconsistent" in issue for issue in review["issues"])


def test_coverage_score_mismatch_is_rejected():
    data = json.loads(REGRESSION_RESULT.read_text(encoding="utf-8"))
    data["coverage"]["overall_percent"] = 99.0  # metrics.score stays 46.25
    review = gsim_result.validate_result(data)
    assert review["ok"] is False
    assert any("overall_percent" in issue for issue in review["issues"])


def test_missing_and_broken_result_files_raise(tmp_path):
    with pytest.raises(gsim_result.ResultError):
        gsim_result.load_result(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(gsim_result.ResultError):
        gsim_result.load_result(broken)
    array = tmp_path / "array.json"
    array.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(gsim_result.ResultError):
        gsim_result.load_result(array)


def test_uvm_report_parsing_from_real_log():
    parsed = gsim_result.parse_uvm_report(SIM_LOG.read_text(encoding="utf-8"))
    assert parsed["uvm_error"] == 0
    assert parsed["uvm_fatal"] == 0
    assert parsed["test_done"] is True


def test_uvm_verdict_prefers_structured_uvm_block():
    verdict = gsim_result.uvm_verdict({"uvm": {"error": 0, "fatal": 0, "test_done": True}}, "")
    assert verdict == {"uvm_error": 0, "uvm_fatal": 0, "test_done": True, "source": "result.json"}
    fallback = gsim_result.uvm_verdict({}, "UVM_ERROR : 3\nUVM_FATAL : 1\n")
    assert fallback["uvm_error"] == 3 and fallback["uvm_fatal"] == 1 and fallback["test_done"] is False
    assert fallback["source"] == "log"


def test_gsim_argument_profile():
    assert gsim.build_gsim_args(mode="single", test="hello_world") == ["-t", "hello_world"]
    assert gsim.build_gsim_args(mode="single", test="t", wave=True, seed="7", clean=True) == [
        "-t", "t", "-w", "-s", "7", "-c"]
    assert gsim.build_gsim_args(mode="regression", regr_list="ai.lst", group="A", cov=True) == [
        "-r", "ai.lst", "-g", "A", "-cov", "-cm"]
    script = gsim.build_gsim_script("/home/felix/projects/mcuplus/digital", ["-t", "hello_world"])
    assert script == (
        'cd "/home/felix/projects/mcuplus/digital" && source project.cshrc && '
        'python3 "$DV_ROOT/script/grievous.py" "-t" "hello_world"'
    )