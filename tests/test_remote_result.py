"""gsim result.json review tests (P1 remote pilot)."""
import copy

import pytest

from ucagent.core.remote.result import (
    extract_result_json_path,
    parse_result_json,
    review_gsim_result,
    summarize_gsim_result,
)

BASE = {
    "schema_version": 1, "kind": "regression", "project": "mcuplus", "block": "",
    "sim_type": "rtl", "simulator": "vcs",
    "regr_lists": ["ai.lst"], "groups": ["A"],
    "status": "pass",
    "run_dir": "/home/felix/sim/mcuplus/regr_a_1",
    "summary": {"total": 2, "pass": 2, "warn": 0, "error": 0},
    "tests": [
        {"test": "hello_world", "seed": 1, "repeat_index": 0, "status": "pass",
         "run_dir": "/home/felix/sim/mcuplus/regr_a_1/hello_world_00001"},
        {"test": "hello_world", "seed": 2, "repeat_index": 1, "status": "pass",
         "run_dir": "/home/felix/sim/mcuplus/regr_a_1/hello_world_00002"},
    ],
    "coverage": {"enabled": True, "report_dir": "/home/felix/sim/mcuplus/regr_a_1/urgReport",
                 "overall_percent": 46.25,
                 "metrics": {"score": 46.25, "line": 94.18, "cond": 62.92, "toggle": 1.29,
                             "fsm": 0.0, "branch": 72.88, "assert": None}},
    "duration_s": 35.3,
}


def test_valid_regression_review_ok():
    review = review_gsim_result(copy.deepcopy(BASE))
    assert review["ok"] is True
    assert review["issues"] == []
    assert review["warnings"] == []
    assert review["summary"]["status"] == "pass"
    assert review["summary"]["coverage"]["overall_percent"] == 46.25


def test_unsorted_tests_is_only_a_warning():
    obj = copy.deepcopy(BASE)
    obj["tests"] = list(reversed(obj["tests"]))
    review = review_gsim_result(obj)
    assert review["ok"] is True
    assert any("repeat_index" in w for w in review["warnings"])


def test_summary_and_status_mismatch_are_issues():
    obj = copy.deepcopy(BASE)
    obj["summary"]["total"] = 3
    obj["status"] = "pass"
    obj["tests"][0]["status"] = "error"
    review = review_gsim_result(obj)
    assert review["ok"] is False
    joined = " ".join(review["issues"])
    assert "summary.total" in joined
    assert "summary.error" in joined
    assert "status (pass)" in joined


def test_coverage_score_mismatch_and_empty_report_dir():
    obj = copy.deepcopy(BASE)
    obj["coverage"]["overall_percent"] = 40.0
    obj["coverage"]["report_dir"] = ""
    review = review_gsim_result(obj)
    assert review["ok"] is False
    joined = " ".join(review["issues"])
    assert "overall_percent" in joined
    assert "report_dir is empty" in joined


def test_warn_is_not_a_pass_and_is_reported_as_warn_status():
    obj = copy.deepcopy(BASE)
    obj["tests"][1]["status"] = "warn"
    obj["summary"].update({"pass": 1, "warn": 1})
    obj["status"] = "warn"
    review = review_gsim_result(obj)
    assert review["ok"] is True
    assert review["summary"]["status"] == "warn"
    # an overall status of "warn" is informational only; gates still reject it


def test_invalid_json_raises():
    with pytest.raises(ValueError):
        parse_result_json("{'schema_version': 1}")  # Python repr is not JSON
    with pytest.raises(ValueError):
        parse_result_json("[]")


def test_extract_result_json_path_takes_last_match():
    text = "log\nGSIM_RESULT_JSON=/a/result.json\nmore\nGSIM_RESULT_JSON=/b/result.json\n"
    assert extract_result_json_path(text) == "/b/result.json"
    assert extract_result_json_path("nothing") == ""


def test_summarize_sim_result():
    sim = {"schema_version": 1, "kind": "sim", "status": "pass", "project": "mcuplus",
           "test": "hello_world", "seed": 5, "run_dir": "/home/felix/sim/mcuplus/hello_world",
           "log": "/home/felix/sim/mcuplus/hello_world/latest_sim.log", "message": ""}
    summary = summarize_gsim_result(sim)
    assert summary["kind"] == "sim" and summary["test"] == "hello_world"
    assert "coverage" not in summary