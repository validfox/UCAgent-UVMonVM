"""UvmRun: run gsim on the remote VM through the public remote API and archive the receipt."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Literal

from pydantic import BaseModel, ConfigDict, Field

from ucagent import PluginContext, UCTool, remote_load_preferences, remote_run_gsim_receipt

from ..wrapper.result import review_receipt

RECEIPT_NAMES = ("compile", "smoke", "case_run", "coverage", "final_regression")
DEFAULT_RECEIPT = {"single": "smoke", "regression": "case_run"}

# Per-workspace memory of the last successful / failed invocation (anti-doom-loop helpers, 2027-01-02):
# small models repeat an identical failing call or silently drift parameters; the tool answers with
# the exact diff against the last working arguments instead of another opaque gsim failure.
_RUN_STATE: Dict[str, Dict[str, Any]] = {}
_COMPARE_KEYS = ("mode", "test", "regr_list", "group", "block", "seed", "cov", "wave", "clean", "receipt_name")
# timeout_s/save are excluded from the retry signature on purpose: only changing the timeout to dodge
# the identical-retry guard is exactly the failure pattern this guard exists for.


def _run_args(mode: str, test: str, regr_list: str, group: str, block: str, cov: bool, wave: bool,
              clean: bool, seed: str, receipt_name: str) -> Dict[str, Any]:
    return {"mode": mode, "test": test, "regr_list": regr_list, "group": group, "block": block,
            "cov": cov, "wave": wave, "clean": clean, "seed": seed, "receipt_name": receipt_name}


def _signature(args: Dict[str, Any]) -> tuple:
    return tuple(args[key] for key in _COMPARE_KEYS)


def _changed_since_success(args: Dict[str, Any], last_success: Dict[str, Any]) -> Dict[str, List[Any]]:
    return {key: [last_success.get(key), args.get(key)] for key in _COMPARE_KEYS
            if last_success.get(key) != args.get(key)}


class UvmRunArgs(BaseModel):
    """Arguments of the remote gsim execution tool."""

    model_config = ConfigDict(extra="forbid")
    mode: Literal["single", "regression"] = Field(
        default="single", description="single = one test via gsim -t; regression = gsim -r <list> -g <group>"
    )
    test: str = Field(default="", description="Test name for mode=single (gsim -t)")
    regr_list: str = Field(default="", description="Regression list file name under dv/regr/ (gsim -r)")
    group: str = Field(default="", description="Regression group name (gsim -g); must match the list's groups")
    block: str = Field(default="", description="Module-level block directory name (gsim -b); empty = top level. User-supplied.")
    cov: bool = Field(default=False, description="Collect coverage (-cov -cm) for regression")
    wave: bool = Field(default=False, description="Dump waveform (gsim -w, single mode)")
    clean: bool = Field(default=False, description="Clean the run directory first (gsim -c)")
    seed: str = Field(default="", description="Seed for single mode (gsim -s)")
    timeout_s: int = Field(default=1200, ge=10, le=7200, description="SSH/gsim timeout in seconds")
    receipt_name: str = Field(
        default="", description="Receipt folder under {OUT}/receipts/: compile/smoke/case_run/coverage/final_regression "
                                 "(default: smoke for single, case_run for regression)"
    )
    save: bool = Field(default=True, description="Archive the receipt under {OUT}/receipts/ (False = scratch only)")


def _project_name(root: Path) -> str:
    """Project name from digital/project.cshrc (PRJ_NAME), else the workspace directory name."""
    try:
        text = (root / "digital" / "project.cshrc").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    match = (re.search(r"(?m)^\s*setenv\s+PRJ_NAME\s+(\S+)", text)
             or re.search(r"(?m)^\s*set\s+PRJ_NAME\s*=\s*(\S+)", text))
    if match:
        return match.group(1).strip("\"'")
    return root.name


def _default_linux_path(host: str, project_name: str) -> str:
    """``~/projects/<PRJ_NAME>`` expanded for ``user@host`` SSH targets."""
    user = host.split("@", 1)[0].strip() if "@" in host else ""
    if not user or not project_name:
        return ""
    return f"/home/{user}/projects/{project_name}"


class UvmRun(UCTool):
    """Run gsim over SSH (via the public remote API) and archive its receipt."""

    name: str = "UvmRun"
    description: str = (
        "Run gsim on the remote Linux VM through the configured SSH remote (Web /remote/ page) and archive "
        "result.json + grievous.log + latest_sim.log + receipt.json under {OUT}/receipts/<receipt_name>/ "
        "(compile/smoke/case_run/coverage/final_regression; same name overwrites). "
        "Values must not start with '-'; block is the user-supplied module directory name. "
        "Returns the receipt path, structural review (issues/warnings) and summary. "
        "The pass/fail verdict is still decided by the stage Checkers and gsim's own status."
    )
    args_schema: type[BaseModel] = UvmRunArgs
    workspace: str
    output_dir: str = "ai-docs"

    def _run(
        self,
        mode: str = "single",
        test: str = "",
        regr_list: str = "",
        group: str = "",
        block: str = "",
        cov: bool = False,
        wave: bool = False,
        clean: bool = False,
        seed: str = "",
        timeout_s: int = 1200,
        receipt_name: str = "",
        save: bool = True,
    ) -> dict:
        root = Path(self.workspace).resolve()
        issues: List[str] = []
        for label, value in (("test", test), ("regr_list", regr_list), ("group", group), ("block", block), ("seed", seed)):
            if str(value or "").strip().startswith("-"):
                issues.append(f"{label} must not start with '-'")
        name = (receipt_name or DEFAULT_RECEIPT.get(mode, "smoke")).strip()
        if name not in RECEIPT_NAMES:
            issues.append(f"receipt_name must be one of {list(RECEIPT_NAMES)}")
        if mode == "single" and not test.strip():
            issues.append("test is required for mode=single")
        if mode == "regression" and not regr_list.strip():
            issues.append("regr_list is required for mode=regression")
        if issues:
            return {
                "ok": False,
                "error_code": "INVALID_ARGUMENTS",
                "error": "; ".join(issues),
                "next_action": "Fix the arguments: gsim flags must not start with '-', receipt_name must be one of "
                               f"{list(RECEIPT_NAMES)}, single needs test, regression needs regr_list/group.",
            }
        args = _run_args(mode, test.strip(), regr_list.strip(), group.strip(), block.strip(),
                         bool(cov), bool(wave), bool(clean), str(seed or "").strip(), name)
        state = _RUN_STATE.setdefault(str(root), {})

        # Identical-failed-retry guard: rerunning the exact same failing invocation (ignoring the
        # timeout) cannot produce a different result -- point the model at its own change instead.
        if state.get("last_failed_signature") == _signature(args):
            last_success = state.get("last_success") or {}
            payload = {
                "ok": False,
                "error_code": "IDENTICAL_FAILED_RETRY",
                "error": "this invocation has the same parameters as the previous failed UvmRun "
                         "(only timeout/save may differ); rerunning it unchanged cannot succeed",
                "last_success": last_success or None,
                "changed_since_last_success": _changed_since_success(args, last_success) if last_success else None,
                "next_action": "Diff your parameters against last_success and revert the changed ones "
                               "(usually drop block for a top-level project), or fix a different root cause.",
            }
            return payload

        # Unknown-block guard: gsim fails within seconds on -b <missing block> and the error text does
        # not say why, so reject it here with the concrete fact and the working invocation.
        blk = block.strip()
        if blk and not any(
            (root / cand / blk).is_dir() for cand in ("digital/design", "digital/dv")
        ) and not (root / blk / "dv").is_dir():
            last_success = state.get("last_success") or {}
            return {
                "ok": False,
                "error_code": "UNKNOWN_BLOCK",
                "error": f"block '{blk}' does not exist (no digital/design/{blk}, digital/dv/{blk} or {blk}/dv "
                         "directory); gsim -b would fail immediately without producing a receipt",
                "last_success": last_success or None,
                "changed_since_last_success": _changed_since_success(args, last_success) if last_success else None,
                "next_action": "Top-level projects must not pass block: rerun UvmRun with block omitted/empty "
                               "(the same arguments as the last successful run).",
            }
        try:
            prefs: Dict[str, Any] = remote_load_preferences() or {}
        except Exception as error:  # noqa: BLE001 - report the configuration problem to the model
            return {
                "ok": False,
                "error_code": "REMOTE_CONFIG_ERROR",
                "error": f"cannot read remote preferences: {error}",
                "next_action": "Open the Web /remote/ page and save the SSH target and project paths.",
            }
        host = str(prefs.get("host") or "").strip()
        if not host:
            return {
                "ok": False,
                "error_code": "REMOTE_NOT_CONFIGURED",
                "error": "remote host is not configured",
                "next_action": "Open the Web /remote/ page, fill the SSH host and Windows/Linux project paths, then save.",
            }
        windows_path = str(prefs.get("windows_path") or "").strip() or str(root)
        linux_path = str(prefs.get("linux_path") or "").strip()
        if not linux_path:
            linux_path = _default_linux_path(host, _project_name(root))
            if not linux_path:
                return {
                    "ok": False,
                    "error_code": "REMOTE_NOT_CONFIGURED",
                    "error": "linux_path is empty and cannot be derived (host needs user@host form or configure linux_path)",
                    "next_action": "Set the Linux project path (default ~/projects/<PRJ_NAME>) on the Web /remote/ page.",
                }
        try:
            result = remote_run_gsim_receipt(
                host, windows_path, linux_path,
                mode=mode, test=test.strip(), seed=str(seed or "").strip(), wave=bool(wave), clean=bool(clean),
                block=block.strip(), regr_list=regr_list.strip(), group=group.strip(), cov=bool(cov),
                load_bashrc=bool(prefs.get("load_bashrc")), timeout=float(timeout_s),
                receipt_name=name, output_dir=self.output_dir, save=bool(save),
            )
        except Exception as error:  # noqa: BLE001 - SSH/remote failures go back to the model as data
            return {"ok": False, "error_code": "REMOTE_RUN_ERROR", "error": str(error),
                    "next_action": "Check the SSH connectivity / /remote/ configuration, then retry."}

        archive = Path(result.get("receipt_dir") or "")
        result_file = archive / "result.json"
        local_review = review_receipt(result_file) if result_file.is_file() else {}
        remote_review = result.get("review") or {}
        if bool(result.get("ok")):
            review = {
                "ok": bool(local_review.get("ok", remote_review.get("ok", False))),
                "issues": list(local_review.get("issues", remote_review.get("issues", []))),
                "warnings": list(local_review.get("warnings", remote_review.get("warnings", []))),
                "summary": local_review.get("summary") or remote_review.get("summary") or {},
            }
        else:
            review = {
                "ok": False,
                "issues": list(remote_review.get("issues") or local_review.get("issues")
                               or ["gsim run produced no valid receipt"]),
                "warnings": list(remote_review.get("warnings") or local_review.get("warnings") or []),
                "summary": remote_review.get("summary") or local_review.get("summary") or {},
            }
        receipt_rel = str(result.get("receipt_rel_path") or "")
        ok = bool(result.get("ok"))
        payload: Dict[str, Any] = {
            "ok": ok,
            "run_id": result.get("run_id", ""),
            "mode": mode,
            "args": result.get("args", []),
            "exit_code": result.get("exit_code"),
            "timed_out": bool(result.get("timed_out")),
            "duration_s": result.get("duration_s"),
            "receipt": receipt_rel,
            "result_review": review,
            "stdout_tail": result.get("stdout_tail", ""),
        }
        if ok:
            state["last_success"] = dict(args)
            state.pop("last_failed_signature", None)
        if not ok:
            payload["error_code"] = "REMOTE_RUN_FAILED"
            payload["error"] = "; ".join(review["issues"]) or "gsim run produced no valid receipt"
            last_success = state.get("last_success") or {}
            changed = _changed_since_success(args, last_success) if last_success else {}
            if changed:
                payload["changed_since_last_success"] = changed
            previous = str(result.get("previous_receipt_dir") or "")
            if previous:
                payload["previous_receipt_dir"] = previous
            payload["next_action"] = (
                "Read the result review issues and gsim stdout tail, fix the environment or test, then rerun UvmRun."
                + (" First revert changed_since_last_success to the last successful values "
                   "(or rerun with exactly those arguments); the previous receipt is preserved under "
                   f"{previous}." if changed or previous else "")
            )
            if not bool(result.get("timed_out")):
                # Deterministic failure: remember it so an identical rerun is rejected with guidance.
                state["last_failed_signature"] = _signature(args)
        return payload


def create_tools(context: PluginContext) -> list:
    """Bind the execution and receipt tools to the active workspace and output directory."""
    from .uvm_result import UvmResult

    workspace = str(context.workspace)
    output_dir = str(context.output_dir or "ai-docs")
    return [UvmResult(workspace=workspace, output_dir=output_dir),
            UvmRun(workspace=workspace, output_dir=output_dir)]