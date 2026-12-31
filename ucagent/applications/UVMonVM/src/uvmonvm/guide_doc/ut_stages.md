# uvmonvm:uvm-ut 阶段指南（P2 骨架）

工作区根目录 = 项目根（adopt 模式）：`digital/project.cshrc`、`digital/dv/...`。交付文档写 `{OUT}`（默认 `ai-docs/`）。

## 回执与判定（唯一数字来源）

- gsim 每次运行产出 `result.json`（schema v1）。把它（连同同目录的 `latest_sim.log` / `grievous.log`）归档到 `{OUT}/receipts/<name>/`：
  `compile`、`smoke`、`case_run`、`coverage`、`final_regression`。
- 通过判定：`status == "pass"`（`warn`/`error` 不算过）且 `compile_ok=true`、`sim_done=true`；并从 `latest_sim.log` 核对 `UVM_ERROR=0`、`UVM_FATAL=0`、出现 `TEST_DONE`/`test_done`。
- 覆盖率达标：`coverage.enabled=true` 且 `coverage.overall_percent(SCORE) >= 100`。
- 用 `UvmResult(action='list')` 看全部回执；`UvmResult(action='show', receipt='{OUT}/receipts/smoke/result.json')` 看结构复核与摘要。不手改回执。

## 阶段

| # | 阶段 | 产物 | 门禁（Checker） |
| --- | --- | --- | --- |
| 1 | preflight | `{OUT}/inputs_inventory.md` | `UvmPreflightChecker`：`project.cshrc`/`sim.setup`/`grievous.py`/`uvc/_template/rename.csh` 存在；清单有 `## 输入清单` |
| 2 | spec_analysis | `{OUT}/spec_analysis.md` | `UvmSpecChecker`：`## 功能点` 有 F-* 编号、`## 风险` |
| 3 | verification_plan | `{OUT}/verification_plan.md` | `UvmPlanChecker`：TP-*、CG-*，每个 F-* 在计划中被引用 |
| 4 | env_generate | `digital/dv/uvc/<name>_uvc/`、`etc/env.f`、`tests/` | `UvmTemplateChecker`：模板派生、无 `xwing` 残留、env.f 引用、test 存在 |
| 5 | compile | `{OUT}/receipts/compile/result.json` | `UvmCompileChecker`：回执合法且 `compile_ok=true` |
| 6 | smoke | `{OUT}/receipts/smoke/result.json` + `latest_sim.log` | `UvmSmokeChecker`：pass/compile_ok/sim_done/UVM_ERROR=FATAL=0/test_done |
| 7 | case_plan | `{OUT}/test_plan.md` | `UvmCasePlanChecker`：`## 用例清单` 有 TC-* |
| 8 | case_write | `digital/dv/tests/<t>/<t>.sv` | `UvmCaseWriteChecker`：非空、有 class、无占位 |
| 9 | case_run | `{OUT}/receipts/case_run/result.json` | `UvmCaseRunChecker`：回归回执合法且 pass |
| 10 | coverage_closure | `{OUT}/coverage_review.md` + `{OUT}/receipts/coverage/result.json` | `UvmCoverageChecker`：overall_percent(SCORE)≥100，文档重述该数值 |
| 11 | final_regression | `{OUT}/receipts/final_regression/result.json` | `UvmFinalRegressionChecker`：pass 且覆盖达标 |
| 12 | delivery | `{OUT}/delivery_report.md` | `UvmDeliveryChecker`：`## 结论`、数字与最终回执一致 |

## 已知限制（P2）

- `UvmRun`（远端 SSH 调 gsim）尚未接入，P3 实现；本阶段回执由测试/样例提供。
- `tests[]` 可能按完成顺序排列（gsim 现状），Checker 只给 warning。
- 回执指纹（源码哈希绑定）留到 P3。

> AI生成
