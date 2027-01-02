# UCAgent-UVMonVM 回归清单与打包验证（P4）

本目录放「Windows 回归清单」「CentOS 7.9 回归清单」与打包验证的命令；GitHub Actions 的对应任务见
`.github/workflows/uvmonvm-ci.yml`（`uvmonvm-tests` / `windows-regression` / `package-check`）。

## 1. Windows 回归清单

命令（仓库根目录执行；`<py>` 为带依赖的 Python，例如本机是 TeleAgent 运行时 python）：

```powershell
<py> -m pytest -q `
  ucagent/applications/UVMonVM/tests `
  tests/test_remote_run.py tests/test_remote_cli_and_routes.py tests/test_remote_result.py `
  tests/test_remote_ssh.py tests/test_remote_preflight.py tests/test_remote_cshrc.py `
  tests/test_public_api.py tests/test_plugin_import_boundaries.py tests/test_runtime_contract.py `
  tests/test_uvmonvm_packaging.py tests/test_settings_routes.py tests/test_linked_workspace_roots.py `
  tests/test_execution_owner.py tests/test_langchain_openai_api_mode.py tests/test_langchain_message_accounting.py `
  tests/test_master_windows_portability.py tests/test_http_listener_readiness.py `
  tests/test_launch_source_files.py tests/test_master_mcp_launch.py
```

- 期望：全部通过（2027-01-01 本机实测 **238 passed**：uvmonvm 55 + 远程 6 个测试文件 + public_api + boundary + runtime_contract + packaging + settings_routes + linked_workspace_roots 7 + execution_owner 2 + langchain_openai_api_mode + langchain_message_accounting + master_windows_portability 4 + http_listener_readiness 2 + launch_source_files 2 + master_mcp_launch 10）。
- 也可直接跑脚本：`powershell -File ci/windows_regression.ps1 -Python <py>`。
- **注意**：不要用「整个 `pytest tests`」当 Windows 门禁——存量的平台相关用例在 Windows 上本来就失败（与本 fork 无关），已知类别：
  - `os.symlink` 权限（WinError 1314）类（如 `test_workspace_access.py` 的 symlink 用例）；
  - sqlite 临时目录清理 PermissionError（如 `test_api_master_task_queue.py` 部分用例）；
  - POSIX 权限/UID 断言（如 `0o600` 权限、`os.getuid`）；
  - `pty`/xpra 等 POSIX-only 已删或 `importorskip`。
- uvmonvm 自身测试（`ucagent/applications/UVMonVM/tests`）在 Windows / Linux 上都应全绿。

## 2. CentOS 7.9 回归清单（Windows 控制端 → SSH → VM）

**架构**：UCAgent 跑在 Windows 控制端（Python >= 3.11）；CentOS 7.9 VM 只做 EDA 执行端（需要 ssh + tcsh + python3 + gsim）。
VM 的 Python 3.6 **不能**装 UCAgent，所以「CentOS 7.9 回归」是从 Windows 侧驱动的远端回归：

前提：Web `/remote/` 页已保存 `~/.ucagent/remote.json`（host / windows_path / linux_path），且免密 SSH 可用。

```powershell
<py> -m ucagent remote check                       # 预检：期望 PASS（10 项；勾 load_bashrc 时 11 项）
<py> -m ucagent remote run --mode single --test hello_world --receipt-name smoke
#   → "Remote gsim run: OK"，~15s，receipt: smoke -> ai-docs/receipts/smoke/receipt.json，review: ok=True status=pass
<py> -m ucagent remote run --mode regression --regr-list ai.lst --group A --cov --receipt-name case_run
#   → "Remote gsim run: OK"，~45s，summary 2/2 pass，coverage 46.25（<100，符合硬门槛判定）
```

- 对应脚本：`powershell -File ci/centos79_regression.ps1 -Python <py>`（默认用已保存的 remote 配置；可传 `-HostName/-WindowsPath/-LinuxPath`）。
- 预期耗时（2026-12-31 实测，mcuplus）：preflight ~2s、单测 ~15s、回归 ~42s。
- 覆盖率 46.25 是示例项目真实值：`coverage_closure`/`final_regression` 会按 100 硬门槛 FAIL（预期行为，不是回归失败）。

