"""W3: run gsim over SSH (fake runner), archive receipt, input fingerprint."""
import json

from ucagent.core.remote.run import (
    build_gsim_args,
    build_gsim_script,
    input_fingerprint,
    run_gsim,
    run_gsim_receipt,
    split_fingerprints,
)
from ucagent.core.remote.ssh import ExecResult, RemoteError

CSHRC = """#!/bin/csh
setenv PRJ_NAME demo
setenv PRJ_ROOT ~/projects/$PRJ_NAME/digital
setenv DESIGN_ROOT $PRJ_ROOT/design
setenv DIG_ROOT $PRJ_ROOT/design
setenv DV_ROOT $PRJ_ROOT/dv
setenv SIM_ROOT ~/sim/${PRJ_NAME}
alias gsim 'python3 $DV_ROOT/script/grievous.py'
"""

RESULT = {
    "schema_version": 1, "kind": "sim", "project": "demo", "block": "", "sim_type": "rtl",
    "simulator": "vcs", "test": "hello_world", "seed": 5, "status": "pass",
    "run_dir": "/home/nemo/sim/demo/hello_world", "compile_ok": True, "sim_done": True,
    "log": "/home/nemo/sim/demo/hello_world/latest_sim.log", "message": "",
}


def _project(tmp_path):
    digital = tmp_path / "demo" / "digital"
    (digital / "dv" / "tests" / "hello_world").mkdir(parents=True)
    (digital / "project.cshrc").write_text(CSHRC, encoding="utf-8")
    (digital / "dv" / "sim.setup").write_text("DESIGN_TOP: demo\n", encoding="utf-8")
    (digital / "dv" / "tests" / "hello_world" / "hello_world.sv").write_text("class hello_world; endclass\n", encoding="utf-8")
    return tmp_path / "demo"


def _ok(stdout):
    return ExecResult(script="", exit_code=0, stdout=stdout, stderr="", duration_s=0.01)


def test_build_gsim_args_single_and_regression():
    assert build_gsim_args("single", test="hello_world", wave=True, seed="7", clean=True) == \
        ["-t", "hello_world", "-w", "-s", "7", "-c"]
    assert build_gsim_args("single", test="t", block="uart") == ["-b", "uart", "-t", "t"]
    assert build_gsim_args("regression", regr_list="ai.lst", group="A", cov=True, block="uart") == \
        ["-b", "uart", "-r", "ai.lst", "-g", "A", "-cov", "-cm"]


def test_build_gsim_script_sources_cshrc():
    script = build_gsim_script("/home/nemo/projects/demo/digital", ["-t", "hello_world", "-w"])
    assert script.startswith('cd "/home/nemo/projects/demo/digital" && source project.cshrc && python3 "$DV_ROOT/script/grievous.py" ')
    assert '"hello_world"' in script and '"-w"' in script


def test_run_gsim_single_archives_result_and_receipt(tmp_path):
    root = _project(tmp_path)
    arch = tmp_path / "arch"
    seen_configs = []

    def runner(config, script, timeout):
        seen_configs.append(dict(config))
        if script == "date +%s":
            return _ok("1000\n")
        if 'find "$SIM_ROOT"' in script:
            return _ok("")
        if "grievous.py" in script:
            return _ok("some output\nGSIM_RESULT_JSON=/home/nemo/sim/demo/hello_world/result.json\n")
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/result.json"'):
            return _ok(json.dumps(RESULT))
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/grievous.log"'):
            return _ok("PASS banner block\n")
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/latest_sim.log"'):
            return _ok("UVM Report Summary\n")
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/gcc_0.log"'):
            return _ok("[ 12%] CC main0.c\n")
        return ExecResult(script=script, exit_code=1, stdout="", stderr="not found", duration_s=0.01)

    result = run_gsim("h", str(root), "/home/nemo/projects/demo", test="hello_world", wave=True,
                      load_bashrc=True, archive_root=str(arch), runner=runner)
    assert result["ok"] is True
    assert result["review"]["ok"] is True
    assert result["review"]["summary"]["status"] == "pass"
    assert result["result_path"] == "/home/nemo/sim/demo/hello_world/result.json"
    names = {item["name"] for item in result["archived"]}
    assert {"result.json", "grievous.log", "latest_sim.log", "gcc_0.log"} <= names
    assert (arch / "gcc_0.log").read_text(encoding="utf-8").startswith("[ 12%] CC main0.c")
    receipt = json.loads((arch / "receipt.json").read_text(encoding="utf-8"))
    assert receipt["kind"] == "gsim_run_receipt"
    assert receipt["args"] == ["-t", "hello_world", "-w"]
    assert len(receipt["result_sha256"]) == 64 and len(receipt["input_fingerprint"]) == 64
    assert all(cfg["load_bashrc"] for cfg in seen_configs)
    assert result["command"].count("grievous.py") == 1


