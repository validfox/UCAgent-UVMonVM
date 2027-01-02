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

- 不可修改/覆盖/删除：`digital/project.cshrc`、`digital/dv/sim.setup`、`digital/dv/script/**`、`digital/dv/uvc/_template/**`、既有 UVC（如 `uvc/mcuplus_uart_uvc/**`、`uvc/mcuplus_swd_uvc/**`）、既有 tests（`tests/hello_world`、`uart_capture_test`、`uart_trial_test`、`swd_test`）、`digital/dv/env/**`、`digital/dv/tb/**`、`digital/dv/cortexm0/**`、`digital/dv/regr/` 下所有既有 `.lst`（含 `ai.lst` 和项目提供的参考/示例列表，**不假定具体文件名**；preflight 的 sha256 基线自动保护它们）、`digital/dv/uvmonvm_project.yaml`（若存在）与 `digital/dv/coverage_waiver.yaml`（若存在）；这两个覆盖率配置文件即使不存在也**不得由 agent 创建**（只能由项目方配置）。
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

## env_generate 步骤（2027-01-02，面向 8B 小模型的逐步操作）

原则：**能用项目既有环境就绝不新建 UVC**（改 `dv/` 就是改共享项目，新建的 UVC 大概率没人用、也编译不进既有 `dv/env`）。

1. **先盘点（不要先写文件）**：`PathList` 看 `digital/dv/env/`、`digital/dv/uvc/`、`digital/dv/tests/`，`ReadTextFile` 读 `digital/dv/etc/env.f` 和 `dv/env/*_base_test.sv`、`dv/tests/<既有 test>/<test>.sv`。
2. **判定路线**：
   - **路线 A（复用既有环境，mcuplus 属于此类）**：`dv/env/` 已有 `*_package.sv` + `*_environment.sv` + `*_base_test.sv`（其中 `class <base_test> extends uvm_test`），或已有 `uvc/*_uvc`、既有 tests。→ **不要新建 UVC**、不要改 `dv/env/**`、不要改 `dv/etc/env.f`；只需**新建 1 个 test**。
   - **路线 B（仅当项目完全没有可复用 env/UVC）**：从 `digital/dv/uvc/_template/` 逐个复制改名生成 `dv/uvc/<new>_uvc/`：
     - 用 `ReadTextFile` 依次读 9 个模板文件 `xwing_interface.sv`、`xwing_sequence_item.sv`、`xwing_configuration.sv`、`xwing_driver.sv`、`xwing_sequencer.sv`、`xwing_monitor.sv`、`xwing_agent.sv`、`xwing_sequence_library.sv`、`xwing_package.sv`；
     - 用 `EditTextFile` 分别写到 `digital/dv/uvc/<new>_uvc/<new>_<part>.sv`（如 `xwing_driver.sv` → `<new>_driver.sv`），**把内容里所有 `xwing` 替换成 `<new>`**；
     - 在 `digital/dv/etc/env.f` **末尾追加**两行（只追加，不改原有行）：`+incdir+$DV_ROOT/uvc/<new>_uvc`、`$DV_ROOT/uvc/<new>_uvc/<new>_package.sv`。
     - 没有 shell 工具跑 `rename.csh`，就按上面“读一个 → 写一个”的方式逐个来；不要编辑 `_template/rename.csh` 本身。
3. **起新名字（避开已有目录）**：新 test 名/新 UVC 名不得与 `dv/tests/`、`dv/uvc/` 下已有目录重名（mcuplus 已有 `tests/{hello_world,uart_capture_test,uart_trial_test,swd_test}`、`uvc/{mcuplus_uart_uvc,mcuplus_swd_uvc}`）。先用 `PathList` 确认目标不存在；建议新 test 命名 `<feature>_top_test`（如 `uart_smoke_top_test`）。
4. **写新 test（只写在新目录）**：`CreateDirectory digital/dv/tests/<new_test>` → `EditTextFile digital/dv/tests/<new_test>/<new_test>.sv`：
   - 路线 A：`class <new_test> extends <base_test>;`（如 `mcuplus_base_test`），带 `uvm_component_utils(<new_test>)`、`function new(string name="<new_test>", uvm_component parent=null); super.new(name, parent); endfunction`、至少一个 phase 方法（`main_phase`/`run_phase`，抄 `hello_world.sv` 的骨架最稳）；
   - 路线 B：`class <new_test> extends uvm_test;`；
   - 不留 `TODO/待补充` 之类占位；不要从 `ai-docs/` 抄 `.sv`。
