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
    """Agent must not dump .sv/.f drafts into {OUT}/receipts (e.g. ai-docs/receipts/compile)."""
    workspace = build_valid_workspace(tmp_path / "ws")
    junk = workspace / "ai-docs" / "receipts" / "compile" / "mcuplus_uart_uvc_package.sv"
    junk.write_text("package mcuplus_uart_uvc_package;\nendpackage\n", encoding="utf-8")
    ok, info = _check_stage(workspace, "env_generate")
    assert ok is False
    assert "unexpected source file under ai-docs/receipts" in str(info)
    assert "mcuplus_uart_uvc_package.sv" in str(info)
    ok, info = _check_stage(workspace, "compile")
    assert ok is False
    assert "unexpected source file under ai-docs/receipts" in str(info)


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
