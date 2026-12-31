"""Remote preflight tests with a fake SSH runner (no network)."""
from pathlib import Path

from ucagent.core.remote.preflight import preflight
from ucagent.core.remote.ssh import ExecResult

CSHRC = """#!/bin/csh
setenv PRJ_NAME demo
setenv PRJ_ROOT ~/projects/$PRJ_NAME/digital
setenv DESIGN_ROOT $PRJ_ROOT/design
setenv DIG_ROOT $PRJ_ROOT/design
setenv DV_ROOT $PRJ_ROOT/dv
setenv SIM_ROOT ~/sim/${PRJ_NAME}
alias gsim 'python3 $DV_ROOT/script/grievous.py'
"""
ENV_LINE = "UCA_ENV|demo|/home/nemo/projects/demo/digital|/home/nemo/projects/demo/digital/design|/home/nemo/projects/demo/digital/design|/home/nemo/projects/demo/digital/dv|/home/nemo/sim/demo"


def _project(tmp_path):
    digital = tmp_path / "demo" / "digital"
    digital.mkdir(parents=True)
    (digital / "project.cshrc").write_text(CSHRC, encoding="utf-8")
    return tmp_path / "demo"


def _ok(stdout=""):
    return ExecResult(script="", exit_code=0, stdout=stdout, stderr="", duration_s=0.01)


def fake_runner(config, script, timeout):
    if script == "echo UCA_REMOTE_OK":
        return _ok("UCA_REMOTE_OK\n")
    if script == "echo UCA_BASHRC_OK":
        return _ok("UCA_BASHRC_OK\n")
    if script == "echo $shell":
        return _ok("/bin/tcsh\n")
    if script == "python3 --version":
        return _ok("Python 3.6.8\n")
    if "project.cshrc" in script and script.startswith("test -f"):
        return _ok("UCA_OK\n") if "/home/nemo/projects/demo/digital/project.cshrc" in script else ExecResult("", 1, "", "", 0.01)
    if script.startswith("cd ") and "source project.cshrc" in script and "UCA_ENV|" in script:
        return _ok(ENV_LINE + "\n")
    if script.startswith("cd ") and "sim.setup" in script:
        return _ok("UCA_OK\n")
    if script.startswith("cd ") and "grievous.py" in script:
        return _ok("UCA_OK\n")
    if script.startswith("df -Pk"):
        return _ok("/dev/mapper/x 100 40 60 40% /home\n")
    raise AssertionError("unexpected script: " + script)


def test_preflight_pass(tmp_path):
    root = _project(tmp_path)
    result = preflight("felix@192.168.49.128", str(root), "/home/nemo/projects/demo", runner=fake_runner)
    assert result["ok"] is True, result["checks"]
    names = [c["name"] for c in result["checks"]]
    assert names == ["windows_path", "project_cshrc", "ssh", "shell_tcsh", "python3",
                     "linux_project_cshrc", "remote_env", "sim_setup", "grievous_py", "disk"]
    assert result["env_local"]["DV_ROOT"] == "~/projects/demo/digital/dv"
    assert result["env_remote"]["DV_ROOT"] == "/home/nemo/projects/demo/digital/dv"
    assert result["linux"]["digital_dir"] == "/home/nemo/projects/demo/digital"


def test_preflight_accepts_digital_dir_as_linux_path(tmp_path):
    root = _project(tmp_path)
    result = preflight("h", str(root), "/home/nemo/projects/demo/digital", runner=fake_runner)
    assert result["ok"] is True
    assert result["linux"]["digital_dir"] == "/home/nemo/projects/demo/digital"


def test_preflight_ssh_timeout_fails_fast(tmp_path):
    root = _project(tmp_path)

    def failing_runner(config, script, timeout):
        return ExecResult(script=script, exit_code=-1, stdout="", stderr="", duration_s=timeout, timed_out=True)

    result = preflight("h", str(root), "/home/nemo/projects/demo", runner=failing_runner)
    assert result["ok"] is False
    failed = [c["name"] for c in result["checks"] if not c["ok"]]
    assert failed == ["ssh"]


def test_preflight_with_load_bashrc_adds_check(tmp_path):
    root = _project(tmp_path)
    result = preflight("h", str(root), "/home/nemo/projects/demo", load_bashrc=True, runner=fake_runner)
    assert result["ok"] is True
    names = [c["name"] for c in result["checks"]]
    assert "bashrc" in names
    assert names.index("bashrc") == names.index("ssh") + 1


def test_preflight_missing_windows_path():
    result = preflight("h", "", "/home/nemo/projects/demo")
    assert result["ok"] is False
    assert [c["name"] for c in result["checks"] if not c["ok"]] == ["windows_path"]