5. **写入被拒时不要重试同一路径**：`EditTextFile`/`CreateDirectory` 返回 `not allowed to write ... no-write entry` 说明目标是受保护既有资产 → 立刻改到**尚不存在的新目录**（`dv/tests/<new>/` 或 `dv/uvc/<new>_uvc/`）；不要原路径重试、不要把内容挪到 `ai-docs/`；需要改只读文件就停下告诉用户。
6. **ai-docs 只放文档与回执**：`{OUT}` 下只能写 `.md`；`{OUT}/receipts/**` 只由 `UvmRun` 生成 json/log，**禁止在 `ai-docs` 下写任何 `.sv/.v/.svh/.f`**（门禁会报 `unexpected source file under ai-docs/receipts`）。
7. **编译校验**：`UvmRun(mode='single', test='hello_world', receipt_name='compile')`（`hello_world` 等项目自带且可编译的 test），**不要传 `block`**（顶层项目 block 为空；UVC 名/环境名/test 名都不是 block），确认 `compile_ok=true` 且 `{OUT}/receipts/compile/result.json` 存在；失败看 `latest_sim.log`，不改既有文件、不新建 `dv/etc/rtl.f`（规则 ⑬⑭）。

## “可仿真的代码”判定（env_generate / compile 门禁）

- 生成的 `<name>_package.sv` 必须是真实 UVM：`package <name>_package;` + `import uvm_pkg::*;` + `` `include "uvm_macros.svh" ``；至少一个 `class ... extends uvm_*`。
- 新 test 必须是 `class ... extends uvm_test`，或 `extends` 项目既有 base test（该 base test 自身（可传递）`extends uvm_test`，例如 mcuplus 的 `mcuplus_base_test`）。
- 反例（会被 `UvmTemplateChecker` 判 FAIL）：空 package / `import uvm_package;`、非 UVM 的 `tb_top`（普通 module 调 `env.run()`）、把 `sim.setup` 改成站点路径、模板名 `xwing_*` 未替换。
- **env_generate 阶段本身要求 compile 回执**：`UvmRun(mode='single', test='<可编译的 test，如 hello_world>', receipt_name='compile')` 且 `compile_ok=true`（回执指纹需与当前源码一致）——写不出能编译的环境就过不了本阶段。
- 改动任何 `.sv`/`.f` 后要重跑 UvmRun（指纹 stale 检查）。

## 带处理器的项目（SoC）：档案、固件与 C-SV 交互（2027-01-02）

有些项目带 CPU（例：mcuplus 是 Cortex-M0），一个 test 往往由 `digital/dv/tests/<test>/<test>.sv` 和同目录 `src_mcu0/main.c` 两部分组成；有些项目没有处理器（纯 RTL）。uvmonvm 不靠猜，而用「项目档案 + 交互说明 + 门禁」处理这种差异。**动手写 SoC 用例前先读 `guide_doc/hello_world_c_sv.md`**：mcuplus `hello_world` 示例的逐行解读（C 固件 + SV test 怎么写、握手怎么配对、日志时间轴、常见坑）。

### 1. 项目档案 `digital/dv/uvmonvm_project.yaml`（用户/项目提供，只读）

优先级：**项目文件 > 自动探测 > 默认 RTL-only**。文件存在时 preflight 记录 sha256 基线保护，agent 不得改。示例（mcuplus 的值）：

```yaml
schema_version: 1
project_kind: soc            # soc | rtl_only
processor:
  arch: arm                  # arm | riscv | other | none
  core: cortex-m0
  toolchain: arm-none-eabi-gcc
  cores: 1
  firmware:
    test_subdir: src_mcu{index}   # 相对 digital/dv/tests/<test>/
    main_file: main.c
    default_main: digital/dv/script/default_main.c
    build_hook: pre_sim_cmd
uvm_c:
  interaction_doc: inputs/uvm_c_interaction.md   # 相对 {OUT}
  mechanism: tb_channel
  c_api: [wait4tb, sync2tb, info]
  sv_api: [wait_for_sync, send_sync, wait_for_main]
  reference_tests: [hello_world, uart_trial_test]
