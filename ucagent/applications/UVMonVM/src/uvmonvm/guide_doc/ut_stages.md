# uvmonvm:uvm-ut 阶段指南（P3）

工作区根目录 = 项目根（adopt 模式）：`digital/project.cshrc`、`digital/dv/...`。交付文档写 `{OUT}`（默认 `ai-docs/`）。
任务工作区通过 `prepare_workspace` 钩子以 **junction/symlink** 链接共享项目的 `digital/` 与 `ai-docs/`（不复制）；改 `digital/` 即改共享项目本身。

## 目录与文件列表（项目约定，作者 2026-12-31 澄清）

- `digital/dv/etc/env.f`：**UVM 相关**的 package / interface 等；新增 UVC（`<name>_package.sv`）必须加进去。
- `digital/dv/etc/tb.f`：**testbench** 相关文件（`tb_top` 或其他非 UVM 文件）。
- `digital/dv/etc/model.f`（可选）：模型文件列表；模型文件本身在 `digital/dv/models/`。
- 以上文件列表经 `digital/dv/sim.setup`（`DESIGN_FILES` / `DV_FILES` / `MODEL_FILES` 等）通知 gsim。
- **rtl.f 在 design 侧**：`digital/design/etc/rtl.f`、`digital/design/<block>/etc/rtl.f`（RTL 文件列表，项目自带；mcuplus 两者都有）。**`digital/dv/etc/rtl.f` 禁止新建**（见下文「设计文件与 rtl.f」）。模块级（block 名由**用户指定**）与 `design` 平级的 `rtl/` 放真实 RTL 文件；**项目没有 `rtl.f` 时不要自己创建**。
- **对目录结构有任何不确定：不要猜测、不要创造，直接问用户。**
- mcuplus 没有 spec/testplan 目录：不影响工作流——`spec` 作为输入放 `{OUT}/inputs/`（或用户给的路径），其余文档一律写 `{OUT}`。

## spec 输入

- 有 spec：放 `{OUT}/inputs/`（或用户指定路径），在 `{OUT}/inputs_inventory.md` 的“## 输入清单”里写清来源路径。
- **没有 spec：允许从 RTL 推导，但要标 warning**——在 `inputs_inventory.md` 与 `spec_analysis.md` 里写明“规格来源：RTL 推导（无 spec，warning）”。

## 只读既有资产（adopt 就地模式，2027-01-01 加固）

改 `digital/` 就是改共享项目，所以**既有文件一律只读**：

- 不可修改/覆盖/删除：`digital/project.cshrc`、`digital/dv/sim.setup`、`digital/dv/script/**`、`digital/dv/uvc/_template/**`、既有 UVC（如 `uvc/mcuplus_uart_uvc/**`、`uvc/mcuplus_swd_uvc/**`）、既有 tests（`tests/hello_world`、`uart_capture_test`、`uart_trial_test`、`swd_test`）、`digital/dv/env/**`、`digital/dv/tb/**`、`digital/dv/cortexm0/**`、`digital/dv/regr/ai.lst`。
  - 工具层：已写入 `un_write_dirs`（对这些路径的 Edit/Replace/Delete 会被拒）。
  - 门禁层：`preflight` 把基线 sha256 记到 `.ucagent/uvmonvm_protected.json`；之后任何阶段 Checker 都会比对，改了/删了就 FAIL（`protected file was modified/missing`）。
- 只能**追加**行：`digital/dv/etc/env.f`、`digital/dv/etc/tb.f`（原有行丢失会 FAIL：`lost existing entries`）。
- `digital/dv/etc/` 下不得新增文件（`model.f` 只有在项目本来就有 `digital/dv/models/` 时才有意义；**`rtl.f` 禁止新建**，见下节）。
- **只允许新增**：`digital/dv/uvc/<new>_uvc/**`（按 `_template/rename.csh` 复制改名，xwing→新名字）、`digital/dv/tests/<new>/**`、`digital/dv/regr/ai_<时间戳>.lst`。

## 设计文件与 rtl.f（2027-01-01 规则）

### 规则 ⑬ dv/etc 下禁止新建 rtl.f；design 文件经 sim.setup 加入

- `rtl.f` 是**设计侧自带**的文件列表：`digital/design/etc/rtl.f`、`digital/design/<block>/etc/rtl.f`（例如 mcuplus 的 `design/etc/rtl.f` 与 `design/top/etc/rtl.f`，`dv/sim.setup` 里已有 `DESIGN_FILES: -f $DIG_ROOT/etc/rtl.f`）。
- **`digital/dv/etc/rtl.f` 一律不得新建**：design 侧有没有 `rtl.f` 都不允许；尤其若 `design/**/etc/rtl.f` 不存在，`dv/etc` 下也不允许创建 `rtl.f`。
  - 门禁：`protection.check()` 会对新建的 `digital/dv/etc/rtl.f` 报 `forbidden new file: digital/dv/etc/rtl.f ...`（既有的 `digital/dv/etc/` 白名单检查也仍然生效）。
  - 文件工具删不掉文件时，一旦误建就会卡住：请**直接让用户删掉**，不要反复用 `DeleteTextLines` 折腾。