## 3. 打包验证（wheel/sdist 含 UVMonVM）

```bash
python -m venv .venv-build && . .venv-build/Scripts/activate     # Linux: source .venv-build/bin/activate
pip install build 'setuptools>=80' setuptools-scm wheel
SETUPTOOLS_SCM_PRETEND_VERSION_FOR_UCAGENT=2.0.0 python -m build --outdir dist
```

验证点（CI 的 `package-check` 也做同样检查）：

1. wheel 里有 `ucagent/applications/UVMonVM/ucagent-plugin.toml` 与 `src/uvmonvm/{plugin.py,workflows/uvm_ut.yaml,guide_doc/ut_stages.md,fixtures/receipts/sim_hello_world_result.json,...}`（共 17 个 UVMonVM 条目）；**不含** `UVMonVM/tests`、**不含** ToffeeUT 残留。
2. sdist 也含 `applications/UVMonVM/...`。
3. 解压 wheel 后 `PYTHONPATH=<解压目录> python -m ucagent --validate-plugin uvmonvm` 能通过并 `--list-apps` 能看到 `uvmonvm`（本轮已验证；顺带发现并修了 `requires_ucagent` 版本写错 2.6.0→2.0.0、插件自身 pyproject 缺 package-data 两处打包问题）。

2026-12-31 本机实测：`ucagent-2.0.0-py3-none-any.whl`（1.1 MB）、`ucagent-2.0.0.tar.gz`（15 MB）构建成功；wheel 校验与解压校验通过。

## 4. CI 说明

- `.github/workflows/uvmonvm-ci.yml`：`uvmonvm-tests`（ubuntu 3.11/3.12）、`windows-regression`（windows-latest 3.12）、`package-check`（build + 内容检查 + wheel 解压 `--validate-plugin`）。
- `.github/workflows/unit-test.yml`：已删掉指向已移除 ToffeeUT 的 `toffee-ut` 作业；保留上游的框架测试作业。
- 该 fork 无 release tag，所以 CI 里统一设 `SETUPTOOLS_SCM_PRETEND_VERSION_FOR_UCAGENT=2.0.0`。
- **GitHub hosted runner 不需要 VM/mcuplus/VCS/gsim**：CI 只跑纯 pytest（远程部分用 fake ssh runner 与 `fixtures/receipts/*` 回执）和打包检查；真机回归（VM+gsim+覆盖率）仍只在 Windows 本机（§1–§2）。

### 4.1 2027-01-02 CI 失败修复（4 个 job 全红 → 全绿）

修复前每次 push 都全红，根因是仓库/工作流自身 3 个 bug，不是环境：

| 根因 | 修复 |
| --- | --- |
| `sim_hello_world_latest_sim.log` 被 `.gitignore` 的 `*.log` 忽略、从未提交 → CI checkout 缺文件，53/54 个用例 `FileNotFoundError`（本地有文件所以全过） | `.gitignore` 加 `!ucagent/applications/UVMonVM/src/uvmonvm/fixtures/receipts/*.log` 并提交该 fixture（改完用 `git check-ignore -v <path>` + `git ls-files` 确认） |
| `tests/test_plugin_import_boundaries.py` 用 `path.read_text()`（无 encoding），en-US runner 默认 cp1252 读含中文的 `plugin.py` 报 `UnicodeDecodeError` | 改为 `read_text(encoding="utf-8")` |
| `package-check`：① 装了 build 工具却从未跑 `python -m build` → `dist/*.whl` 不存在；② 没装运行时依赖，解压 wheel 后 `python -m ucagent --validate-plugin uvmonvm` 缺依赖失败（且 `check=True` 吞了 stderr） | ① 加 `python -m build --outdir dist`；② 加 `pip install -e .` 提供依赖（`PYTHONPATH=<解压目录>` 仍优先 wheel）；校验断言 returncode 并打印 stderr；wheel 必需清单补 `hello_world_c_sv.md` 与 fixture 日志 |

修复后实测 run `53244364944` 四个 job 全部 ✓（仅剩 Node20 deprecation 警告）。经验：多个 job 同时红先聚合 `FAILED ... - <原因>`，通常同一个被忽略的 fixture 是主因。

> AI生成