```

- 没有档案文件时自动探测：`sim.setup` 的 `PRE_SIM_CMD` 且带 `makefile`/`gcc`、`dv/script/default_main.c`、`dv/tests/**/src_mcu*/main.c`、`script/makefile` 中出现 `arm-none-eabi`/`riscv` → `soc` + 对应 arch；都没有 → `rtl_only`。有疑问问用户，不要猜。
- `project_kind: rtl_only` 时下面的固件规则、交互说明、C/SV 分工都不启用（纯 SV 流程）。

### 2. 交互说明 `{OUT}/inputs/uvm_c_interaction.md`（SoC 项目 preflight 门禁）

用户提供则直接读、不要改；没有则由 agent 读档案与参考测试后写。必须含三节（`UvmPreflightChecker` 检查）：

- `## 固件与构建`：固件路径规则（`tests/<test>/src_mcu0/main.c`）、默认固件 `dv/script/default_main.c`、构建流程（`sim.setup` 的 `PRE_SIM_CMD`：复制 `main.c` → `$run_dir/main0.c` → 工具链 `make -f dv/script/makefile` → `image_0.hex` / `rom_code_0.axf`；无工具链时退化为 `warning_main.*`）；
- `## C-SV 交互`：机制与 API 对照、同步 id、打印与检查（`info()` → 日志 `[msgmon]`）、多核编号；
- `## 分工规则`：C 放什么、SV 放什么、同步约定、可参考的既有测试。

mcuplus 已确认的事实（写文档时以此为准）：C 端 `wait4tb(id)` / `sync2tb(id)` / `info()`（`dv/cortexm0/c/*.c`、`message.c`）↔ SV 端 `wait_for_sync(id)` / `send_sync(id)` / `wait_for_main()`（`mcuplus_base_test`）。以 `hello_world` 为例：`main.c` 先 `wait4tb(100)` → `sync2tb(100)` → `wait4tb(100)`，`hello_world.sv` 对应 `send_sync(100)` → `wait_for_sync(100)` → `send_sync(100)` → `wait_for_main()`。**`hello_world` 的逐行解读、握手配对表、日志时间轴与"照抄改法"见 `guide_doc/hello_world_c_sv.md`（写 SoC test 前必读）。** 同步 id 只能用 `dv/env/mcuplus_environment.sv` 里已注册的 `100/101/102`（1025 是 mainDone 专用），不要发明新 id。

### 3. 固件规则（门禁生效）

- 路径：`digital/dv/tests/<test>/src_mcu0/main.c`，与 `<test>.sv` 同级（gsim 里 `$case_dir = dirname(test_path)`；`sim.setup` 按 `$case_dir/src_mcu0` 找固件）。
- **不写 `src_mcu0` 时 gsim 用 `dv/script/default_main.c`**：内容只有 `info("hello from default main.c"); mainDone;`，**没有任何 sync 握手**。SV 若调 `wait_for_sync/send_sync/wait_for_main` 会一直等到超时（看起来像环境坏了，其实是没有固件）。
- **同步 id 只能用已注册的**：`dv/env/mcuplus_environment.sv` 的 `talk_subenv.build_phase` 里 `corsync.register(100/101/102)`（100/101/102 可用；1025=mainDone、1024=rstDone 专用）。用了未注册 id 会报 `uvm_error`「sync channel N not registered」且消息根本不发出去；`mcuplus_environment.sv` 是只读资产改不了 → 新 test 复用 100/101/102，不要发明新 id。同一 id 可多次握手（按顺序配对）。
- 门禁（`UvmTemplateChecker`（env_generate）、`UvmCaseWriteChecker`（case_write），仅 SoC 项目）：SV 里出现档案 `uvm_c.sv_api` 的握手 API → 同目录必须有 `src_mcu0/main.c` 且非空、无占位；固件文件存在时也检查非空/无占位。不用握手的纯 SV test 可以不写固件。
- 只读：既有 tests（含其 `src_mcu0/main.c`）是受保护资产；只能在**新建** test 目录里写自己的固件。
- 编译诊断：gsim 的 `make` 把 gcc 输出重定向到 run_dir 的 `gcc_0.log`；`UvmRun` 归档回执时会一并拉回 `{OUT}/receipts/<name>/gcc_0.log`（有则归档），固件编译失败先看它。

### 4. C/SV 分工（case_plan 门禁 `## C/SV 分工`）

| 放 C 固件（CPU 视角） | 放 SV testbench（TB 视角） |
| --- | --- |
| 启动/复位后配置寄存器、开中断、外设驱动、等待硬件事件、应用级软件流程、需要 CPU 执行且跨微秒以上的时序 | 外部 agent 激励与响应（UART/SWD 等）、monitor/scoreboard、force/backdoor 注入、寄存器/内存检查、covergroup/assertion、同步给固件的 `send_sync/wait_for_sync` |

