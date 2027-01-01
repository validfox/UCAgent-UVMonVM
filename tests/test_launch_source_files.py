"""Manual Launch: preparation-hook workflows (uvmonvm adopt) need no selected DUT files."""

from types import SimpleNamespace

import pytest

from ucagent.interfaces.server.api_master.manual_launch import ManualLaunchMixin


class _Launch(ManualLaunchMixin):
    pass


def _workflow(prepare, required=()):
    return SimpleNamespace(prepare_workspace=prepare, required_source_categories=required,
                           source_categories={"config": "Config"}, name="uvm-ut", launch_source_help="")


def test_preparation_workflow_allows_empty_source_files(tmp_path):
    workflow = _workflow(prepare=lambda ctx: None)
    files, categories = _Launch()._manual_source_files(
        {"source_files": "[]", "source_categories": "{}"}, tmp_path, workflow)
    assert files == [] and categories == {}


def test_plain_workflow_still_requires_selected_files(tmp_path):
    workflow = _workflow(prepare=None)
    with pytest.raises(ValueError, match="at least one DUT source file"):
        _Launch()._manual_source_files({"source_files": "[]", "source_categories": "{}"}, tmp_path, workflow)
