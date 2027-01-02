"""Simulated walkthrough of uvmonvm:uvm-ut (preflight -> delivery) and negative gates."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from helpers import REGRESSION_RESULT, SIM_LOG, build_valid_workspace, write_json
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import create_plugin_checker_registry
from ucagent.core.stage.vstage import get_root_stage
from uvmonvm.tools import UvmResult

EXPECTED_STAGES = [
    "preflight", "spec_analysis", "verification_plan", "env_generate", "compile", "smoke",
    "case_plan", "case_write", "case_run", "coverage_closure", "final_regression", "delivery",
]


def _load_stages(workspace: Path):
    task = resolve_task_configuration(
        str(workspace), "mcuplus", applications=["uvmonvm:uvm-ut"],
        cfg_override={"skill.use_skill": False},
    )
    assert task.workflow_ref == "uvmonvm:uvm-ut"
    assert task.output == "ai-docs"
    registry = create_plugin_checker_registry(task.plugins)
    root_stage = get_root_stage(task.cfg, str(workspace), None, checker_registry=registry)
    return root_stage.substages, task


def _check_stage(workspace: Path, name: str):
    stages, _ = _load_stages(workspace)
    stage = next(stage for stage in stages if stage.name == name)
    return stage.do_check(is_complete=True)


def _refresh_fingerprints(workspace: Path) -> None:
    """Re-stamp every receipt.json with the current sources, as a fresh UvmRun would."""
    from ucagent import remote_input_fingerprint

    fingerprint = remote_input_fingerprint(str(workspace))
    for meta in (workspace / "ai-docs" / "receipts").glob("*/receipt.json"):
        data = json.loads(meta.read_text(encoding="utf-8"))
        data.update(input_fingerprint=fingerprint, rtl_fingerprint=fingerprint, dv_fingerprint=fingerprint)
        meta.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_walkthrough_preflight_to_delivery_passes_with_sample_workspace(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    stages, _ = _load_stages(workspace)
    assert [stage.name for stage in stages] == EXPECTED_STAGES
    for stage in stages:
        ok, info = stage.do_check(is_complete=True)
        assert ok, f"{stage.name}: {info}"


def test_placeholder_in_delivery_report_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "ai-docs" / "delivery_report.md").write_text(
        "# 交付报告\n\n## 结论\n- 结论待补充：TODO 填写最终结果\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "delivery")
    assert ok is False
    assert "placeholder" in str(info)


def test_tampered_regression_receipt_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    receipt = workspace / "ai-docs" / "receipts" / "case_run" / "result.json"
    data = json.loads(receipt.read_text(encoding="utf-8"))
    data["summary"]["total"] = 5
    receipt.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "summary.total" in str(info)


def test_warn_only_smoke_is_not_a_pass(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    receipt = workspace / "ai-docs" / "receipts" / "smoke" / "result.json"
    data = json.loads(receipt.read_text(encoding="utf-8"))
    data["status"] = "warn"
    data["message"] = "UVM_WARNING hello_world.sv(12): sample warning"
    receipt.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    ok, info = _check_stage(workspace, "smoke")
    assert ok is False
    assert "status must be 'pass'" in str(info)


def test_uvm_error_in_log_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    log = workspace / "ai-docs" / "receipts" / "smoke" / "latest_sim.log"
    log.write_text(log.read_text(encoding="utf-8").replace("UVM_ERROR :    0", "UVM_ERROR :    3"), encoding="utf-8")
    ok, info = _check_stage(workspace, "smoke")
    assert ok is False
    assert "UVM_ERROR must be 0" in str(info)


def test_missing_sim_log_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "ai-docs" / "receipts" / "smoke" / "latest_sim.log").unlink()
    ok, info = _check_stage(workspace, "smoke")
    assert ok is False
    assert "test_done" in str(info)


def test_coverage_below_target_fails_closure(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    for name in ("coverage", "final_regression"):
        receipt = workspace / "ai-docs" / "receipts" / name / "result.json"
        data = json.loads(receipt.read_text(encoding="utf-8"))
        data["coverage"]["overall_percent"] = 46.25
        data["coverage"]["metrics"]["score"] = 46.25
        receipt.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    ok, info = _check_stage(workspace, "coverage_closure")
    assert ok is False
    assert "46.25" in str(info) and "target" in str(info)
    ok, info = _check_stage(workspace, "final_regression")
    assert ok is False
    assert "coverage not reached" in str(info)


def test_real_regression_fixture_below_target_is_rejected(tmp_path):
    """The archived real regression (overall 46.25) must not pass the final gate."""
    workspace = build_valid_workspace(tmp_path / "ws")
    shutil.copyfile(REGRESSION_RESULT, workspace / "ai-docs" / "receipts" / "final_regression" / "result.json")
    ok, info = _check_stage(workspace, "final_regression")
    assert ok is False
    assert "coverage not reached" in str(info)


# ---- Coverage hard-gate controlled exits (2027-01-02): target & waiver ---------------------

def _set_coverage(workspace: Path, percent: float) -> None:
    """Set coverage numbers in both receipts and restate them in the review doc."""
    for name in ("coverage", "final_regression"):
        receipt = workspace / "ai-docs" / "receipts" / name / "result.json"
        data = json.loads(receipt.read_text(encoding="utf-8"))
        data["coverage"]["overall_percent"] = percent
        data["coverage"]["metrics"]["score"] = percent
        receipt.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (workspace / "ai-docs" / "coverage_review.md").write_text(
        "# 覆盖率复盘\n\n## 缺口\n"
        f"- 回执 overall_percent(SCORE)={percent:.2f}。\n", encoding="utf-8")


def test_coverage_target_from_profile_is_honoured(tmp_path):
    """coverage.target in uvmonvm_project.yaml lowers the pass bar."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "uvmonvm_project.yaml").write_text(
        "project_kind: rtl_only\ncoverage:\n  target: 40\n", encoding="utf-8")
    _set_coverage(workspace, 46.25)
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "coverage_closure")
    assert ok is True, info
    ok, info = _check_stage(workspace, "final_regression")
    assert ok is True, info


