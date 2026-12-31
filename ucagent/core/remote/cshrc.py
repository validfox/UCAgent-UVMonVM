"""Read a tcsh ``project.cshrc`` without executing it.

The file only needs to provide the project variables (``PRJ_NAME``,
``PRJ_ROOT``, ``DESIGN_ROOT``, ``DIG_ROOT``, ``DV_ROOT``, ``SIM_ROOT`` ...) and
optional aliases such as ``alias gsim 'python3 $DV_ROOT/script/grievous.py'``.
Conditional/loop blocks (for example the optional ``$argv[1]`` override) are
ignored so the default top-level assignments are returned.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict

_VAR_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_BLOCK_STARTS = {"foreach", "while", "switch"}

#: Variables the project convention guarantees (values differ per project).
PROJECT_ENV_KEYS = (
    "PRJ_NAME", "PRJ_ROOT", "DESIGN_ROOT", "DIG_ROOT", "DV_ROOT", "SIM_ROOT",
)


def _expand(value: str, env: Dict[str, str]) -> str:
    """Expand references to variables already defined in the same file.

    Unknown references (``${PATH}``, ``$argv``) are left untouched; the
    remote shell resolves them at ``source`` time.
    """
    def repl(match: "re.Match[str]") -> str:
        name = match.group(1) or match.group(2)
        return env.get(name, match.group(0))

    previous = None
    while previous != value:
        previous = value
        value = _VAR_RE.sub(repl, value)
    return value


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def parse_project_cshrc(text: str) -> Dict[str, Any]:
    """Return ``{"env": {...}, "aliases": {...}}`` from project.cshrc text."""
    env: Dict[str, str] = {}
    aliases: Dict[str, str] = {}
    depth = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head = line.split(None, 1)[0]
        # ``if (...) then`` opens a block; ``if (...) cmd`` without then is ignored.
        if head == "if" or line.startswith("if(") or line.startswith("if ("):
            if line.endswith("then"):
                depth += 1
            continue
        if head in ("else", "elseif"):
            continue  # still inside the same if/else block
        if head in ("endif", "end"):
            if depth:
                depth -= 1
            continue
        if head in _BLOCK_STARTS:
            depth += 1
            continue
        if depth:
            continue
        if head == "setenv":
            parts = line.split(None, 2)
            if len(parts) >= 2:
                value = _unquote(parts[2]) if len(parts) == 3 else ""
                env[parts[1]] = _expand(value, env)
        elif head == "alias":
            parts = line.split(None, 2)
            if len(parts) == 3:
                aliases[parts[1]] = _unquote(parts[2])
    return {"env": env, "aliases": aliases}


def locate_local_project(path: str) -> Dict[str, Any]:
    """Locate ``project.cshrc`` from a Windows/Linux project root or digital dir.

    Accepts ``<project>`` (containing ``digital/project.cshrc``) or the
    ``.../digital`` directory itself (containing ``project.cshrc``).
    Returns absolute paths, parsed environment and aliases.
    """
    root = Path(path).expanduser()
    if not root.is_absolute():
        root = root.resolve()
    if (root / "project.cshrc").is_file():
        digital_dir, project_root = root, root.parent
    elif (root / "digital" / "project.cshrc").is_file():
        project_root, digital_dir = root, root / "digital"
    else:
        raise FileNotFoundError(
            f"project.cshrc not found under {root} "
            "(expected <project>/digital/project.cshrc or <project>/project.cshrc)"
        )
    cshrc = digital_dir / "project.cshrc"
    parsed = parse_project_cshrc(cshrc.read_text(encoding="utf-8", errors="replace"))
    env = parsed["env"]
    missing = [key for key in PROJECT_ENV_KEYS if not env.get(key)]
    return {
        "project_root": str(project_root),
        "digital_dir": str(digital_dir),
        "cshrc_path": str(cshrc),
        "env": env,
        "aliases": parsed["aliases"],
        "missing_env": missing,
    }