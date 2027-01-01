"""prepare_workspace hook: adopt the shared project via junctions/symlinks (no copy)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ucagent import PreparationOptions
from ucagent.core.workspace.preparation import WorkspacePreparation
from ucagent.core.plugins import load_plugin
from uvmonvm.preparation import UvmPreparationOptions, prepare_uvmonvm_workspace


def _context(source: Path, workspace: Path, options=None) -> WorkspacePreparation:
    return WorkspacePreparation(
        source=source, workspace=workspace, dut_name="mcuplus",
        options=options or UvmPreparationOptions(),
        progress=lambda message: None, check_cancelled=lambda: None,
        run_command=lambda *args, **kwargs: None,
    )


def _make_source(tmp_path: Path) -> Path:
    source = tmp_path / "mcuplus"
    (source / "digital" / "dv" / "tests" / "hello_world").mkdir(parents=True)
    (source / "digital" / "project.cshrc").write_text("setenv PRJ_NAME mcuplus\n", encoding="utf-8")
    (source / "digital" / "dv" / "tests" / "hello_world" / "hello_world.sv").write_text(
        "class hello_world; endclass\n", encoding="utf-8")
    (source / "ai-docs").mkdir()
    (source / "ai-docs" / "inputs_inventory.md").write_text("doc\n", encoding="utf-8")
    return source


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    checker = getattr(os.path, "isjunction", None)
    return bool(checker and checker(path))


def _remove_links(workspace: Path) -> None:
    for name in ("digital", "ai-docs"):
        target = workspace / name
        if not _is_link(target):
            continue
        try:
            os.unlink(target)
        except OSError:
            os.rmdir(target)


def test_prepare_links_project_dirs_without_copy(tmp_path):
    source = _make_source(tmp_path)
    workspace = tmp_path / "task-ws"
    workspace.mkdir()
    prepare_uvmonvm_workspace(_context(source, workspace))
    try:
        for name in ("digital", "ai-docs"):
            assert (workspace / name).exists(), name
            assert _is_link(workspace / name), f"{name} should be a junction/symlink, not a copy"
        # editing through the workspace link edits the shared project (adopt semantics)
        (workspace / "digital" / "dv" / "tests" / "hello_world" / "new_test.sv").write_text(
            "class new_test; endclass\n", encoding="utf-8")
        assert (source / "digital" / "dv" / "tests" / "hello_world" / "new_test.sv").is_file()
        (workspace / "ai-docs" / "spec_analysis.md").write_text("x\n", encoding="utf-8")
        assert (source / "ai-docs" / "spec_analysis.md").is_file()
    finally:
        _remove_links(workspace)


def test_prepare_requires_digital_directory(tmp_path):
    source = tmp_path / "bad"
    source.mkdir()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with pytest.raises(ValueError, match="digital"):
        prepare_uvmonvm_workspace(_context(source, workspace))
    assert not (workspace / "digital").exists()


def test_prepare_skips_targets_that_already_exist(tmp_path):
    source = _make_source(tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "digital").mkdir()
    prepare_uvmonvm_workspace(_context(source, workspace))
    assert (workspace / "digital").is_dir() and not _is_link(workspace / "digital")
    assert _is_link(workspace / "ai-docs")
    _remove_links(workspace)


def test_plugin_workflow_declares_preparation_hook_and_options():
    flow = load_plugin("uvmonvm", check_dependencies=False).plugin.workflows[0]
    assert flow.prepare_workspace is prepare_uvmonvm_workspace
    assert issubclass(flow.preparation_schema, PreparationOptions)
    options = UvmPreparationOptions()
    assert options.mode == "adopt" and options.links == ["digital", "ai-docs"]