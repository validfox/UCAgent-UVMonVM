"""UvmResult: list/review gsim receipts archived under {OUT}/receipts/."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ucagent import PluginContext, UCTool

from ..wrapper.result import list_receipts, review_receipt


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
                items.append({
                    "receipt": path.relative_to(root).as_posix(),
                    "ok": bool(review.get("ok")),
                    "issues": review.get("issues", []),
                    "kind": summary.get("kind"),
                    "status": summary.get("status"),
                    "coverage": (summary.get("coverage") or {}).get("overall_percent"),
                })
            return {"ok": True, "action": "list", "receipts": items}
        if not receipt:
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "receipt is required for action=show",
                "next_action": "Pass a workspace-relative path like ai-docs/receipts/smoke/result.json.",
            }
        target = (root / receipt).resolve()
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
        return {
            "ok": bool(review.get("ok")),
            "action": "show",
            "receipt": relative,
            "issues": review.get("issues", []),
            "warnings": review.get("warnings", []),
            "summary": review.get("summary", {}),
        }


def create_tools(context: PluginContext) -> list:
    """Bind the receipt inspector to the active workspace and output directory."""
    return [
        UvmResult(
            workspace=str(context.workspace),
            output_dir=str(context.output_dir or "ai-docs"),
        )
    ]