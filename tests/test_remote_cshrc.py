"""project.cshrc reader tests (P1 remote pilot)."""
from pathlib import Path

import pytest

from ucagent.core.remote.cshrc import locate_local_project, parse_project_cshrc

SAMPLE = """#!/bin/csh
setenv PRJ_NAME mcuplus
setenv PRJ_ROOT ~/projects/$PRJ_NAME/digital
if ($#argv>0) then
    setenv PRJ_ROOT `realpath $argv[1]`
endif
echo $PRJ_ROOT
setenv DESIGN_ROOT $PRJ_ROOT/design
setenv DIG_ROOT $PRJ_ROOT/design
setenv DV_ROOT $PRJ_ROOT/dv
setenv SIM_ROOT ~/sim/${PRJ_NAME}
setenv PATH ${PATH}:${DV_ROOT}/script
alias gsim 'python3 $DV_ROOT/script/grievous.py'
"""


def test_parse_project_cshrc_skips_conditional_blocks():
    parsed = parse_project_cshrc(SAMPLE)
    env = parsed["env"]
    assert env["PRJ_NAME"] == "mcuplus"
    assert env["PRJ_ROOT"] == "~/projects/mcuplus/digital"
    assert env["DV_ROOT"] == "~/projects/mcuplus/digital/dv"
    assert env["SIM_ROOT"] == "~/sim/mcuplus"
    assert env["PATH"].startswith("${PATH}:~/projects/mcuplus/digital/dv/script")
    assert parsed["aliases"]["gsim"] == "python3 $DV_ROOT/script/grievous.py"


def _make_project(tmp_path):
    digital = tmp_path / "demo" / "digital"
    digital.mkdir(parents=True)
    (digital / "project.cshrc").write_text(SAMPLE.replace("mcuplus", "demo"), encoding="utf-8")
    return tmp_path / "demo"


def test_locate_local_project_from_root_and_digital(tmp_path):
    root = _make_project(tmp_path)
    for given in (root, root / "digital"):
        info = locate_local_project(str(given))
        assert Path(info["project_root"]) == root
        assert Path(info["digital_dir"]) == root / "digital"
        assert info["env"]["PRJ_NAME"] == "demo"
        assert info["missing_env"] == []


def test_locate_local_project_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        locate_local_project(str(tmp_path / "no-such-project"))