- 要把 `design` 目录下的设计文件加入仿真过程，推荐**在 `digital/dv/sim.setup` 里用 `DESIGN_FILES`**：
  - `DESIGN_FILES: -f <design 目录或子目录下 etc 目录里的其他 .f 列表>`（例如 `DESIGN_FILES: -f $DIG_ROOT/top/etc/rtl.f`）；
  - `DESIGN_FILES: <design 目录或子目录下的 rtl 文件>`（例如 `DESIGN_FILES: $DIG_ROOT/top/rtl/mcuplus_top.sv`）。
  - `dv/sim.setup` 是只读资产（`un_write_dirs` + sha256 基线）：需要改时**告诉用户**，不要自己改。

### 规则 ⑭ 往 sim.setup 加 design 文件之前先看 gsim 是否已经跑通过

- 在 `dv/sim.setup` 里加入 `design` 下的文件**之前**，先看是否已有 **status=pass 的 gsim 单测（single）或回归（regression）回执**（`{OUT}/receipts/` 下 `compile/smoke/case_run/...` 的 `result.json`）。
- 只要 gsim 曾经跑通过一次单测或回归，就认为 **design 目录下的文件大概率已经加入了仿真过程**：不要再往 `sim.setup` 加 design 文件，也不要把编译失败归因于“缺设计文件”，而应按回执日志找真实原因。
- 只有从未通过过、且日志明确显示缺少 design 文件时，才建议用户用上面的 `DESIGN_FILES` 写法加入。

## “可仿真的代码”判定（env_generate / compile 门禁）

