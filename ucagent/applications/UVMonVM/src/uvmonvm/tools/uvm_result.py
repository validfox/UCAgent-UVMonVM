"""UvmResult: list/review gsim receipts archived under {OUT}/receipts/."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ucagent import PluginContext, UCTool, remote_input_fingerprint

from ..wrapper.result import list_receipts, review_receipt


def _receipt_meta(result_path: Path) -> Dict[str, Any]:
    """Read the sibling receipt.json (run metadata + fingerprint) when present."""
    meta_path = result_path.parent / "receipt.json"
    if not meta_path.is_file():
        return {}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _stale_flag(meta: Dict[str, Any], root: Path) -> Optional[bool]:
    """None when no fingerprint is recorded, else whether it differs from the current sources."""
    recorded = str(meta.get("input_fingerprint") or "").strip()
    if not recorded:
        return None
    try:
        current = remote_input_fingerprint(str(root))
    except Exception:  # noqa: BLE001 - metadata must not break the listing
        return None
    return bool(current) and recorded != current


class UvmResultArgs(BaseModel):
    """Arguments of the read-only receipt inspector."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["list", "show"] = Field(
        default="list",
        description="list = list every receipt under {OUT}/receipts; show = review one receipt result.json",
    )
    receipt: str = Field(
        default="",
        description="Workspace-relative path of a receipt result.json (required when action=show)",
    )


class UvmResult(UCTool):
    """Read-only view of gsim result.json receipts (validation summary, never a rerun)."""

    name: str = "UvmResult"
    description: str = (
        "List or review gsim result.json receipts archived under {OUT}/receipts/<name>/result.json. "
        "Returns the structural review (issues/warnings) and the compact summary "
        "(kind/status/summary/tests/coverage). It never reruns gsim and never decides a run passed; "
        "pass/fail gates belong to the stage Checkers."
    )
    args_schema: type[BaseModel] = UvmResultArgs
    workspace: str
    output_dir: str = "ai-docs"

    def _run(self, action: str = "list", receipt: str = "") -> dict:
        root = Path(self.workspace).resolve()
        receipts_root = root / self.output_dir / "receipts"
        if action == "list":
            items = []
            for path in list_receipts(receipts_root):
                review = review_receipt(path)
                summary = review.get("summary") or {}
                meta = _receipt_meta(path)
                items.append({
                    "receipt": path.relative_to(root).as_posix(),
                    "ok": bool(review.get("ok")),
                    "issues": review.get("issues", []),
                    "kind": summary.get("kind"),
                    "status": summary.get("status"),
                    "coverage": (summary.get("coverage") or {}).get("overall_percent"),
                    "run_id": meta.get("run_id"),
                    "created_at": meta.get("created_at"),
                    "stale": _stale_flag(meta, root),
                })
            return {"ok": True, "action": "list", "receipts": items}
        if not receipt:
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "receipt is required for action=show",
                "next_action": "Pass a workspace-relative path like ai-docs/receipts/smoke/result.json.",
            }
        # Lexical containment only: do NOT Path.resolve() the target. In adopt-mode workspaces
        # {OUT} (ai-docs) is a junction/symlink to the shared project, so resolving it would move the
        # path outside the workspace root and reject every real receipt (PATH_OUTSIDE_WORKSPACE bug).
        raw = Path(str(receipt).strip().replace("\\", "/"))
        if raw.is_absolute() or ".." in raw.parts:
            return {
                "ok": False,
                "error_code": "PATH_OUTSIDE_WORKSPACE",
                "error": "receipt must be a workspace-relative path without '..' segments",
                "next_action": "Use a workspace-relative receipts path like ai-docs/receipts/compile/result.json.",
            }
        target = root / raw
        try:
            relative = target.relative_to(root).as_posix()
        except ValueError:
            return {
                "ok": False,
                "error_code": "PATH_OUTSIDE_WORKSPACE",
                "error": "receipt must stay inside the workspace",
                "next_action": "Use a workspace-relative receipts path.",
            }
        if not target.is_file():
            return {
                "ok": False,
                "error_code": "RECEIPT_NOT_FOUND",
                "error": f"receipt not found: {relative}",
                "next_action": "Run UvmResult with action=list to see available receipts.",
            }
        review = review_receipt(target)
        meta = _receipt_meta(target)
        return {
            "ok": bool(review.get("ok")),
            "action": "show",
            "receipt": relative,
            "issues": review.get("issues", []),
            "warnings": review.get("warnings", []),
            "summary": review.get("summary", {}),
            "receipt_meta": {
                "run_id": meta.get("run_id"),
                "created_at": meta.get("created_at"),
                "mode": meta.get("mode"),
                "args": meta.get("args"),
                "exit_code": meta.get("exit_code"),
                "timed_out": meta.get("timed_out"),
                "duration_s": meta.get("duration_s"),
                "input_fingerprint": meta.get("input_fingerprint"),
                "rtl_fingerprint": meta.get("rtl_fingerprint"),
                "dv_fingerprint": meta.get("dv_fingerprint"),
            } if meta else None,
            "stale": _stale_flag(meta, root),
        }


def create_tools(context: PluginContext) -> list:
    """Bind the receipt inspector to the active workspace and output directory."""
    return [
        UvmResult(
            workspace=str(context.workspace),
            output_dir=str(context.output_dir or "ai-docs"),
        )
    ]