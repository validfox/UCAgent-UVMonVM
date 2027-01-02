# hello_world 示例解读：C 固件与 UVM 测试怎么配合（2027-01-02）

给 agent 的参考读物。`digital/dv/tests/hello_world/` 是 mcuplus 里最小的完整用例：一个 UVM test（`hello_world.sv`）+ 一份 C 固件（`src_mcu0/main.c`）。写新的 SoC 用例前先读这份，再对照 `guide_doc/ut_stages.md` 的「带处理器的项目（SoC）」一节。下面的内容都已按 mcuplus 源码与回执日志核对过。

## 0. 一句话流程

```
UvmRun(mode="single", test="hello_world")
  ├─ gsim 编译 RTL + UVM 环境（uvm-1.1 由 VCS 提供，项目不写 UVM 库）
  ├─ sim.setup 的 PRE_SIM_CMD：把 tests/hello_world/src_mcu0/main.c 复制成 $run_dir/main0.c
  │   用 dv/script/makefile + arm-none-eabi-gcc 编译成 rom_code_0.axf / image_0.hex
  └─ VCS 跑 simv +UVM_TESTNAME=hello_world
       SV: send_sync(100) ──► C: wait4tb(100) 放行固件
       C:  info("...") ──────► 日志里出现 UVM_INFO main0.c(N) ... [msgmon] ...
       C:  sync2tb(100) ────► SV: wait_for_sync(100)
       SV: send_sync(100) ──► C: wait4tb(100)
       C:  main() 返回 → _exit() 自动发 mainDone(1025) ──► SV: wait_for_main()
       SV: drop_objection → 结束
```

## 1. 两个文件在哪里、怎么被用

| 文件 | 作用 | 谁读它 |
| --- | --- | --- |
| `digital/dv/tests/hello_world/hello_world.sv` | UVM test，类名 `hello_world` | VCS（`+UVM_TESTNAME=hello_world` 按类名找 test） |
| `digital/dv/tests/hello_world/src_mcu0/main.c` | CPU 固件（C 入口 `int main(void)`） | gsim 的 `PRE_SIM_CMD` 复制成 `$run_dir/main0.c` 后用 `dv/script/makefile` 编译 |

- 固件目录名 `src_mcu0` 相对 `tests/<test>/`（多核时第 N 核是 `src_mcuN`，`<test>.sv` 同目录;gsim 里 `$case_dir = dirname(test_path)`）。
- **不写 `src_mcu0/main.c` 时** gsim 用 `dv/script/default_main.c`，它只做 `info("hello from default main.c");` 然后返回（`_exit()` 发 mainDone），**没有任何 sync 握手**。所以 SV 里调了 `wait_for_sync/send_sync/wait_for_main` 而没写 `src_mcu0/main.c`，会一直等到超时（看着像环境坏了）。
- 固件编译错误写到 `$run_dir/gcc_0.log`，`UvmRun` 会归档到 `{OUT}/receipts/<name>/gcc_0.log`（有则）。固件编不过时先看它。

## 2. SV 侧：`hello_world.sv` 逐段读（30 行，全部骨架都在这里）

```systemverilog
class hello_world extends mcuplus_base_test;      // ① 继承项目的 base test
    `uvm_component_utils(hello_world)             // ② 注册到 UVM factory

    function new(string name="hello_world", uvm_component parent=null);
        super.new(name, parent);                  // ③ 类名 = 目录名 = 默认 name
    endfunction: new

    virtual task main_phase(uvm_phase phase);     // ④ 用 main_phase（不是 run_phase）
        phase.raise_objection(this, "raise_objection");   // ⑤ 反对权包住全用例
        super.main_phase(phase);                  // ⑥ 照 hello_world 保留（基类未重写，空调用，无害）
        `uvm_info(get_name(), "Hello World!", UVM_LOW)
        #50000ns;                                 // ⑦ 等复位/启动稳定

        send_sync(100);                           // ⑧ TB → C：放行固件 wait4tb(100)
        `uvm_info(get_name(), "send_sync(100)", UVM_LOW)
        wait_for_sync(100);                       // ⑨ 等 C 的 sync2tb(100)
        `uvm_info(get_name(), "wait_for_sync(100)", UVM_LOW)
        send_sync(100);                           // ⑩ 再放行一次
        `uvm_info(get_name(), "send_sync(100)", UVM_LOW)
        wait_for_main();                          // ⑪ 等固件 main() 结束（mainDone）
        `uvm_info(get_name(), "wait_for_main()", UVM_LOW)

        #50000ns;
        `uvm_info(get_name(), "Goodbye World!", UVM_LOW)
        phase.drop_objection(this, "drop_objection");     // ⑫ 放反对权 → 用例结束
    endtask: main_phase