SoC 项目的 `{OUT}/test_plan.md` 必须加一节，每个 TC 一行：

`- TC-1 <test>：C(固件) <做什么>；SV(TB) <做什么>；同步 <C API(id) ↔ SV API(id)>；检查点 <检查什么>`

`UvmCasePlanChecker` 会检查 `## C/SV 分工` 存在、覆盖所有 TC-*、明确写出 C 和 SV 两侧。

### 5. 8B 模型策略：先复制再改

- 优先从 `uvm_c.reference_tests`（mcuplus：`hello_world`、`uart_trial_test`）里选最接近的既有 test，**同时复制 `<test>.sv` 与 `src_mcu0/main.c` 到新目录**（新目录名不能与既有重名），只改最小内容：同步 id（只能用 100/101/102）、等哪个寄存器/值、打印文案；具体改法见 `guide_doc/hello_world_c_sv.md` 第 5 节；
- 不从零设计固件架构、不用 `default_main.c` 配带握手的新 test、不改既有 tests；
- 新 test 若只做纯 SV 侧行为（如 SWD agent 驱动，无需 CPU 固件），SV 不要调用握手 API，也就不需要 `src_mcu0`。

## 新用例的回归列表（case_write 之后，case_run 之前）

- 本轮新写/修改的 test 必须登记到 `digital/dv/regr/` 下的**新列表文件** `ai_<时间戳>.lst`（文件名自起，如 `ai_20261231_1600.lst`；不要改已有的 `ai.lst` 或项目提供的参考列表）。
- **全量覆盖**：新列表必须列出项目**全部 test**（`digital/dv/tests/` 下所有既有 + 新增的“目录名=文件名=类名”用例），不是只写本轮新增的那 1 行。
- **逐行差异化 repeat**：每行格式 `<test> : default=N`（`test` 是不含路径的纯标识符，N >= 1 整数，group 统一用 `default`）。**同一个列表里不同 test 可以写不同的 N**，gsim `f_gen_regr_list` 会逐行累加 `default=N`，`UvmRun` 回归不带 `-repeat`，因此每行次数精确生效。建议按测试性质取值（不依赖任何项目是否提供示例列表）：

```
hello_world             : default=1    # 冒烟/基线
uart_smoke_top_test     : default=2    # 功能/接口
uart_stress_test        : default=10   # 压力/稳定性/随机/长时
```

- **参考既有列表（可选，不假定文件名）**：preflight 扫描 `digital/dv/regr/*.lst`；若项目提供了参考列表（如 `ai.lst`、`example.lst` 或任何其它名字），读取其分组与 repeat 习惯，新列表对同一 test 的 `default` 次数**不得低于**参考值（可以更高）；若项目没有任何参考列表，则按上面的通用准则决定。
- 之后 `UvmRun(mode='regression', regr_list='ai_<时间戳>.lst', group='default', cov=True, receipt_name=...)` 用这个新列表跑回归/覆盖/最终回归。
- 门禁：`UvmCaseWriteChecker`（`case_write`）与 `UvmRegrListChecker`（`case_run`）都会校验新列表的语法、全量覆盖所有既有+新增 test、不低于参考列表的 repeat；`UvmRegrListChecker` 另外要求 `{OUT}/test_plan.md` 里 `- TC-n <test>` 的每个 test 都在新列表中、带 `default` 组、repeat >= 1，且 `digital/dv/tests/**/<test>/<test>.sv` 存在。

## 工具

### UvmRun（在远端 VM 上跑 gsim，自动归档回执）