- 生成的 `<name>_package.sv` 必须是真实 UVM：`package <name>_package;` + `import uvm_pkg::*;` + `` `include "uvm_macros.svh" ``；至少一个 `class ... extends uvm_*`。
- 新 test 必须是 `class ... extends uvm_test`。
- 反例（会被 `UvmTemplateChecker` 判 FAIL）：空 package / `import uvm_package;`、非 UVM 的 `tb_top`（普通 module 调 `env.run()`）、把 `sim.setup` 改成站点路径、模板名 `xwing_*` 未替换。
- **env_generate 阶段本身要求 compile 回执**：`UvmRun(mode='single', test='<可编译的 test，如 hello_world>', receipt_name='compile')` 且 `compile_ok=true`（回执指纹需与当前源码一致）——写不出能编译的环境就过不了本阶段。
- 改动任何 `.sv`/`.f` 后要重跑 UvmRun（指纹 stale 检查）。

## 新用例的回归列表（case_write 之后，case_run 之前）

- 本轮新写/修改的 test 必须登记到 `digital/dv/regr/` 下的**新列表文件** `ai_<时间戳>.lst`（文件名自起，如 `ai_20261231_1600.lst`；不要改已有的 `ai.lst` 等旧列表）。
- 每行格式：`<test> : default=N`（N 为该 case 的重复次数，由你决定且 >= 1；group 统一用 `default`）。
- 之后 `UvmRun(mode='regression', regr_list='ai_<时间戳>.lst', group='default', cov=True, receipt_name=...)` 用这个新列表跑回归/覆盖/最终回归。
- 门禁 `UvmRegrListChecker`（挂在 `case_run`）：`{OUT}/test_plan.md` 里 `- TC-n <test>` 的每个 test 都必须在新的 `ai_<时间戳>.lst` 里出现、带 `default` 组、repeat >= 1，且 `digital/dv/tests/**/<test>.sv` 存在。

## 工具

### UvmRun（在远端 VM 上跑 gsim，自动归档回执）

- 参数：`mode`（`single`｜`regression`）、`test`（single 必填）、`regr_list`/`group`（regression 必填，`group` 要与 `digital/dv/regr/<list>` 的分组一致）、`block`（模块级目录名，由用户指定；空=顶层）、`cov`（`-cov -cm`）、`wave`（`-w`）、`clean`（`-c`）、`seed`（`-s`）、`timeout_s`（默认 1200）、`receipt_name`（`compile`｜`smoke`｜`case_run`｜`coverage`｜`final_regression`；缺省 single→`smoke`，regression→`case_run`）、`save`（默认 true）。
- 值不得以 `-` 开头。配置来自 Web `/remote/` 页保存的 `~/.ucagent/remote.json`；`linux_path` 缺省 `/home/<host 用户>/projects/<PRJ_NAME>`。
- 回执写到 `{OUT}/receipts/<receipt_name>/`：`result.json`、`latest_sim.log`（有则）、`grievous.log`（有则）、`receipt.json`（含 `run_id`、`input_fingerprint`、`rtl_fingerprint`、`dv_fingerprint`）。**同名覆盖**（重跑前会清掉该目录旧回执文件，失败不会留旧回执）。
- 示例：`UvmRun(mode='single', test='hello_world', receipt_name='compile')`（编译/冒烟都用 single）；`UvmRun(mode='single', test='hello_world', receipt_name='smoke')`；`UvmRun(mode='regression', regr_list='ai.lst', group='A', cov=True, receipt_name='case_run')`（只有回归类才用 regression）。
- 返回：`{ok, run_id, receipt, result_review{ok,issues,warnings,summary}, stdout_tail, ...}`；失败带 `error_code/error/next_action`。

### UvmResult（只读查看回执）

- `UvmResult(action='list')`：列出 `{OUT}/receipts/**/result.json`，每项带 `kind/status/coverage/run_id/created_at/stale`。
- `UvmResult(action='show', receipt='{OUT}/receipts/smoke/result.json')`：结构复核（issues/warnings）+ 摘要 + `receipt_meta`（run_id/args/fingerprints…）+ `stale`。
- 它只读，不重跑 gsim，不决定通过与否（通过与否由阶段 Checker 判）。

## 回执与判定（唯一数字来源）

- 通过判定：`status == "pass"`（`warn`/`error` 不算过）且 `compile_ok=true`、`sim_done=true`；并从 `latest_sim.log` 核对 `UVM_ERROR=0`、`UVM_FATAL=0`、出现 `TEST_DONE`/`test_done`。
- 覆盖率达标：`coverage.enabled=true` 且 `coverage.overall_percent(SCORE) >= 100`（**硬门槛**；未达标如实记录，不要伪造数字，不要自行 waive——waiver/exclude 机制暂为 TODO）。
- **指纹 stale 强校验**：回执目录里的 `receipt.json` 必须存在且 `input_fingerprint` 与当前源码（RTL + dv 验证代码，经 `sim.setup`/`project.cshrc`）一致；**改了任何 RTL/dv 文件后必须重跑 UvmRun**，否则 Checker 报 “stale receipt … rerun UvmRun”。
- 不手改回执。

## 阶段

| # | 阶段 | 产物 | 门禁（Checker） |
| --- | --- | --- | --- |
| 1 | preflight | `{OUT}/inputs_inventory.md` | `UvmPreflightChecker`：`project.cshrc`/`sim.setup`/`grievous.py`/`uvc/_template/rename.csh` 存在；清单有 `## 输入清单` |
| 2 | spec_analysis | `{OUT}/spec_analysis.md` | `UvmSpecChecker`：`## 功能点` 有 F-* 编号、`## 风险` |
| 3 | verification_plan | `{OUT}/verification_plan.md` | `UvmPlanChecker`：TP-*、CG-*，每个 F-* 在计划中被引用 |
| 4 | env_generate | `digital/dv/uvc/<name>_uvc/`、`etc/env.f` 追加、`tests/`、`{OUT}/receipts/compile/` | `UvmTemplateChecker`：模板派生、无 `xwing` 残留、env.f 引用、真实 UVM 包（uvm_pkg/uvm_macros/extends uvm_*）、uvm_test、**compile 回执 compile_ok=true**、受保护文件未变 |
| 5 | compile | `{OUT}/receipts/compile/` | `UvmCompileChecker`：回执合法 + 指纹一致 + `compile_ok=true` |
| 6 | smoke | `{OUT}/receipts/smoke/` | `UvmSmokeChecker`：pass/compile_ok/sim_done/UVM_ERROR=FATAL=0/test_done + 指纹一致 |
| 7 | case_plan | `{OUT}/test_plan.md` | `UvmCasePlanChecker`：`## 用例清单` 有 TC-* |
| 8 | case_write | `digital/dv/tests/<t>/<t>.sv` + `digital/dv/regr/ai_<时间戳>.lst` | `UvmCaseWriteChecker`：非空、有 class、无占位 |
| 9 | case_run | `{OUT}/receipts/case_run/` | `UvmCaseRunChecker`：回归回执合法、pass、指纹一致；`UvmRegrListChecker`：新列表 `ai_<时间戳>.lst` 覆盖 test_plan 全部 test（group=default、repeat≥1） |
| 10 | coverage_closure | `{OUT}/coverage_review.md` + `{OUT}/receipts/coverage/` | `UvmCoverageChecker`：overall_percent(SCORE)≥100、指纹一致，文档重述该数值 |
| 11 | final_regression | `{OUT}/receipts/final_regression/` | `UvmFinalRegressionChecker`：pass、覆盖达标、指纹一致 |
| 12 | delivery | `{OUT}/delivery_report.md` | `UvmDeliveryChecker`：`## 结论`、数字与最终回执一致、指纹一致 |

## 待办 / 限制

- **waiver / exclude 机制 = TODO**：覆盖率未达 100 时如何豁免（VCS vdCov/urg 风格 exclude 文件，或文档级 waiver + human check）后续阶段再定；目前硬门槛未达标就如实记录为未达标。
- `tests[]` 可能按完成顺序排列（gsim 现状），仅 warning。
- 新用例列表命名：`ai_<时间戳>.lst`（如 `ai_20261231_1600.lst`），group 用 `default`，repeat 次数由 agent 决定。
- `UvmRun` 远端依赖 Web `/remote/` 页的配置（`~/.ucagent/remote.json`）。

> AI生成