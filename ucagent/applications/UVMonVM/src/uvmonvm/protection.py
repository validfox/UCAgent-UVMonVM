"""Baseline protection for existing project assets (adopt mode).

The task workspace links the shared project in place, so an agent edit rewrites the real
project files. ``preflight`` records a baseline (sha256 of existing assets) under the
read-only ``.ucagent/`` directory; every gate then refuses stages where existing assets
were rewritten or deleted, or where ``etc/*.f`` lost entries.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, List, Optional

MANIFEST_REL = ".ucagent/uvmonvm_protected.json"

# Files that must stay byte-identical.
_IMMUTABLE_FILES = (
    "digital/project.cshrc",
    "digital/dv/sim.setup",
)
# Trees whose existing files must stay byte-identical.
_IMMUTABLE_TREES = (
    "digital/dv/script",
    "digital/dv/uvc/_template",
    "digital/dv/env",
    "digital/dv/tb",
    "digital/dv/cortexm0",
)
# Trees where existing files are immutable but new files/directories may be added
# (new UVC under uvc/<name>_uvc, new tests under tests/<name>, new regr/ai_*.lst).
_IMMUTABLE_EXISTING = (
    "digital/dv/uvc",
    "digital/dv/tests",
    "digital/dv/regr",
)
# Files that may only grow: every baseline non-empty line must remain present.
_APPEND_ONLY = (
    "digital/dv/etc/env.f",
    "digital/dv/etc/tb.f",
)
# Directory where no new entries may appear beyond the baseline files.
_ETC = "digital/dv/etc"


def manifest_path(root) -> Path:
    """Location of the protection baseline inside the task workspace."""
    return Path(root) / MANIFEST_REL


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(root) -> Dict:
    """Capture the baseline hashes/lines of the existing project assets."""
    root = Path(root)
    files: Dict[str, str] = {}
    for rel in _IMMUTABLE_FILES:
        path = root / rel
        if path.is_file():
            files[rel] = _sha256(path)
    for tree in (*_IMMUTABLE_TREES, *_IMMUTABLE_EXISTING):
        directory = root / tree
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                files.setdefault(path.relative_to(root).as_posix(), _sha256(path))
    append_only: Dict[str, List[str]] = {}
    for rel in _APPEND_ONLY:
        path = root / rel
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            append_only[rel] = [line.strip() for line in text.splitlines() if line.strip()]
    etc = root / _ETC
    etc_files = sorted(
        path.relative_to(root).as_posix() for path in etc.iterdir() if path.is_file()
    ) if etc.is_dir() else []
    return {"version": 1, "files": files, "append_only": append_only, "etc_files": etc_files}


def load_manifest(root) -> Optional[Dict]:
    """Read an existing baseline (None when the workspace has none yet)."""
    path = manifest_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def ensure_manifest(root) -> Dict:
    """Record the baseline once; an existing baseline is never overwritten."""
    data = load_manifest(root)
    if data is not None:
        return data
    data = snapshot(root)
    path = manifest_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return data


def check(root) -> List[str]:
    """Compare the current workspace with the baseline; empty when the baseline is absent."""
    manifest = load_manifest(root)
    if manifest is None:
        return []
    root = Path(root)
    issues: List[str] = []
    for rel, digest in (manifest.get("files") or {}).items():
        path = root / rel
        if not path.is_file():
            issues.append(f"protected file is missing: {rel} (existing project assets must not be deleted)")
        elif _sha256(path) != digest:
            issues.append(
                f"protected file was modified: {rel} "
                "(existing project assets are read-only; add new files instead)"
            )
    for rel, lines in (manifest.get("append_only") or {}).items():
        path = root / rel
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        present = {line.strip() for line in text.splitlines() if line.strip()}
        missing = [line for line in lines if line not in present]
        if missing:
            issues.append(
                f"{rel} lost existing entries (this file is append-only): {', '.join(missing[:3])}"
            )
    etc = root / _ETC
    if etc.is_dir():
        allowed = set(manifest.get("etc_files") or [])
        for path in sorted(etc.iterdir()):
            rel = path.relative_to(root).as_posix()
            if path.is_dir() or rel not in allowed:
                issues.append(f"unexpected entry under {_ETC}: {rel} (only the baseline .f files are allowed)")
    return issues
