"""Adopt the shared project in place: link ``digital/`` and ``ai-docs/`` into the task workspace.

uvmonvm works on the shared project directory (VM ``~/projects/<PRJ_NAME>``) in place: gsim runs on the
VM against that same directory, so copying the project into a task workspace would make gsim compile the
untouched original while the agent edits a copy.  The preparation hook therefore creates only a
directory junction (Windows) / symlink (POSIX) for the linked sub-directories and copies nothing.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List

from pydantic import Field

from ucagent import PreparationOptions, WorkspacePreparation

DEFAULT_LINKS: List[str] = ["digital", "ai-docs"]


class UvmPreparationOptions(PreparationOptions):
    """Preparation options for uvmonvm (adopt mode: links instead of copies)."""

    mode: str = Field(default="adopt", description="uvmonvm adopts the shared project in place (links only)")
    links: List[str] = Field(
        default_factory=lambda: list(DEFAULT_LINKS),
        description="project sub-directories linked into the task workspace (default: digital, ai-docs)",
    )


def _link_directory(source: Path, target: Path) -> None:
    """Create ``target`` as a directory junction (Windows) or symlink (POSIX) pointing at ``source``."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(source), str(target))
    else:
        os.symlink(source, target, target_is_directory=True)


def prepare_uvmonvm_workspace(ctx: WorkspacePreparation) -> None:
    """Prepare the uvmonvm workspace by linking the shared project directories in place (no copy)."""
    source = Path(ctx.source).resolve()
    workspace = Path(ctx.workspace).resolve()
    links = list(getattr(ctx.options, "links", None) or DEFAULT_LINKS)
    ctx.progress("uvmonvm: adopting the shared project via junctions/symlinks (no copy)")
    if source == workspace:
        return
    for name in links:
        ctx.check_cancelled()
        src = source / name
        if not src.exists():
            if name == "digital":
                raise ValueError(f"uvmonvm project has no {name}/ directory: {src}")
            continue
        dst = workspace / name
        if dst.exists() or dst.is_symlink():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        _link_directory(src, dst)
        ctx.progress(f"uvmonvm: linked {name} -> {src}")
    if not (workspace / "digital").exists():
        raise ValueError(f"uvmonvm preparation produced no workspace digital link: {workspace}")