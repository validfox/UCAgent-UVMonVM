# UVMonVM（`uvmonvm`）— UCAgent 的 UVM 验证工作流

`uvmonvm` 是 UCAgent 的默认（唯一内置）应用：按项目的 `dv/` 目录约定和 gsim（`dv/script/grievous.py`）wrapper 做 UVM 单元验证。

- 工作流：`uvmonvm:uvm-ut`（12 个阶段：preflight → spec_analysis → verification_plan → env_generate → compile → smoke → case_plan → case_write → case_run → coverage_closure → final_regression → delivery）
- 工作区约定（adopt 模式）：workspace 根目录 = 项目根（含 `digital/project.cshrc`、`digital/dv/...`），文档写到 `{OUT}` = `ai-docs/`
- 回执：gsim 的 `result.json`（schema v1）归档在 `{OUT}/receipts/<name>/result.json`（同目录可带 `latest_sim.log`、`grievous.log`）
- 通过标准：`status == "pass"`（`WARN` 不算过）+ 日志 `UVM_ERROR=0`、`UVM_FATAL=0`、`test_done`；覆盖率达标线 `overall_percent(SCORE)=100`
- 源码态使用：`ucagent --validate-plugin ./ucagent/applications/UVMonVM`、`ucagent --list-apps`
- 测试：`python -m pytest ucagent/applications/UVMonVM/tests -q`

> 当前为 P2 骨架：阶段/Checker/回执校验与样例走查已可用；远端 gsim 的 `UvmRun` 工具在 P3 接入。

> AI生成
