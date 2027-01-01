"""In-place linked workspace roots (adopt mode): file tools use recorded links, escapes are refused."""

import os
from pathlib import Path

import pytest

from ucagent.core.stage.history import StageHistory
from ucagent.core.tools.fileops import EditTextFile, FindFiles, ReadTextFile
from ucagent.core.workspace.preparation import WorkspacePreparation
from ucagent.util.file_policy import WORKSPACE_LINKS_MANIFEST


def _raw_link(source: Path, destination: Path) -> None:
    """Create a directory link without recording it (the way an untrusted tree could)."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(source), str(destination))
    else:
        os.symlink(source, destination, target_is_directory=True)


def _preparation(project: Path, workspace: Path) -> WorkspacePreparation:
    return WorkspacePreparation(
        source=project, workspace=workspace, dut_name="mcuplus", options=None,
        progress=lambda message: None, check_cancelled=lambda: None,
        run_command=lambda *args, **kwargs: None,
    )


def _linked_workspace(tmp_path: Path):
    project = tmp_path / "mcuplus"
    (project / "digital" / "dv" / "tests").mkdir(parents=True)
    (project / "ai-docs").mkdir()
    (project / "digital" / "dv" / "tests" / "hello.sv").write_text("class hello; endclass\n", encoding="utf-8")
    workspace = tmp_path / "task-1@mcuplus@uvmonvm@uvm-ut"
    workspace.mkdir()
    ctx = _preparation(project, workspace)
    for name in ("digital", "ai-docs"):
        ctx.link(project / name, workspace / name)
    return project, workspace


def test_declared_links_are_read_and_written_in_place(tmp_path):
    project, workspace = _linked_workspace(tmp_path)
    manifest = workspace / WORKSPACE_LINKS_MANIFEST
    assert manifest.is_file()
    tool = EditTextFile(str(workspace), write_dirs=["ai-docs", "digital/dv"], un_write_dirs=[".ucagent"])
    assert tool.write_able_dirs == ["ai-docs", "digital/dv"]
    assert "Created" in tool._run(path="ai-docs/plan.md", content="# plan\n")
    assert "# plan" in (project / "ai-docs" / "plan.md").read_text(encoding="utf-8")
    assert "Created" in tool._run(path="digital/dv/tests/case.sv", content="class case; endclass\n")
    assert (project / "digital" / "dv" / "tests" / "case.sv").is_file()
    assert (project / "digital" / "dv" / "tests" / "case.sv").read_text(encoding="utf-8").startswith("class case")

    reader = ReadTextFile(str(workspace))
    assert "plan" in reader._run(path="ai-docs/plan.md")
    finder = FindFiles(str(workspace))
    found = finder._run(pattern="hello.sv", directory="digital/dv").replace("\\", "/")
    assert "digital/dv/tests/hello.sv" in found


def test_undeclared_link_is_not_readable_or_writable(tmp_path):
    project, workspace = _linked_workspace(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("keep\n", encoding="utf-8")
    _raw_link(outside, workspace / "escape")

    reader = ReadTextFile(str(workspace))
    assert "not within the workspace" in reader._run(path="escape/secret.txt")
    tool = EditTextFile(str(workspace), write_dirs=["ai-docs", "digital/dv"], un_write_dirs=[".ucagent"])
    assert "not within the workspace" in tool._run(path="escape/secret.txt", content="changed\n")
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "keep\n"


def test_escape_out_of_a_declared_link_is_refused(tmp_path):
    project, workspace = _linked_workspace(tmp_path)
    (project / "digital" / "notes.md").write_text("keep\n", encoding="utf-8")
    tool = EditTextFile(str(workspace), write_dirs=["ai-docs", "digital/dv"], un_write_dirs=[".ucagent"])
    # '..' leaves the declared write directory, and an unlisted directory stays read-only
    assert "not allowed to write" in tool._run(path="digital/../notes.md", content="changed\n")
    assert "not allowed to write" in tool._run(path="digital/notes.md", content="changed\n")
    assert (project / "digital" / "notes.md").read_text(encoding="utf-8") == "keep\n"


def test_write_entry_outside_workspace_without_link_is_rejected(tmp_path):
    project, workspace = _linked_workspace(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(AssertionError, match="outside workspace"):
        EditTextFile(str(workspace), write_dirs=[str(outside)], un_write_dirs=[".ucagent"])


def test_recording_the_same_link_twice_is_harmless(tmp_path):
    project, workspace = _linked_workspace(tmp_path)
    ctx = _preparation(project, workspace)
    ctx.link(project / "ai-docs", workspace / "ai-docs")
    assert (workspace / "ai-docs").is_dir()
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="not a link to"):
        ctx.link(other, workspace / "ai-docs")


def test_stage_history_reads_a_declared_linked_output(tmp_path):
    """Stage history/outcome preview accepts the declared linked output directory (adopt mode)."""
    project, workspace = _linked_workspace(tmp_path)
    (project / "ai-docs" / "notes.md").write_text("linked\n", encoding="utf-8")
    history = StageHistory(str(workspace), str(workspace / ".ucagent" / "history"), ["ai-docs/notes.md"], {},
                           "ai-docs", [])
    assert history.workspace_changes() == {}
    payload = history.current_file("ai-docs/notes.md")
    assert str(payload.get("content", "")).strip() == "linked"
    assert "symlink" not in str(payload.get("error") or "")


def test_file_protection_skips_adopt_linked_assets(tmp_path):
    """un_write_dirs entries under a declared link must not be chmod'ed (shared project files)."""
    import stat as stat_module

    from ucagent.core.workspace.permissions import PermissionChanges, apply_file_protection
    from ucagent.util.config import Config

    project, workspace = _linked_workspace(tmp_path)
    linked = project / "digital" / "dv" / "tests" / "hello.sv"
    local = workspace / "guide_doc"
    local.mkdir()
    (local / "g.md").write_text("guide\n", encoding="utf-8")
    before = stat_module.S_IMODE(linked.stat().st_mode)

    cfg = Config({"un_write_dirs": ["guide_doc", "digital"], "write_dirs": ["digital/dv", "ai-docs"]})
    permissions = PermissionChanges(workspace=str(workspace))
    apply_file_protection(cfg, str(workspace), None, permissions)

    assert stat_module.S_IMODE(linked.stat().st_mode) == before  # shared project file untouched
    assert not stat_module.S_IMODE((local / "g.md").stat().st_mode) & stat_module.S_IWRITE
    assert permissions.modes  # only workspace-local files were remembered
    permissions.restore()
    assert stat_module.S_IMODE((local / "g.md").stat().st_mode) & stat_module.S_IWRITE