- 参数：`mode`（`single`｜`regression`）、`test`（single 必填，且必须是 `digital/dv/tests/<test>/<test>.sv` 下已存在的 test 名）、`regr_list`/`group`（regression 必填，`group` 要与 `digital/dv/regr/<list>` 的分组一致）、`block`（模块级目录名，由用户指定；**顶层项目不传 block**，空=顶层；不要把 UVC/环境/test 名当 block 填，否则 gsim 会因 `-b <不存在的 block>` 立刻失败）、`cov`（`-cov -cm`）、`wave`（`-w`）、`clean`（`-c`）、`seed`（`-s`）、`timeout_s`（默认 1200）、`receipt_name`（`compile`｜`smoke`｜`case_run`｜`coverage`｜`final_regression`；缺省 single→`smoke`，regression→`case_run`）、`save`（默认 true）。
- 值不得以 `-` 开头。配置来自 Web `/remote/` 页保存的 `~/.ucagent/remote.json`；`linux_path` 缺省 `/home/<host 用户>/projects/<PRJ_NAME>`。
- 回执写到 `{OUT}/receipts/<receipt_name>/`：`result.json`、`latest_sim.log`（有则）、`grievous.log`（有则）、`gcc_0.log`（有则，SoC 固件编译日志）、`receipt.json`（含 `run_id`、`input_fingerprint`、`rtl_fingerprint`、`dv_fingerprint`）。**同名覆盖**：重跑前旧回执文件会移到 `<receipt_dir>/.previous/` 保留（不是删除）；失败的重跑会在回执目录写 `failed_run.json`（失败原因 + 本次参数）。`{OUT}/receipts/**` 由 UvmRun 独占写入（工具层禁写 + Checker 检查），agent 不得在其中创建/修改任何文件。
- **失败恢复（2027-01-02）**：`UvmRun` 返回 `changed_since_last_success`（与上次成功调用的参数 diff）与 `previous_receipt_dir`（上一次成功回执的位置）时，先按 diff 回退参数（顶层项目通常是去掉 `block`），原样重跑同一命令即可恢复回执；**不要**改其它参数碰运气、不要手写回执。传了不存在的 `block` 会被工具直接拒绝（`UNKNOWN_BLOCK`），与上次失败完全相同的重跑也会被拒绝（`IDENTICAL_FAILED_RETRY`）。
- 示例：`UvmRun(mode='single', test='hello_world', receipt_name='compile')`（编译/冒烟都用 single）；`UvmRun(mode='single', test='hello_world', receipt_name='smoke')`；`UvmRun(mode='regression', regr_list='ai.lst', group='A', cov=True, receipt_name='case_run')`（只有回归类才用 regression）。
- 返回：`{ok, run_id, receipt, result_review{ok,issues,warnings,summary}, stdout_tail, ...}`；失败带 `error_code/error/next_action`。

### UvmResult（只读查看回执）

- `UvmResult(action='list')`：列出 `{OUT}/receipts/**/result.json`，每项带 `kind/status/coverage/run_id/created_at/stale`。
- `UvmResult(action='show', receipt='{OUT}/receipts/smoke/result.json')`：结构复核（issues/warnings）+ 摘要 + `receipt_meta`（run_id/args/fingerprints…）+ `stale`。
- 它只读，不重跑 gsim，不决定通过与否（通过与否由阶段 Checker 判）。

## 回执与判定（唯一数字来源）

- 通过判定：`status == "pass"`（`warn`/`error` 不算过）且 `compile_ok=true`、`sim_done=true`；并从 `latest_sim.log` 核对 `UVM_ERROR=0`、`UVM_FATAL=0`、出现 `TEST_DONE`/`test_done`。
- 覆盖率达标：`coverage.enabled=true` 且 `coverage.overall_percent(SCORE) >= 目标值`。目标默认 100；项目可在 `digital/dv/uvmonvm_project.yaml` 配置：
  - `coverage.target: <0-100>`：把目标调低（如 80），达标线随之变化（preflight 时读取，在 journal 记录）。
  - `coverage.waiver_file: <路径>`（默认 `digital/dv/coverage_waiver.yaml`）：项目方提供的**已批准 waiver**，内容须为 YAML mapping：`approved: true`、`reason: <豁免理由>`、`gap: <可接受的最低覆盖>`（coverage >= gap 即放行）。放行时 Checker 在回执校验结果里标注 `waiver`，agent 在 `coverage_review.md` 引用其批准信息。
  - 这两个文件都是**项目只读资产**：agent 不得创建/修改；两者都没有时未达标就如实记录缺口，等待用户处理，不要兜圈重试。
- **指纹 stale 强校验**：回执目录里的 `receipt.json` 必须存在且 `input_fingerprint` 与当前源码（RTL + dv 验证代码，经 `sim.setup`/`project.cshrc`）一致；**改了任何 RTL/dv 文件后必须重跑 UvmRun**，否则 Checker 报 “stale receipt … rerun UvmRun”。
- 不手改回执。

## 阶段

