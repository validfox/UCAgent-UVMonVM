"""Small document/label helpers shared by the UVMonVM Checkers."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Optional

_PLACEHOLDER_RES = (
    re.compile(r"\bTODO\b"),
    re.compile(r"\bTBD\b"),
    re.compile(r"\bFIXME\b"),
    re.compile(r"待补充|待填写|待完善|占位符?"),
)


def read_text(path: Path) -> Optional[str]:
    """Read UTF-8 text from ``path`` (None when it is missing or unreadable)."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def find_placeholders(text: str) -> List[str]:
    """Return the placeholder tokens still present in a document."""
    hits: List[str] = []
    for pattern in _PLACEHOLDER_RES:
        hits.extend(pattern.findall(text or ""))
    return hits


def find_ids(text: str, prefix: str) -> List[str]:
    """Unique document IDs such as ``F-1`` / ``TP-2`` / ``CG-3`` / ``TC-4``."""
    found = set(re.findall(rf"\b{re.escape(prefix)}-\d+\b", text or ""))
    return sorted(found, key=lambda item: int(item.split("-", 1)[1]))


def check_doc(
    root: Path,
    rel: str,
    *,
    headings: Iterable[str] = (),
    min_chars: int = 0,
) -> List[str]:
    """Validate that a required Markdown document exists, has headings and no placeholders."""
    path = Path(root) / rel
    if not path.is_file():
        return [f"missing required document: {rel}"]
    text = read_text(path) or ""
    issues: List[str] = []
    if len(text.strip()) < max(min_chars, 1):
        issues.append(f"document is empty: {rel}")
    for heading in headings:
        if heading not in text:
            issues.append(f"{rel} is missing heading {heading!r}")
    hits = find_placeholders(text)
    if hits:
        issues.append(f"{rel} contains placeholder text: {', '.join(sorted(set(hits)))}")
    return issues