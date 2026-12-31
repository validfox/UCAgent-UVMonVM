"""gsim (``dv/script/grievous.py``) command line profile for the UVMonVM workflow.

The plugin cannot import ``ucagent.core.remote`` (plugin import contract), so
the wrapper flags and the tcsh invocation live here as the app's own profile.
Keep in sync with ``mcuplus项目结构与gsim使用说明.md`` §3 and
``ucagent/core/remote/run.py``.
"""
from __future__ import annotations

from typing import List


def tcsh_quote(value: str) -> str:
    """Quote a literal string for use inside tcsh double quotes."""
    if "\n" in value or "\r" in value:
        raise ValueError("path/argument must not contain newlines")
    escaped = (
        str(value).replace("\\", "\\\\").replace('"', '\\"')
        .replace("$", "\\$").replace("`", "\\`").replace("!", "\\!")
    )
    return '"' + escaped + '"'


def build_gsim_args(
    mode: str = "single", *, test: str = "", seed: str = "", wave: bool = False,
    clean: bool = False, block: str = "", regr_list: str = "", group: str = "",
    cov: bool = False,
) -> List[str]:
    """Build gsim flags (``-t`` single test or ``-r/-g`` regression)."""
    args: List[str] = []
    if block:
        args += ["-b", block]
    if mode == "regression":
        args += ["-r", regr_list, "-g", group or "default"]
        if cov:
            args += ["-cov", "-cm"]
    else:
        args += ["-t", test]
        if wave:
            args += ["-w"]
        if seed:
            args += ["-s", str(seed)]
        if clean:
            args += ["-c"]
    return args


def build_gsim_script(digital_dir: str, args: List[str]) -> str:
    """tcsh script: cd digital dir, source project.cshrc, run grievous.py."""
    quoted_args = " ".join(tcsh_quote(arg) for arg in args)
    return (
        f"cd {tcsh_quote(digital_dir)} && source project.cshrc && "
        f'python3 "$DV_ROOT/script/grievous.py" {quoted_args}'
    ).rstrip()