endclass: hello_world
```

要点：

- **必须 `extends mcuplus_base_test`**（`digital/dv/env/mcuplus_base_test.sv`，它自己是 `class mcuplus_base_test extends uvm_test`）。base test 里建好 `env`（`mcuplus_environment` → `talk_subenv0` → `corsync`/`msgmon`），并提供 4 个握手 task + `send2dut(value)` / `datafromdut(value)`。自己 `extends uvm_test` 从零写就没有这些 API，也没人连 corsync。
- **用 `main_phase`（项目惯例），照抄 `super.main_phase(phase)`**：`mcuplus_base_test` 本身没有重写 `main_phase`/`run_phase`（它只在 `build_phase` 里 `$timeformat` + 注册 report server + 建 `env`，并提供 4 个握手 task 与 `send2dut/datafromdut`）；`hello_world` 与 `uart_trial_test` 都用 `main_phase`，照抄即可，别改成 `run_phase` 另起一套。复位握手是 `wait_for_rst()`（C 侧 `rstDone` = `sync2tb(1024)`），这两份示例都没用到。
- 4 个握手 task（都在 base test 里，封装 `env.talk_subenv0.corsync.*`）：

| SV 侧 task | 方向 | C 侧配对 | 含义 |
| --- | --- | --- | --- |
| `send_sync(id)` | TB → 固件 | `wait4tb(id)` | TB 放行固件（固件在死等这个 id） |
| `wait_for_sync(id)` | 固件 → TB | `sync2tb(id)` | TB 等固件报来的节点信号 |
| `wait_for_main()` | 固件 → TB | `_exit()` 自动发 `mainDone`(id 1025) | 等固件 `main()` 返回 |
| （base test 另有 `send2dut(v)`/`datafromdut(v)`，走 data 通道，非必须） | | | |

- 顺序必须**和固件严格配对**：SV 的 `send_sync(N)` 对 C 的 `wait4tb(N)`；C 的 `sync2tb(N)` 对 SV 的 `wait_for_sync(N)`。哪边先反了就会一直等（仿真挂到超时/无 result.json）。
- **同步 id 只能用已经注册的**：`digital/dv/env/mcuplus_environment.sv` 的 `talk_subenv.build_phase` 里只有 `corsync.register(100/101/102)`（100/101/102 可用；1025 是 mainDone 专用，1024 是 rstDone）。用没注册的 id 会报 `uvm_error`「sync channel N not registered」且消息根本不发出去。`mcuplus_environment.sv` 是只读资产，改不了 → **新用例复用 100/101/102，不要发明新 id**；同一 id 可反复用（每次握手按先后顺序配一次）。

## 3. C 侧：`src_mcu0/main.c` 逐段读

```c
#include "CMSDK_CM0.h"      // 外设寄存器定义：CMSDK_UART0 / CMSDK_GPIO0 ...
#include "core_cm0.h"       // Cortex-M0 内核外设
#include "util.h"
#include "util_legacy.h"    // wait4tb / sync2tb / info / mainDone 等宏

