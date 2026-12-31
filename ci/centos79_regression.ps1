param(
  [string]$Python = "python",
  [string]$HostName = "",
  [string]$WindowsPath = "",
  [string]$LinuxPath = "",
  [string]$Test = "hello_world",
  [string]$RegrList = "ai.lst",
  [string]$Group = "A"
)
# CentOS 7.9 回归清单（见 ci/README.md §2）：从 Windows 控制端经 SSH 驱动 VM 上的 gsim。
# 默认用 Web /remote/ 页保存的 ~/.ucagent/remote.json；可显式传 -HostName/-WindowsPath/-LinuxPath。
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $repo
try {
  $common = @()
  if ($HostName)  { $common += @("--host", $HostName) }
  if ($WindowsPath) { $common += @("--windows-path", $WindowsPath) }
  if ($LinuxPath) { $common += @("--linux-path", $LinuxPath) }

  Write-Host "== remote check (preflight) =="
  & $Python -m ucagent remote check @common
  $check = $LASTEXITCODE

  Write-Host "== remote run single ($Test -> smoke) =="
  & $Python -m ucagent remote run --mode single --test $Test --receipt-name smoke @common
  $single = $LASTEXITCODE

  Write-Host "== remote run regression ($RegrList / group $Group -> case_run) =="
  & $Python -m ucagent remote run --mode regression --regr-list $RegrList --group $Group --cov --receipt-name case_run @common
  $regr = $LASTEXITCODE

  Write-Host "== summary: check=$check single=$single regression=$regr =="
  if ($check -ne 0 -or $single -ne 0 -or $regr -ne 0) { exit 1 }
  exit 0
} finally { Pop-Location }