def test_run_gsim_falls_back_to_default_result_path_without_marker(tmp_path):
    root = _project(tmp_path)
    arch = tmp_path / "arch"

    def runner(config, script, timeout):
        if script == "date +%s":
            return _ok("1000\n")
        if "grievous.py" in script:
            return _ok("output without GSIM_RESULT_JSON line\n")
        if 'find "$SIM_ROOT"' in script:
            return _ok("1001.0 /home/nemo/sim/demo/hello_world/result.json\n")
        if 'cat "/home/nemo/sim/demo/hello_world/result.json"' in script:
            return _ok(json.dumps(RESULT))
        return ExecResult(script=script, exit_code=1, stdout="", stderr="missing", duration_s=0.01)

    result = run_gsim("h", str(root), "/home/nemo/projects/demo", test="hello_world",
                      archive_root=str(arch), runner=runner)
    assert result["ok"] is True
    assert result["result_path"] == "/home/nemo/sim/demo/hello_world/result.json"


def test_run_gsim_rejects_result_not_matching_this_run(tmp_path):
    """A stale single-sim result.json must not be reported as a regression pass."""
    root = _project(tmp_path)
    arch = tmp_path / "arch"

    def runner(config, script, timeout):
        if script == "date +%s":
            return _ok("1000\n")
        if "grievous.py" in script:
            return _ok("some output\nGSIM_RESULT_JSON=/home/nemo/sim/demo/hello_world/result.json\n")
        if 'find "$SIM_ROOT"' in script:
            return _ok("")
        if 'cat "/home/nemo/sim/demo/hello_world/result.json"' in script:
            return _ok(json.dumps(RESULT))
        return ExecResult(script=script, exit_code=1, stdout="", stderr="missing", duration_s=0.01)

    result = run_gsim("h", str(root), "/home/nemo/projects/demo", mode="regression", regr_list="ai.lst",
                      group="A", cov=True, archive_root=str(arch), runner=runner)
    assert result["ok"] is False
    assert "does not match this regression run" in result["review"]["issues"][0]
    assert result["archived"] == []


def test_run_gsim_transport_error(tmp_path):
    root = _project(tmp_path)

    def runner(config, script, timeout):
        raise RemoteError("ssh client not found")

    result = run_gsim("h", str(root), "/home/nemo/projects/demo", test="t", runner=runner)
    assert result["ok"] is False and "ssh client" in result["error"]


def test_input_fingerprint_changes_with_dv_file(tmp_path):
    root = _project(tmp_path)
    first = input_fingerprint(str(root))
    assert len(first) == 64
    target = root / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv"
    target.write_text("class hello_world; int a; endclass\n", encoding="utf-8")
    assert input_fingerprint(str(root)) != first


def test_split_fingerprints_track_rtl_and_dv_separately(tmp_path):
    root = _project(tmp_path)
    rtl = root / "digital" / "design" / "top" / "demo.v"
    rtl.parent.mkdir(parents=True, exist_ok=True)
    rtl.write_text("module demo; endmodule\n", encoding="utf-8")
    first = split_fingerprints(str(root))
    assert len(first["rtl_fingerprint"]) == 64 and len(first["dv_fingerprint"]) == 64
    assert first["input_fingerprint"] != first["rtl_fingerprint"]
    rtl.write_text("module demo; wire a; endmodule\n", encoding="utf-8")
    second = split_fingerprints(str(root))
    assert second["rtl_fingerprint"] != first["rtl_fingerprint"]
    assert second["input_fingerprint"] != first["input_fingerprint"]
    assert second["dv_fingerprint"] == first["dv_fingerprint"]