int main(void) {
    volatile uint32_t data;
    info("hello from mcu 0");                 // ① 打印到仿真日志（[msgmon]）
    wait4tb(100);                             // ② 等 TB send_sync(100)
    data = HW32_REG(0x20000004);              // ③ 读 RAM 地址（HW32_REG：按地址读写 32bit）
    info("data is %0x", data);
    HW32_REG(0x20000004) = 0xdeadbeef;        // ④ 写 RAM
    data = HW32_REG(0x20000004);
    info("data is %0x", data);
    sync2tb(100);                             // ⑤ 报给 TB：wait_for_sync(100) 返回
    wait4tb(100);                             // ⑥ 再等 TB send_sync(100)
    // main() 返回后 C 运行库 _exit() 会自动发 mainDone（sync2tb(1025)），
    // 不必手写 mainDone（写了也只会重复一次，无害）
}
```

C 侧关键宏的底细（源码在 `digital/dv/cortexm0/c/`，只是用，不要改）：

| 用法 | 实际做什么 | 对应 SV |
| --- | --- | --- |
| `wait4tb(id)` | 宏 `call_from(_wait4tb, id)` → `TB->CHANNEL=2; while (TB->DATA != id);` 死等 | `send_sync(id)`（经 tbslv 送到 CPU 侧 `TB->DATA`） |
| `sync2tb(id)` | 宏：`TB->CHANNEL=2; TB->DATA=id;` 写一次就继续（不等） | `wait_for_sync(id)`（tbslv 收进 corsync 触发事件） |
| `info("...", ...)` | 宏 `call_from(_messagef, UVM_INFO, ...)`：走 TB 通道 1 写字符串/格式化打印字节流，交给 `MsgMonitor`（msgmon） | 仿真日志里出现 `UVM_INFO main0.c(N) @ ... [msgmon] <文本>` |
| `_exit()`（main 返回后自动调用） | 调 `mainDone`（= `sync2tb(1025)`）然后 semihosting 停 CPU | `wait_for_main()` |
| `HW32_REG(addr)` | 直接按绝对地址读写 32 位（RAM/外设寄存器通用） | 非握手；SV 侧可以看波形/check 寄存器，或 `datafromdut`/`send2dut` |

固件能用的实时例证（回执日志 `sim_hello_world_latest_sim.log` 摘录，注意时间轴是交错的）：

```
UVM_INFO hello_world.sv(11) @ 0.000000 ms:  [uvm_test_top] Hello World!
UVM_INFO hello_world.sv(17) @ 0.050000 ms:  [uvm_test_top] send_sync(100)
UVM_INFO main0.c(7) @ 0.056615 ms:  [msgmon] hello from mcu 0
UVM_INFO main0.c(10) @ 0.065405 ms:  [msgmon] data is 5F5E100
UVM_INFO main0.c(13) @ 0.074585 ms:  [msgmon] data is DEADBEEF
UVM_INFO hello_world.sv(19) @ 0.074805 ms:  [uvm_test_top] wait_for_sync(100)
UVM_INFO hello_world.sv(21) @ 0.074805 ms:  [uvm_test_top] send_sync(100)
UVM_INFO hello_world.sv(23) @ 0.078075 ms:  [uvm_test_top] wait_for_main()
UVM_INFO uvm_objection.svh(1273) @ 0.078955 ms:  [TEST_DONE] 'run' phase is ready to proceed...
UVM_INFO hello_world.sv(26) @ 0.128075 ms:  [uvm_test_top] Goodbye World!
```

看时间戳就能校验握手顺序：`send_sync(100)` 在 0.050ms，固件的 `info("hello from mcu 0")` 在 0.0566ms（说明 `wait4tb(100)` 在 0.05ms 后才被放行）、`wait_for_sync(100)` 在 0.0748ms 紧跟在固件打完三行 info 之后。**顺序错了在日志时间轴上会一眼看出来，或者干脆卡在某个 sync 上直到超时。**

## 4. 有更复杂的参考：`uart_trial_test`

`tests/uart_trial_test/` 是带 UVC 的真实用例，结构与 hello_world 相同（`uart_trial_test.sv` + `src_mcu0/main.c`），只是握手用了 3 个已注册 id：

- `100`（固件 UART 初始化完 → TB 开始驱动）；
- `101`（TB 采到切换字节的 echo → 固件允许开 TX 高速测试模式）；
- `102`（固件设了 CTRL[6] → TB 把 monitor 切到 HSTM bit time）。

它的 `main.c` 头部注释把每个 id 的含义、流程、字节定义写得清清楚楚，firmware 里用 `CMSDK_UART0->BAUDDIV/CTRL/STATE/DATA` 配寄存器；SV 里驱 UVC agent 并按 sync 等。**如果新用例要用多个同步 id，直接照 `uart_trial_test` 的写法，复用 100/101/102 并写清各自含义。**

## 5. 照 hello_world 写新 test 的步骤（8B 模型：抄改，不要从零设计）

1. 起新名字：`<new_test>` 不能是已有目录（`hello_world`、`uart_capture_test`、`uart_trial_test`、`swd_test`）。先用 `PathList` 确认 `digital/dv/tests/<new_test>` 不存在。
2. `CreateDirectory digital/dv/tests/<new_test>`。
3. 复制两份文件再改（不是新建空文件）：
   - `digital/dv/tests/hello_world/hello_world.sv` → `digital/dv/tests/<new_test>/<new_test>.sv`：把类名 `hello_world`、`new()` 的默认 name 改成 `<new_test>`，保留 `extends mcuplus_base_test`、`uvm_component_utils`、`main_phase`、`super.main_phase`、raise/drop objection。
   - `digital/dv/tests/hello_world/src_mcu0/main.c` → `digital/dv/tests/<new_test>/src_mcu0/main.c`：保留头文件、`int main(void)` 骨架，按用例改 `info(...)`、寄存器操作与握手。
4. 改动最小值：先只改 `info` 文案能跑通，再逐步加寄存器/外设行为；**握手只改已有 id（100/101/102）并保持 C/SV 两侧同 id 同顺序**——改一侧的 id 或顺序就必须同步改另一侧。SV 用了握手 API 就必须有同目录 `src_mcu0/main.c`（门禁要求，非空、无占位）。
5. 运行验证：`UvmRun(mode='single', test='<new_test>', receipt_name='smoke')`（不要传 `block`）；看回执 `result.json` 的 `status`、`latest_sim.log` 里的 `[msgmon]` 与 `UVM_ERROR`；固件编译失败看 `gcc_0.log`。
6. 不要改既有 `tests/*`、`dv/env/**`、`dv/cortexm0/**` 等只读资产（保护基线会让阶段失败）。

### 5.1 常见坑

| 现象 | 原因 / 处理 |
| --- | --- |
| 仿真卡住直到超时、无 result.json | SV 里用了握手 API 但没写 `src_mcu0/main.c`（走 default_main.c 无握手）；或 C/SV 两侧 id、顺序不配对；或用了未注册 id |
| 日志 `sync channel N not registered` | 用了 100/101/102 之外的 id；只能复用已注册 id |
| 固件打印中文/注释 | 仿真日志/result.json 走文本编码，Linux 虚拟机非 UTF-8 locale 下可能解码失败 → C 注释、`info("...")`、SV `uvm_info` 文案一律 ASCII/英文 |
| 编译报缺 design 文件 | 按规则 ⑬⑭：先看是否已有 pass 回执；不要新建 `digital/dv/etc/rtl.f`，不要改 `sim.setup` |
