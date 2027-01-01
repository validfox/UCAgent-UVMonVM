param([string]$Python = "python")
# Windows 回归清单（见 ci/README.md §1）：uvmonvm + 远程/公共接口/契约/打包测试。
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $repo
try {
  & $Python -m pytest -q `
    ucagent/applications/UVMonVM/tests `
    tests/test_remote_run.py tests/test_remote_cli_and_routes.py tests/test_remote_result.py `
    tests/test_remote_ssh.py tests/test_remote_preflight.py tests/test_remote_cshrc.py `
    tests/test_public_api.py tests/test_plugin_import_boundaries.py tests/test_runtime_contract.py `
    tests/test_uvmonvm_packaging.py tests/test_settings_routes.py tests/test_linked_workspace_roots.py `
    tests/test_execution_owner.py tests/test_langchain_openai_api_mode.py tests/test_langchain_message_accounting.py `
    tests/test_master_windows_portability.py tests/test_http_listener_readiness.py `
    tests/test_launch_source_files.py tests/test_master_mcp_launch.py
  exit $LASTEXITCODE
} finally { Pop-Location }