| # | 阶段 | 产物 | 门禁（Checker） |
| --- | --- | --- | --- |
| 1 | preflight | `{OUT}/inputs_inventory.md`（SoC 另有 `{OUT}/inputs/uvm_c_interaction.md`） | `UvmPreflightChecker`：`project.cshrc`/`sim.setup`/`grievous.py`/`uvc/_template/rename.csh` 存在；清单有 `## 输入清单`；SoC（profile 声明或自动探测）另要求 `uvm_c_interaction.md` 含 `## 固件与构建`/`## C-SV 交互`/`## 分工规则` |
| 2 | spec_analysis | `{OUT}/spec_analysis.md` | `UvmSpecChecker`：`## 功能点` 有 F-* 编号、`## 风险`；`{OUT}/inputs/spec.md`（项目方权威规格，只读）存在时，其 P0 条目必须逐条在 F-* 行标注映射（如 `F-1 (P0-1)`，缺 P0 阻断）、P1 缺失给 warning、P2 可选 |
| 3 | verification_plan | `{OUT}/verification_plan.md` | `UvmPlanChecker`：TP-*、CG-*，每个 F-* 在计划中被引用 |
| 4 | env_generate | `digital/dv/tests/<new_test>/`（复用既有环境时只加新 test）；或 `digital/dv/uvc/<new>_uvc/` + `etc/env.f` 追加；`{OUT}/receipts/compile/` | `UvmTemplateChecker`：UVC 目录（复用既有或按模板派生）、无 `xwing` 残留、env.f 引用、真实 UVM 包（uvm_pkg/uvm_macros/extends uvm_*）、test（`extends uvm_test` 或既有的 `extends <base_test>`）、**compile 回执 compile_ok=true**、受保护文件未变、`{OUT}/receipts/**` 下无 `.sv/.f`；SoC 项目握手 SV 必须有固件 |
| 5 | compile | `{OUT}/receipts/compile/` | `UvmCompileChecker`：回执合法 + 指纹一致 + `compile_ok=true` |
| 6 | smoke | `{OUT}/receipts/smoke/` | `UvmSmokeChecker`：pass/compile_ok/sim_done/UVM_ERROR=FATAL=0/test_done + 指纹一致 |
| 7 | case_plan | `{OUT}/test_plan.md` | `UvmCasePlanChecker`：`## 用例清单` 有 TC-*；SoC 项目另要求 `## C/SV 分工` 覆盖全部 TC 并写明 C 与 SV 侧 |
| 8 | case_write | `digital/dv/tests/<t>/<t>.sv`（SoC 可带 `src_mcu0/main.c`）+ `digital/dv/regr/ai_<时间戳>.lst`（全量覆盖，逐行差异化 repeat） | `UvmCaseWriteChecker`：非空、有 class、无占位；SoC 项目 SV 用握手 API 时必须有同目录 `src_mcu0/main.c`（非空/无占位）；新列表覆盖全部既有+新增 test 且不低于既有参考列表 repeat |
| 9 | case_run | `{OUT}/receipts/case_run/` | `UvmCaseRunChecker`：回归回执合法、pass、指纹一致；`UvmRegrListChecker`：新列表 `ai_<时间戳>.lst` 覆盖 test_plan 全部 test 与项目全部既有+新增 test（group=default、repeat≥1、不低于参考列表 repeat） |
| 10 | coverage_closure | `{OUT}/coverage_review.md` + `{OUT}/receipts/coverage/` | `UvmCoverageChecker`：overall_percent(SCORE)≥目标（默认 100，项目可配 coverage.target / coverage_waiver）、指纹一致，文档重述该数值 |
| 11 | final_regression | `{OUT}/receipts/final_regression/` | `UvmFinalRegressionChecker`：pass、覆盖达标（同上目标/waiver 规则）、指纹一致 |
| 12 | delivery | `{OUT}/delivery_report.md` | `UvmDeliveryChecker`：`## 结论`、数字与最终回执一致、指纹一致 |

## 待办 / 限制

- **覆盖率可控出口（2027-01-02 落地）**：`coverage.target`（项目可配目标）与 `coverage_waiver.yaml`（项目批准的豁免，`approved/reason/gap`）见「回执与判定」一节；agent 无权创建/修改这两个文件。
- `tests[]` 可能按完成顺序排列（gsim 现状），仅 warning。
- 新用例列表命名：`ai_<时间戳>.lst`（如 `ai_20261231_1600.lst`），group 用 `default`，必须全量覆盖所有 test，每个 test 的 repeat 可不同（按性质取值，且不低于项目既有参考列表）。
- `UvmRun` 远端依赖 Web `/remote/` 页的配置（`~/.ucagent/remote.json`）。

> AI生成