def test_run_gsim_receipt_archives_under_receipts_and_clears_old_files(tmp_path):
    """Shared receipt semantics: default name by mode, {OUT}/receipts/<name>/ archive, stale files cleared."""
    root = _project(tmp_path)
    old = root / "ai-docs" / "receipts" / "smoke"
    old.mkdir(parents=True, exist_ok=True)
    (old / "result.json").write_text('{"stale": true}', encoding="utf-8")
    (old / "keep.txt").write_text("keep", encoding="utf-8")

    def runner(config, script, timeout):
        if script == "date +%s":
            return _ok("1000\n")
        if "grievous.py" in script:
            return _ok("out\nGSIM_RESULT_JSON=/home/nemo/sim/demo/hello_world/result.json\n")
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/result.json"'):
            return _ok(json.dumps(RESULT))
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/grievous.log"'):
            return _ok("PASS banner\n")
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/latest_sim.log"'):
            return _ok("UVM Report Summary\n")
        return ExecResult(script=script, exit_code=1, stdout="", stderr="not found", duration_s=0.01)

    result = run_gsim_receipt("h", str(root), "/home/nemo/projects/demo", test="hello_world",
                              load_bashrc=True, runner=runner)
    assert result["ok"] is True
    assert result["receipt_name"] == "smoke"
    assert result["receipt_rel_path"] == "ai-docs/receipts/smoke/receipt.json"
    archived = json.loads((root / "ai-docs/receipts/smoke/result.json").read_text(encoding="utf-8"))
    assert archived["status"] == "pass"
    assert (root / "ai-docs/receipts/smoke/receipt.json").is_file()
    assert (root / "ai-docs/receipts/smoke/keep.txt").read_text(encoding="utf-8") == "keep"


def test_run_gsim_receipt_rejects_unknown_name_and_save_false_skips_receipts(tmp_path):
    root = _project(tmp_path)
    try:
        run_gsim_receipt("h", str(root), "/home/nemo/projects/demo", test="t", receipt_name="bad",
                         runner=lambda *a: (_ for _ in ()).throw(AssertionError("runner must not be called")))
    except ValueError as error:
        assert "receipt_name must be one of" in str(error)
    else:
        raise AssertionError("expected ValueError for unknown receipt_name")
    assert not (root / "ai-docs" / "receipts").exists()


def test_run_gsim_receipt_failed_rerun_retires_previous_receipt(tmp_path):
    """A failed rerun moves the previous receipt to .previous/ (evidence) and writes failed_run.json.

    task-6 regression: the old behaviour deleted the successful receipt, so after one bad rerun the
    stage gate said 'missing receipt' forever and the model could not diff its own parameter changes.
    """
    root = _project(tmp_path)
    calls = {"fail": False}

    def runner(config, script, timeout):
        if script == "date +%s":
            return _ok("1000\n")
        if "grievous.py" in script:
            if calls["fail"]:
                return ExecResult(script=script, exit_code=1, stdout="gsim died\n", stderr="", duration_s=0.01)
            return _ok("out\nGSIM_RESULT_JSON=/home/nemo/sim/demo/hello_world/result.json\n")
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/result.json"'):
            return _ok(json.dumps(RESULT))
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/grievous.log"'):
            return _ok("PASS banner\n")
        if script.startswith('cat "/home/nemo/sim/demo/hello_world/latest_sim.log"'):
            return _ok("UVM Report Summary\n")
        return ExecResult(script=script, exit_code=1, stdout="", stderr="not found", duration_s=0.01)

    ok_result = run_gsim_receipt("h", str(root), "/home/nemo/projects/demo", test="hello_world",
                                 receipt_name="compile", runner=runner)
    assert ok_result["ok"] is True
    smoke = root / "ai-docs" / "receipts" / "compile"
    assert (smoke / "result.json").is_file()

    calls["fail"] = True
    failed = run_gsim_receipt("h", str(root), "/home/nemo/projects/demo", test="hello_world",
                              receipt_name="compile", runner=runner)
    assert failed["ok"] is False
    assert not (smoke / "result.json").is_file()          # no stale receipt presented to gates
    assert (smoke / ".previous" / "result.json").is_file()  # last success kept as evidence
    failed_run = json.loads((smoke / "failed_run.json").read_text(encoding="utf-8"))
    assert failed_run["exit_code"] == 1
    assert failed["previous_receipt_dir"] == "ai-docs/receipts/compile/.previous"

    calls["fail"] = False
    recovered = run_gsim_receipt("h", str(root), "/home/nemo/projects/demo", test="hello_world",
                                 receipt_name="compile", runner=runner)
    assert recovered["ok"] is True
    assert (smoke / "result.json").is_file()
    assert not (smoke / "failed_run.json").is_file()      # retired with the next run
    assert (smoke / ".previous" / "failed_run.json").is_file()
