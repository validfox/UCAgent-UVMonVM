"""Shared fixtures for the UVMonVM plugin tests: a walkable sample workspace."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

FIXTURES = Path(__file__).resolve().parents[1] / "src" / "uvmonvm" / "fixtures" / "receipts"

SIM_RESULT = FIXTURES / "sim_hello_world_result.json"
SIM_LOG = FIXTURES / "sim_hello_world_latest_sim.log"
REGRESSION_RESULT = FIXTURES / "regression_hello_world_result.json"

PROJECT_CSHRC = """# sample project.cshrc (fixture)
setenv PRJ_NAME mcuplus
setenv PRJ_ROOT /home/felix/projects/mcuplus
setenv DESIGN_ROOT $PRJ_ROOT/digital/design
setenv DV_ROOT $PRJ_ROOT/digital/dv
setenv SIM_ROOT /home/felix/sim/mcuplus
alias gsim python3 $DV_ROOT/script/grievous.py
"""

SIM_SETUP = """# sample sim.setup (fixture)
DESIGN_TOP = mcuplus_tb_top
"""

UVC_PACKAGE = """// generated from dv/uvc/_template (fixture)
package uart_package;
  import uvm_pkg::*;
  `include "uvm_macros.svh"
  class uart_agent extends uvm_agent;
  endclass
endpackage
"""

TEST_SV = """// fixture test
class hello_world extends uvm_test;
  function new(string name = "hello_world", uvm_component parent = null);
    super.new(name, parent);
  endfunction
endclass
"""

INPUTS_MD = """# 输入清单

## 输入清单
- 项目：mcuplus（digital/project.cshrc、digital/dv/sim.setup、digital/dv/script/grievous.py 存在）
- UVC 模板：digital/dv/uvc/_template/rename.csh 存在
- 规格：inputs/spec.md
"""

SPEC_MD = """# 规格分析

## 功能点
- F-1 上电后 hello_world 测试打印 Goodbye World 并正常结束
- F-2 测试在超时前完成并产生 UVM Report Summary

## 风险
- R-1 复位释放与时钟相位的竞争
"""

PLAN_MD = """# 验证计划

## 测试点
- TP-1 对应 F-1：冒烟测试 hello_world 通过
- TP-2 对应 F-2：日志出现 TEST_DONE

## 覆盖项
- CG-1 对应 F-1：对 hello_world 流程采样
"""

TEST_PLAN_MD = """# 测试计划

## 用例清单
- TC-1 hello_world：激励 A，期望 pass（TP-1/CG-1）
- TC-2 hello_world：换种子重复，期望 pass（TP-2/CG-1）
"""

COVERAGE_REVIEW_MD = """# 覆盖率复盘

## 缺口
- 无缺口：回执 overall_percent(SCORE)=100.00 达标。
"""

DELIVERY_MD = """# 交付报告

## 结论
- 最终回归 2/2 pass，overall_percent(SCORE)=100.00，达标交付。
"""


def _sim_result(test: str = "hello_world", seed: int = 1418733933, status: str = "pass") -> Dict[str, Any]:
    data = json.loads(SIM_RESULT.read_text(encoding="utf-8"))
    data["test"] = test
    data["seed"] = seed
    data["status"] = status
    return data


def _regression_result(status: str = "pass", overall: float = 100.0) -> Dict[str, Any]:
    """A coverage-complete sample regression (synthesized from the real schema)."""
    return {
        "schema_version": 1,
        "kind": "regression",
        "project": "mcuplus",
        "block": "",
        "sim_type": "rtl",
        "simulator": "vcs",
        "regr_lists": ["ai.lst"],
        "groups": ["A"],
        "run_dir": "/home/felix/sim/mcuplus/regr_a_1231123100",
        "coverage": {
            "enabled": True,
            "report_dir": "/home/felix/sim/mcuplus/regr_a_1231123100/urgReport",
            "overall_percent": overall,
            "metrics": {"score": overall, "line": 100.0, "cond": 100.0, "toggle": 100.0,
                        "fsm": 100.0, "branch": 100.0, "assert": 100.0},
        },
        "summary": {"total": 2, "pass": 2, "warn": 0, "error": 0},
        "tests": [
            {"schema_version": 1, "kind": "sim", "project": "mcuplus", "block": "", "sim_type": "rtl",
             "simulator": "vcs", "test": "hello_world", "seed": 11, "repeat_index": 0, "status": "pass",
             "run_dir": "/home/felix/sim/mcuplus/regr_a_1231123100/hello_world_00001",
             "compile_ok": True, "sim_done": True,
             "log": "/home/felix/sim/mcuplus/regr_a_1231123100/hello_world_00001/latest_sim.log", "message": ""},
            {"schema_version": 1, "kind": "sim", "project": "mcuplus", "block": "", "sim_type": "rtl",
             "simulator": "vcs", "test": "hello_world", "seed": 22, "repeat_index": 1, "status": "pass",
             "run_dir": "/home/felix/sim/mcuplus/regr_a_1231123100/hello_world_00002",
             "compile_ok": True, "sim_done": True,
             "log": "/home/felix/sim/mcuplus/regr_a_1231123100/hello_world_00002/latest_sim.log", "message": ""},
        ],
        "status": status,
        "started_at": "2026-12-31 12:31:00.000000",
        "finished_at": "2026-12-31 12:31:38.000000",
        "duration_s": 38.0,
        "cmd_line": "python3 /home/felix/projects/mcuplus/digital/dv/script/grievous.py -r ai.lst -g A -cov -cm",
    }


def write_json(path: Path, value: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def build_valid_workspace(root: Path) -> Path:
    """Create a workspace that satisfies every uvmonvm stage gate (simulated walkthrough)."""
    root = Path(root)
    (root / "digital" / "design").mkdir(parents=True, exist_ok=True)
    (root / "digital" / "project.cshrc").write_text(PROJECT_CSHRC, encoding="utf-8")
    dv = root / "digital" / "dv"
    (dv / "etc").mkdir(parents=True, exist_ok=True)
    (dv / "sim.setup").write_text(SIM_SETUP, encoding="utf-8")
    (dv / "script").mkdir(parents=True, exist_ok=True)
    (dv / "script" / "grievous.py").write_text("# fixture gsim wrapper\n", encoding="utf-8")
    template = dv / "uvc" / "_template"
    template.mkdir(parents=True, exist_ok=True)
    (template / "rename.csh").write_text("#!/bin/tcsh -f\n# rename xwing -> $1\n", encoding="utf-8")
    (template / "xwing_uvc").mkdir(exist_ok=True)
    (template / "xwing_uvc" / "xwing_package.sv").write_text(
        "package xwing_package;\nendpackage\n", encoding="utf-8")

    (dv / "uvc" / "uart_uvc").mkdir(parents=True, exist_ok=True)
    (dv / "uvc" / "uart_uvc" / "uart_package.sv").write_text(UVC_PACKAGE, encoding="utf-8")
    (dv / "etc" / "env.f").write_text("+incdir+uvc/uart_uvc\nuvc/uart_uvc/uart_package.sv\n", encoding="utf-8")
    (dv / "tests" / "hello_world").mkdir(parents=True, exist_ok=True)
    (dv / "tests" / "hello_world" / "hello_world.sv").write_text(TEST_SV, encoding="utf-8")
    (dv / "regr").mkdir(parents=True, exist_ok=True)
    (dv / "regr" / "ai_20261231_1200.lst").write_text("hello_world : default=2\n", encoding="utf-8")

    out = root / "ai-docs"
    out.mkdir(exist_ok=True)
    (out / "inputs_inventory.md").write_text(INPUTS_MD, encoding="utf-8")
    (out / "spec_analysis.md").write_text(SPEC_MD, encoding="utf-8")
    (out / "verification_plan.md").write_text(PLAN_MD, encoding="utf-8")
    (out / "test_plan.md").write_text(TEST_PLAN_MD, encoding="utf-8")
    (out / "coverage_review.md").write_text(COVERAGE_REVIEW_MD, encoding="utf-8")
    (out / "delivery_report.md").write_text(DELIVERY_MD, encoding="utf-8")

    receipts = out / "receipts"
    write_json(receipts / "compile" / "result.json", _sim_result())
    write_json(receipts / "smoke" / "result.json", _sim_result())
    shutil.copyfile(SIM_LOG, receipts / "smoke" / "latest_sim.log")
    regression = _regression_result()
    write_json(receipts / "case_run" / "result.json", regression)
    write_json(receipts / "coverage" / "result.json", regression)
    write_json(receipts / "final_regression" / "result.json", regression)
    # receipt.json with a fingerprint matching the current sources (strong stale check)
    from ucagent import remote_input_fingerprint
    fingerprint = remote_input_fingerprint(str(root))
    for name in ("compile", "smoke", "case_run", "coverage", "final_regression"):
        write_json(receipts / name / "receipt.json", {
            "schema_version": 1, "kind": "gsim_run_receipt", "run_id": f"20261231_120000_{name}",
            "created_at": "2026-12-31T12:00:00+00:00",
            "mode": "single" if name in ("compile", "smoke") else "regression",
            "input_fingerprint": fingerprint, "rtl_fingerprint": fingerprint, "dv_fingerprint": fingerprint,
        })
    return root


def copy_workspace(source: Path, target: Path) -> Path:
    """Copy a built workspace for mutation-based negative tests."""
    shutil.copytree(source, target)
    return target