def test_coverage_target_out_of_range_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "uvmonvm_project.yaml").write_text(
        "project_kind: rtl_only\ncoverage:\n  target: 140\n", encoding="utf-8")
    _set_coverage(workspace, 46.25)
    ok, info = _check_stage(workspace, "coverage_closure")
    assert ok is False
    assert "coverage.target" in str(info)


def test_coverage_waiver_allows_below_default_target(tmp_path):
    """A project-approved waiver file lets coverage 85 pass the default 100 target."""
    workspace = build_valid_workspace(tmp_path / "ws")
    _set_coverage(workspace, 85.0)
    (workspace / "digital" / "dv" / "coverage_waiver.yaml").write_text(
        "approved: true\napproved_by: design_lead\nreason: toggle gaps on unused pads\n"
        "gap: 80\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "coverage_closure")
    assert ok is True, info
    assert "toggle gaps" in str(info)
    ok, info = _check_stage(workspace, "final_regression")
    assert ok is True, info


def test_coverage_waiver_missing_approval_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _set_coverage(workspace, 85.0)
    (workspace / "digital" / "dv" / "coverage_waiver.yaml").write_text(
        "approved: false\nreason: draft\ngap: 80\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "coverage_closure")
    assert ok is False
    assert "approved: true" in str(info)


def test_coverage_waiver_gap_below_percent_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _set_coverage(workspace, 62.5)
    (workspace / "digital" / "dv" / "coverage_waiver.yaml").write_text(
        "approved: true\nreason: legacy\ngap: 80\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "coverage_closure")
    assert ok is False
    assert "below the waived floor" in str(info)


def test_coverage_without_exit_still_blocks_with_hint(tmp_path):
    """No configured exit: the failure message points at the project-side options."""
    workspace = build_valid_workspace(tmp_path / "ws")
    _set_coverage(workspace, 85.0)
    ok, info = _check_stage(workspace, "coverage_closure")
    assert ok is False
    assert "no waiver file" in str(info)
    assert "coverage.target" in str(info)


# ---- Spec-driven spec_analysis mapping gate (2027-01-02) -----------------------------------

def _write_spec(workspace: Path, ids: list[str]) -> None:
    inputs = workspace / "ai-docs" / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    lines = ["# 项目规格\n\n", "## 功能点\n\n"]
    for sid in ids:
        lines.append(f"- **{sid} 条目行为说明**：一句可验证的行为。\n")
    (inputs / "spec.md").write_text("".join(lines), encoding="utf-8")


def _write_spec_analysis(workspace: Path, tags: list[str]) -> None:
    lines = ["# 规格分析\n\n", "## 功能点\n\n"]
    for i, tag in enumerate(tags, start=1):
        suffix = f" ({tag})" if tag else ""
        lines.append(f"- F-{i}{suffix} 一句可验证的行为。\n")
    lines.append("\n## 风险\n\n- R-1 复位与时钟的竞争。\n")
    (workspace / "ai-docs" / "spec_analysis.md").write_text("".join(lines), encoding="utf-8")


def test_spec_p0_entries_all_mapped_passes(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _write_spec(workspace, ["P0-1", "P0-2", "P1-1"])
    _write_spec_analysis(workspace, ["P0-1", "P0-2", "P1-1"])
    ok, info = _check_stage(workspace, "spec_analysis")
    assert ok is True, info
    assert "warnings" in str(info)


def test_spec_missing_p0_entry_blocks(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _write_spec(workspace, ["P0-1", "P0-2", "P1-1"])
    _write_spec_analysis(workspace, ["P0-1", "", "P1-1"])   # P0-2 not tagged anywhere
    ok, info = _check_stage(workspace, "spec_analysis")
    assert ok is False
    assert "P0-2" in str(info)


def test_spec_missing_p1_entry_warns_but_passes(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _write_spec(workspace, ["P0-1", "P1-1", "P1-2"])
    _write_spec_analysis(workspace, ["P0-1", "P1-1", ""])   # P1-2 missing -> warning only
    ok, info = _check_stage(workspace, "spec_analysis")
    assert ok is True, info
    assert "P1-2" in str(info)


def test_no_spec_md_keeps_legacy_behaviour(tmp_path):
    """Without a project spec.md the gate is a no-op (backward compatible)."""
    workspace = build_valid_workspace(tmp_path / "ws")
    ok, info = _check_stage(workspace, "spec_analysis")
    assert ok is True, info




def test_template_token_leftover_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    package = workspace / "digital" / "dv" / "uvc" / "uart_uvc" / "uart_package.sv"
    package.write_text(package.read_text(encoding="utf-8") + "// xwing_legacy leftover\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "xwing_legacy" in str(info)


def test_xwing_only_in_comment_text_is_not_flagged(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    package = workspace / "digital" / "dv" / "uvc" / "uart_uvc" / "uart_package.sv"
    package.write_text(package.read_text(encoding="utf-8") + "// Derived from the xwing template\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is True, info


def test_missing_receipt_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "ai-docs" / "receipts" / "compile" / "result.json").unlink()
    ok, info = _check_stage(workspace, "compile")
    assert ok is False
    assert "missing receipt" in str(info)


def test_plan_must_map_every_functional_point(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "ai-docs" / "verification_plan.md").write_text(
        "# 验证计划\n\n## 测试点\n- TP-1 对应 F-1：仅覆盖 F-1\n\n## 覆盖项\n- CG-1 对应 F-1\n",
        encoding="utf-8")
    ok, info = _check_stage(workspace, "verification_plan")
    assert ok is False
    assert "F-2" in str(info)


def test_uvm_result_tool_lists_and_shows_receipts(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmResult(workspace=str(workspace), output_dir="ai-docs")
    listed = tool._run(action="list")
    assert listed["ok"] is True
    names = [item["receipt"] for item in listed["receipts"]]
    assert "ai-docs/receipts/smoke/result.json" in names
    assert any(item["kind"] == "regression" for item in listed["receipts"])
    shown = tool._run(action="show", receipt="ai-docs/receipts/smoke/result.json")
    assert shown["ok"] is True
    assert shown["summary"]["status"] == "pass"
    missing = tool._run(action="show", receipt="ai-docs/receipts/none/result.json")
    assert missing["ok"] is False and missing["error_code"] == "RECEIPT_NOT_FOUND"
    escaped = tool._run(action="show", receipt="../../outside.json")
    assert escaped["ok"] is False and escaped["error_code"] == "PATH_OUTSIDE_WORKSPACE"


def test_stale_receipt_is_rejected_after_source_change(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    ok, _ = _check_stage(workspace, "smoke")
    assert ok is True
    source = workspace / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv"
    source.write_text(source.read_text(encoding="utf-8") + "\n// changed after the receipt\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "smoke")
    assert ok is False
    assert "stale receipt" in str(info)


def test_missing_receipt_meta_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "ai-docs" / "receipts" / "compile" / "receipt.json").unlink()
    ok, info = _check_stage(workspace, "compile")
    assert ok is False
    assert "missing receipt.json" in str(info)


def test_uvm_result_tool_shows_receipt_metadata(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    tool = UvmResult(workspace=str(workspace), output_dir="ai-docs")
    shown = tool._run(action="show", receipt="ai-docs/receipts/smoke/result.json")
    assert shown["stale"] is False
    assert shown["receipt_meta"]["run_id"] == "20261231_120000_smoke"
    assert len(shown["receipt_meta"]["input_fingerprint"]) == 64
    listed = tool._run(action="list")
    smoke = [item for item in listed["receipts"] if item["receipt"].endswith("smoke/result.json")][0]
    assert smoke["stale"] is False and smoke["run_id"] == "20261231_120000_smoke"


def test_missing_new_regression_list_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").unlink()
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "ai_<time>.lst" in str(info)


def test_new_regression_list_missing_planned_test_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text("other_test : default=1\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "planned tests missing" in str(info)


def test_new_regression_list_wrong_group_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text("hello_world : A=1\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "without group 'default'" in str(info)


def test_new_regression_list_zero_repeat_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text("hello_world : default=0\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "repeat < 1" in str(info)


def test_new_regression_list_nonexistent_test_name_is_rejected(tmp_path):
    """The task-7 incident: 'test : default=1' — a test name that does not exist."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text(
        "hello_world : default=1\ntest : default=1\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "no matching case file" in str(info)
    assert ": test" in str(info)


def test_new_regression_list_markdown_fence_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text(
        "```markdown\nhello_world : default=1\n```\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "markdown code fence" in str(info)


def test_new_regression_list_class_name_mismatch_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    test_sv = workspace / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv"
    test_sv.write_text("class not_hello_world extends uvm_test;\nendclass\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "class name must equal the test name" in str(info)


def test_new_regression_list_two_colons_is_rejected(tmp_path):
    """grievous.py does `_c, _g = line.split(':')` — a second colon crashes it."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text(
        "hello_world : default=1 : A=2\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "exactly one ':'" in str(info)


def test_new_regression_list_bad_group_spec_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text(
        "hello_world : default=abc\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "invalid group spec" in str(info)


def test_new_regression_list_comment_and_groups_still_pass(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text(
        "// ai generated\nhello_world : A=2 default=1\n# trailing note\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is True, info


def test_case_write_markdown_fence_in_sv_is_rejected(tmp_path):
    """The task-7 incident: ``` fences around the generated test body are uncompilable."""
    workspace = build_valid_workspace(tmp_path / "ws")
    test_sv = workspace / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv"
    test_sv.write_text("```\n" + test_sv.read_text(encoding="utf-8") + "```\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_write")
    assert ok is False
    assert "markdown code fence" in str(info)


# ---- Case file layout & regression list location (task-11 incident, 2027-01-02) ------------

def test_case_file_in_group_folder_is_rejected(tmp_path):
    """digital/dv/tests/new_tests/uart_smoke_top_test.sv violates folder=file=class."""
    workspace = build_valid_workspace(tmp_path / "ws")
    loose = workspace / "digital" / "dv" / "tests" / "new_tests" / "uart_smoke_top_test.sv"
    loose.parent.mkdir(parents=True, exist_ok=True)
    loose.write_text("class uart_smoke_top_test extends uvm_test;\nendclass\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    for stage in ("env_generate", "case_write", "case_run"):
        ok, info = _check_stage(workspace, stage)
        assert ok is False, (stage, info)
        assert "folder name = file name = class name" in str(info)


def test_nested_case_directory_matching_class_is_accepted(tmp_path):
    """dv/tests/<dirs>/<test>/<test>.sv with 'class <test> extends' is valid."""
    workspace = build_valid_workspace(tmp_path / "ws")
    case = workspace / "digital" / "dv" / "tests" / "uart" / "uart_smoke_top_test" / "uart_smoke_top_test.sv"
    case.parent.mkdir(parents=True, exist_ok=True)
    case.write_text("class uart_smoke_top_test extends uvm_test;\nendclass\n", encoding="utf-8")
    lst = workspace / "digital" / "dv" / "regr" / "ai_20270102_1613.lst"
    lst.write_text("hello_world : default=1\nuart_smoke_top_test : default=1\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "case_write")
    assert ok is True, info
    ok, info = _check_stage(workspace, "case_run")
    assert ok is True, info


def test_regression_list_in_subdirectory_is_rejected(tmp_path):
    """ai_<time>/ai_<time>.lst is forbidden: put the .lst directly in digital/dv/regr/."""
    workspace = build_valid_workspace(tmp_path / "ws")
    sub = workspace / "digital" / "dv" / "regr" / "ai_20270102_1613"
    sub.mkdir(parents=True, exist_ok=True)
    (sub / "ai_20270102_1613.lst").write_text("hello_world : default=1\n", encoding="utf-8")
    for stage in ("env_generate", "case_write", "case_run"):
        ok, info = _check_stage(workspace, stage)
        assert ok is False, (stage, info)
        assert "must be placed directly under digital/dv/regr" in str(info)


def test_regression_list_directory_named_lst_is_rejected(tmp_path):
    """CreateDirectory on a '.lst' path (task-11 did this) is forbidden."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20270102_1613.lst").mkdir(parents=True, exist_ok=True)
    for stage in ("env_generate", "case_write", "case_run"):
        ok, info = _check_stage(workspace, stage)
        assert ok is False, (stage, info)
        assert "a directory is named like a .lst file" in str(info)


def test_regression_list_path_prefixed_testname_is_rejected(tmp_path):
    """'new_tests/uart_smoke_top_test : default=1' has a path in testname."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text(
        "new_tests/uart_smoke_top_test : default=1\n", encoding="utf-8")
    for stage in ("case_write", "case_run"):
        ok, info = _check_stage(workspace, stage)
        assert ok is False, (stage, info)
        assert "test name must not contain a path prefix" in str(info)


# ---- Full-coverage regression list & differentiated repeat (2027-01-02, example.lst) ------------

def _add_case(workspace: Path, name: str, subdir: str = "") -> None:
    case = workspace / "digital" / "dv" / "tests" / subdir / name / f"{name}.sv"
    case.parent.mkdir(parents=True, exist_ok=True)
    case.write_text(f"class {name} extends uvm_test;\nendclass\n", encoding="utf-8")


def test_new_regression_list_must_cover_all_existing_and_new_tests(tmp_path):
    """A list with only this round's test is not enough: list every existing + new test."""
    workspace = build_valid_workspace(tmp_path / "ws")
    _add_case(workspace, "uart_stress_test", "uart")
    _refresh_fingerprints(workspace)
    for stage in ("case_write", "case_run"):
        ok, info = _check_stage(workspace, stage)
        assert ok is False, (stage, info)
        assert "must cover ALL existing + new tests" in str(info)
        assert "uart_stress_test" in str(info)


def test_new_regression_list_differentiated_repeats_pass(tmp_path):
    """Per-test default=N (1/2/10) is valid and covers all tests."""
    workspace = build_valid_workspace(tmp_path / "ws")
    _add_case(workspace, "uart_smoke_top_test", "uart")
    _add_case(workspace, "uart_stress_test", "uart")
    (workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst").write_text(
        "hello_world : default=1\n"
        "uart_smoke_top_test : default=2\n"
        "uart_stress_test : default=10\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    for stage in ("case_write", "case_run"):
        ok, info = _check_stage(workspace, stage)
        assert ok is True, (stage, info)


def test_reference_lst_repeat_floor_is_enforced_without_fixed_filename(tmp_path):
    """Any pre-existing .lst (not just 'example.lst') sets a repeat floor for its tests."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "regr" / "project_reference.lst").write_text(
        "hello_world : default=5\n", encoding="utf-8")
    lst = workspace / "digital" / "dv" / "regr" / "ai_20261231_1200.lst"
    lst.write_text("hello_world : default=1\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "reduced repeat below reference list" in str(info)
    lst.write_text("hello_world : default=10\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is True, info


def test_reference_lst_source_line_is_followed(tmp_path):
    """A reference list's 'source:' include also contributes repeat floors."""
    workspace = build_valid_workspace(tmp_path / "ws")
    regr = workspace / "digital" / "dv" / "regr"
    (regr / "project_reference.lst").write_text("source: stress_repeats.lst\n", encoding="utf-8")
    (regr / "stress_repeats.lst").write_text("hello_world : default=4\n", encoding="utf-8")
    (regr / "ai_20261231_1200.lst").write_text("hello_world : default=1\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_run")
    assert ok is False
    assert "reduced repeat below reference list" in str(info)


def test_existing_reference_lst_is_protected_after_preflight(tmp_path):
    """Project-provided reference lists are protected by the preflight sha256 baseline."""
    workspace = build_valid_workspace(tmp_path / "ws")
    ref = workspace / "digital" / "dv" / "regr" / "example.lst"
    ref.write_text("hello_world : default=3\n", encoding="utf-8")
    _baseline(workspace)
    ref.write_text("hello_world : default=1\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_write")
    assert ok is False
    assert "protected file was modified: digital/dv/regr/example.lst" in str(info)


def _baseline(workspace: Path) -> None:
    """Run the preflight gate once so the protected-asset baseline is recorded."""
    ok, info = _check_stage(workspace, "preflight")
    assert ok is True, info


def test_protected_asset_modified_after_preflight_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _baseline(workspace)
    (workspace / "digital" / "dv" / "sim.setup").write_text("ai-docs/receipts/compile\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "protected file was modified: digital/dv/sim.setup" in str(info)


def test_protected_existing_uvc_deleted_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _baseline(workspace)
    (workspace / "digital" / "dv" / "uvc" / "uart_uvc" / "uart_package.sv").unlink()
    ok, info = _check_stage(workspace, "compile")
    assert ok is False
    assert "protected file is missing" in str(info)


def test_env_f_must_keep_existing_lines(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _baseline(workspace)
    (workspace / "digital" / "dv" / "etc" / "env.f").write_text("uart_uvc\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "lost existing entries" in str(info)


def test_new_file_under_etc_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _baseline(workspace)
    (workspace / "digital" / "dv" / "etc" / "model.f").write_text("models/\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "unexpected entry under digital/dv/etc" in str(info)


def test_dv_etc_rtl_f_must_not_be_created(tmp_path):
    """Rule: rtl.f lives under design/; creating digital/dv/etc/rtl.f is rejected with guidance."""
    workspace = build_valid_workspace(tmp_path / "ws")
    _baseline(workspace)
    (workspace / "digital" / "dv" / "etc" / "rtl.f").write_text("", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "forbidden new file: digital/dv/etc/rtl.f" in str(info)
    assert "DESIGN_FILES" in str(info)
    assert "unexpected entry under digital/dv/etc" not in str(info)


def test_dv_etc_rtl_f_rejected_without_design_rtl_list(tmp_path):
    """Rule: when design/**/etc/rtl.f is missing, dv/etc/rtl.f is not allowed either (even pre-existing)."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "etc" / "rtl.f").write_text("", encoding="utf-8")
    ok, info = _check_stage(workspace, "preflight")
    assert ok is False
    assert "forbidden file: digital/dv/etc/rtl.f" in str(info)
    assert "no design/**/etc/rtl.f" in str(info)


def test_design_side_rtl_f_is_accepted(tmp_path):
    """A design-side rtl.f (digital/design/etc/rtl.f) is the project convention and is not flagged."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "design" / "etc").mkdir(parents=True, exist_ok=True)
    (workspace / "digital" / "design" / "etc" / "rtl.f").write_text("", encoding="utf-8")
    ok, info = _check_stage(workspace, "preflight")
    assert ok is True, info


def test_empty_uvc_package_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    package = workspace / "digital" / "dv" / "uvc" / "uart_uvc" / "uart_package.sv"
    package.write_text("package uart_package;\n  import uvm_package;\nendpackage\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "must import uvm_pkg::*" in str(info)
    assert "uvm_macros.svh" in str(info)


def test_env_generate_requires_a_clean_compile_receipt(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    shutil.rmtree(workspace / "ai-docs" / "receipts" / "compile")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "missing receipt" in str(info)


def test_source_file_written_under_receipts_is_rejected(tmp_path):
    """Agent must not dump drafts into {OUT}/receipts (e.g. ai-docs/receipts/compile)."""
    workspace = build_valid_workspace(tmp_path / "ws")
    junk = workspace / "ai-docs" / "receipts" / "compile" / "mcuplus_uart_uvc_package.sv"
    junk.write_text("package mcuplus_uart_uvc_package;\nendpackage\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "unexpected file under ai-docs/receipts" in str(info)
    assert "mcuplus_uart_uvc_package.sv" in str(info)
    ok, info = _check_stage(workspace, "compile")
    assert ok is False
    assert "unexpected file under ai-docs/receipts" in str(info)


def test_agent_setup_and_retired_receipts_under_receipts_dir(tmp_path):
    """Only UvmRun artifacts pass the receipts gate; .previous/ retirements are not flagged (2027-01-02)."""
    workspace = build_valid_workspace(tmp_path / "ws")
    rec = workspace / "ai-docs" / "receipts" / "compile"
    rec.mkdir(parents=True, exist_ok=True)
    (rec / "sim.setup").write_text("DESIGN_FILES:\n", encoding="utf-8")  # task-6 doom-loop junk
    prev = rec / ".previous"
    prev.mkdir()
    (prev / "result.json").write_text("{}", encoding="utf-8")
    (prev / "latest_sim.log").write_text("UVM Report Summary\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "ai-docs/receipts/compile/sim.setup" in str(info)
    assert ".previous" not in str(info)  # retired receipts are evidence, not junk


def test_test_extending_project_base_test_is_accepted(tmp_path):
    """env_generate may reuse an existing project base test (extends uvm_test transitively)."""
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "env").mkdir(parents=True, exist_ok=True)
    (workspace / "digital" / "dv" / "env" / "proj_base_test.sv").write_text(
        "class proj_base_test extends uvm_test;\nendclass\n", encoding="utf-8")
    (workspace / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv").write_text(
        "class hello_world extends proj_base_test;\nendclass\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is True, info


def test_test_with_unknown_base_class_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv").write_text(
        "class hello_world extends unknown_env_base;\nendclass\n", encoding="utf-8")
    _refresh_fingerprints(workspace)
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "no UVM test class" in str(info)


# ---- SoC / processor firmware profile (2027-01-02) --------------------------------------

SOC_PROFILE = """schema_version: 1
project_kind: soc
processor:
  arch: arm
  core: cortex-m0
  toolchain: arm-none-eabi-gcc
  cores: 1
  firmware:
    test_subdir: src_mcu{index}
    main_file: main.c
    default_main: digital/dv/script/default_main.c
uvm_c:
  mechanism: tb_channel
  c_api: [wait4tb, sync2tb, info]
  sv_api: [wait_for_sync, send_sync, wait_for_main]
"""

INTERACTION_MD = """# C/SV 交互说明

## 固件与构建
- 固件位于 digital/dv/tests/<test>/src_mcu0/main.c，由 sim.setup 的 PRE_SIM_CMD 复制并编译。

## C-SV 交互
- C 端 wait4tb / sync2tb / info 对应 SV 端 wait_for_sync / send_sync / wait_for_main。

## 分工规则
- C 负责寄存器、软件流程与等待硬件事件；SV 负责 agent 激励、monitor、scoreboard 与检查。
"""


def _make_soc(workspace: Path, with_doc: bool = True) -> None:
    (workspace / "digital" / "dv" / "uvmonvm_project.yaml").write_text(SOC_PROFILE, encoding="utf-8")
    if with_doc:
        (workspace / "ai-docs" / "inputs").mkdir(parents=True, exist_ok=True)
        (workspace / "ai-docs" / "inputs" / "uvm_c_interaction.md").write_text(INTERACTION_MD, encoding="utf-8")


def test_soc_preflight_requires_interaction_doc(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _make_soc(workspace, with_doc=False)
    ok, info = _check_stage(workspace, "preflight")
    assert ok is False
    assert "uvm_c_interaction.md" in str(info)
    (workspace / "ai-docs" / "inputs").mkdir(parents=True, exist_ok=True)
    (workspace / "ai-docs" / "inputs" / "uvm_c_interaction.md").write_text(INTERACTION_MD, encoding="utf-8")
    ok, info = _check_stage(workspace, "preflight")
    assert ok is True, info


def test_invalid_project_kind_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "uvmonvm_project.yaml").write_text(
        "schema_version: 1\nproject_kind: fpga\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "preflight")
    assert ok is False
    assert "project_kind must be one of" in str(info)


def test_rtl_only_profile_needs_no_interaction_doc(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    (workspace / "digital" / "dv" / "uvmonvm_project.yaml").write_text(
        "schema_version: 1\nproject_kind: rtl_only\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "preflight")
    assert ok is True, info


def test_profile_is_protected_after_preflight(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _make_soc(workspace)
    ok, info = _check_stage(workspace, "preflight")
    assert ok is True, info
    profile = workspace / "digital" / "dv" / "uvmonvm_project.yaml"
    profile.write_text(profile.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "protected file was modified: digital/dv/uvmonvm_project.yaml" in str(info)


def test_profile_auto_detection(tmp_path):
    from uvmonvm.profile import load_profile

    empty = tmp_path / "rtl"
    (empty / "digital" / "dv").mkdir(parents=True)
    assert load_profile(empty).project_kind == "rtl_only"

    soc = tmp_path / "soc"
    (soc / "digital" / "dv" / "script").mkdir(parents=True)
    (soc / "digital" / "dv" / "sim.setup").write_text(
        "PRE_SIM_CMD: \\make -f $DV_ROOT/script/makefile TEST=$case_name\nPRE_SIM_CMD: which arm-none-eabi-gcc\n",
        encoding="utf-8")
    (soc / "digital" / "dv" / "script" / "default_main.c").write_text("int main(void){return 0;}\n", encoding="utf-8")
    profile = load_profile(soc)
    assert profile.project_kind == "soc" and profile.source == "detected"
    assert profile.arch == "arm" and profile.toolchain == "arm-none-eabi-gcc"


def test_soc_case_plan_requires_c_sv_split(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _make_soc(workspace)
    ok, info = _check_stage(workspace, "case_plan")
    assert ok is False
    assert "## C/SV 分工" in str(info)
    plan = workspace / "ai-docs" / "test_plan.md"
    plan.write_text(plan.read_text(encoding="utf-8") + (
        "\n## C/SV 分工\n"
        "- TC-1 hello_world：C(固件) wait4tb(100)/sync2tb(100)；SV(TB) send_sync(100)/wait_for_sync(100)；同步 id=100；检查点 UVM_ERROR=0\n"
        "- TC-2 hello_world：C(固件) 同上；SV(TB) 同上；同步 id=100；检查点 TEST_DONE\n"
    ), encoding="utf-8")
    ok, info = _check_stage(workspace, "case_plan")
    assert ok is True, info


def test_soc_case_write_requires_firmware_for_handshake_test(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _make_soc(workspace)
    sv = workspace / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv"
    sv.write_text(
        "class hello_world extends mcuplus_base_test;\n"
        "  task run_phase(uvm_phase phase); send_sync(100); wait_for_sync(100); endtask\n"
        "endclass\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_write")
    assert ok is False
    assert "handshake API" in str(info) and "src_mcu0/main.c" in str(info)
    firmware = workspace / "digital" / "dv" / "tests" / "hello_world" / "src_mcu0" / "main.c"
    firmware.parent.mkdir(parents=True)
    firmware.write_text("int main(void) { wait4tb(100); sync2tb(100); return 0; }\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_write")
    assert ok is True, info


def test_soc_pure_sv_test_needs_no_firmware(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _make_soc(workspace)
    sv = workspace / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv"
    sv.write_text(
        "class hello_world extends mcuplus_base_test;\n"
        "  task run_phase(uvm_phase phase); #10ns; endtask\n"
        "endclass\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "case_write")
    assert ok is True, info


def test_soc_firmware_placeholder_is_rejected(tmp_path):
    workspace = build_valid_workspace(tmp_path / "ws")
    _make_soc(workspace)
    firmware = workspace / "digital" / "dv" / "tests" / "hello_world" / "src_mcu0" / "main.c"
    firmware.parent.mkdir(parents=True)
    firmware.write_text("int main(void) { /* TODO: firmware */ return 0; }\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "placeholder text" in str(info) and "main.c" in str(info)
