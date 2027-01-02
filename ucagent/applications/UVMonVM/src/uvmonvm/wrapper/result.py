"""Parse and validate gsim ``result.json`` (schema v1) for the UVMonVM workflow.

The verdict of a run belongs to gsim (``grievous.log`` banner); ``result.json``
carries the same status in machine-readable form.  These helpers only check
structure/consistency and never claim a run passed on their own.  They are
self-contained on purpose: plugins must only use UCAgent's public API.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

STATUSES = ("pass", "warn", "error")

_UVM_ERROR_RE = re.compile(r"UVM_ERROR\s*[:=]\s*(\d+)")
_UVM_FATAL_RE = re.compile(r"UVM_FATAL\s*[:=]\s*(\d+)")
_TEST_DONE_RE = re.compile(r"\[TEST_DONE\]|\btest_done\b", re.IGNORECASE)


class ResultError(ValueError):
    """``result.json`` is missing, unreadable or not a JSON object."""


def load_result(path: "str | Path") -> Dict[str, Any]:
    """Read one gsim result file; raise :class:`ResultError` on any problem."""
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as error:
        raise ResultError(f"cannot read result.json: {file} ({error})") from error
    try:
        obj = json.loads(text)
    except ValueError as error:
        raise ResultError(f"invalid result.json: {file} ({error})") from error
    if not isinstance(obj, dict):
        raise ResultError(f"result.json root must be a JSON object: {file}")
    return obj


def _as_int(value: Any) -> Any:
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _coverage_check(obj: Dict[str, Any], issues: List[str], warnings: List[str], kind: Any) -> None:
    coverage = obj.get("coverage")
    if coverage is None:
        return
    if not isinstance(coverage, dict):
        issues.append("coverage must be an object")
        return
    enabled = coverage.get("enabled", coverage.get("enable"))
    report_dir = coverage.get("report_dir")
    if enabled and kind == "regression" and not (isinstance(report_dir, str) and report_dir.strip()):
        issues.append("coverage.report_dir is empty for a coverage-enabled regression")
    if enabled and kind == "sim" and not (isinstance(report_dir, str) and report_dir.strip()):
        warnings.append("single-sim coverage.report_dir is empty (coverage is produced by regression -cov -cm)")
    overall = coverage.get("overall_percent")
    metrics = coverage.get("metrics")
    if isinstance(metrics, dict) and metrics.get("score") is not None and overall is not None:
        try:
            same = float(overall) == float(metrics.get("score"))
        except (TypeError, ValueError):
            same = False
            issues.append("coverage.overall_percent / metrics.score are not numeric")
        if not same and not any("not numeric" in item for item in issues):
            issues.append(f"coverage.overall_percent ({overall}) != coverage.metrics.score ({metrics.get('score')})")
    elif overall is None and isinstance(metrics, dict) and kind == "regression" and enabled:
        warnings.append("coverage.overall_percent missing")


def validate_result(obj: Dict[str, Any]) -> Dict[str, Any]:
    """Validate structure/consistency of a gsim result object.

    Returns ``{"ok", "issues", "warnings", "summary"}``; ``ok`` is False when a
    structural gate fails.  This is not the pass/fail verdict of the run.
    """
    issues: List[str] = []
    warnings: List[str] = []
    if not isinstance(obj, dict):
        return {"ok": False, "issues": ["result must be a JSON object"], "warnings": [], "summary": {}}

    if obj.get("schema_version") != 1:
        issues.append("schema_version must be 1")
    kind = obj.get("kind")
    if kind not in ("sim", "regression"):
        issues.append("kind must be 'sim' or 'regression'")
    status = obj.get("status")
    if status not in STATUSES:
        issues.append(f"status must be one of {sorted(STATUSES)}")
    if not isinstance(obj.get("run_dir"), str) or not obj.get("run_dir"):
        issues.append("run_dir must be a non-empty string")

    tests: List[Any] = []
    if kind == "sim":
        for key in ("test", "seed"):
            if key not in obj:
                issues.append(f"{key} is required for kind=sim")
        if not isinstance(obj.get("test"), str) or not obj.get("test"):
            issues.append("test must be a non-empty string")
        if isinstance(obj.get("seed"), str):
            warnings.append("seed is a string; integer is preferred")
    elif kind == "regression":
        raw_tests = obj.get("tests")
        if not isinstance(raw_tests, list):
            issues.append("tests must be a list")
        else:
            tests = raw_tests
            by_test: Dict[str, List[Any]] = {}
            for index, item in enumerate(tests):
                if not isinstance(item, dict):
                    issues.append(f"tests[{index}] must be an object")
                    continue
                if not item.get("test") or not isinstance(item.get("test"), str):
                    issues.append(f"tests[{index}].test is missing")
                if not item.get("run_dir") or not isinstance(item.get("run_dir"), str):
                    issues.append(f"tests[{index}].run_dir is missing")
                item_status = item.get("status")
                if item_status not in STATUSES:
                    issues.append(f"tests[{index}].status invalid: {item_status!r}")
                if item.get("coverage") is not None:
                    warnings.append(f"tests[{index}].coverage present; per-run coverage is not expected")
                if "repeat_index" not in item:
                    warnings.append(f"tests[{index}].repeat_index missing")
                by_test.setdefault(str(item.get("test")), []).append(item.get("repeat_index"))
            # completion-order arrays are accepted; report a hint only
            for name, indexes in by_test.items():
                if all(isinstance(v, int) for v in indexes) and indexes != sorted(indexes):
                    warnings.append(f"tests[] for {name} are not sorted by repeat_index: {indexes}")
        counts = {"pass": 0, "warn": 0, "error": 0}
        for item in tests:
            if isinstance(item, dict) and item.get("status") in counts:
                counts[item["status"]] += 1
        summary = obj.get("summary")
        if not isinstance(summary, dict):
            issues.append("summary must be an object")
        else:
            total = _as_int(summary.get("total"))
            if total != len(tests):
                issues.append(f"summary.total ({summary.get('total')}) != len(tests) ({len(tests)})")
            for key in counts:
                if _as_int(summary.get(key)) != counts[key]:
                    issues.append(f"summary.{key} ({summary.get(key)}) != tests count ({counts[key]})")
        if status in STATUSES and tests:
            expected = "error" if counts["error"] else ("warn" if counts["warn"] else "pass")
            if status != expected:
                issues.append(f"top-level status ({status}) inconsistent with tests (expected {expected})")

    _coverage_check(obj, issues, warnings, kind)
    return {"ok": not issues, "issues": issues, "warnings": warnings, "summary": summarize_result(obj)}


def summarize_result(obj: Dict[str, Any]) -> Dict[str, Any]:
    """Compact summary for UI display / receipts."""
    if not isinstance(obj, dict):
        return {}
    kind = obj.get("kind")
    coverage = obj.get("coverage") if isinstance(obj.get("coverage"), dict) else None
    out: Dict[str, Any] = {
        "kind": kind,
        "status": obj.get("status"),
        "project": obj.get("project"),
        "run_dir": obj.get("run_dir"),
        "message": obj.get("message", ""),
    }
    if kind == "sim":
        out.update({"test": obj.get("test"), "seed": obj.get("seed"), "log": obj.get("log"),
                    "compile_ok": obj.get("compile_ok"), "sim_done": obj.get("sim_done")})
    elif kind == "regression":
        out.update({"summary": obj.get("summary"), "regr_lists": obj.get("regr_lists"), "groups": obj.get("groups")})
        tests = obj.get("tests") if isinstance(obj.get("tests"), list) else []
        out["tests"] = [
            {"test": item.get("test"), "seed": item.get("seed"), "repeat_index": item.get("repeat_index"),
             "status": item.get("status"), "run_dir": item.get("run_dir")}
            for item in tests if isinstance(item, dict)
        ]
    if coverage is not None:
        out["coverage"] = {
            "enabled": coverage.get("enabled", coverage.get("enable")),
            "report_dir": coverage.get("report_dir"),
            "overall_percent": coverage.get("overall_percent"),
            "metrics": coverage.get("metrics"),
        }
    return out


def coverage_percent(obj: Dict[str, Any]) -> Optional[float]:
    """Return ``coverage.overall_percent`` as float (or None when absent)."""
    coverage = obj.get("coverage") if isinstance(obj, dict) else None
    if not isinstance(coverage, dict):
        return None
    value = coverage.get("overall_percent")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def coverage_met(obj: Dict[str, Any], target: float = 100.0) -> bool:
    """True when coverage is enabled and ``overall_percent(SCORE) >= target``."""
    coverage = obj.get("coverage") if isinstance(obj, dict) else None
    if not isinstance(coverage, dict):
        return False
    if not coverage.get("enabled", coverage.get("enable")):
        return False
    percent = coverage_percent(obj)
    return percent is not None and percent >= float(target)


def parse_uvm_report(text: str) -> Dict[str, Any]:
    """Extract UVM summary counts and the test-done marker from a simulation log."""
    text = text or ""
    errors = _UVM_ERROR_RE.findall(text)
    fatals = _UVM_FATAL_RE.findall(text)
    return {
        "uvm_error": int(errors[-1]) if errors else None,
        "uvm_fatal": int(fatals[-1]) if fatals else None,
        "test_done": bool(_TEST_DONE_RE.search(text)),
    }


def uvm_verdict(obj: Dict[str, Any], log_text: str = "") -> Dict[str, Any]:
    """Combine ``result.json``'s optional ``uvm`` block with the sim log.

    Preferred source is a structured ``uvm`` object (schema draft in the gsim
    notes); gsim's current writer omits it, so the log is parsed instead.
    """
    block = obj.get("uvm") if isinstance(obj, dict) else None
    if isinstance(block, dict) and any(key in block for key in ("error", "fatal", "test_done")):
        return {
            "uvm_error": block.get("error"),
            "uvm_fatal": block.get("fatal"),
            "test_done": bool(block.get("test_done")),
            "source": "result.json",
        }
    parsed = parse_uvm_report(log_text)
    parsed["source"] = "log"
    return parsed


def read_sim_log(receipt_path: "str | Path", obj: Dict[str, Any]) -> str:
    """Read the archived ``latest_sim.log`` next to a receipt, else result.log."""
    receipt = Path(receipt_path)
    candidates: List[Path] = [receipt.parent / "latest_sim.log"]
    log = obj.get("log") if isinstance(obj, dict) else None
    if isinstance(log, str) and log:
        candidates.append(Path(log))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return ""


def review_receipt(path: "str | Path") -> Dict[str, Any]:
    """Full review of one receipt file: structural validation + summary + data."""
    try:
        obj = load_result(path)
    except ResultError as error:
        return {"ok": False, "issues": [str(error)], "warnings": [], "summary": {}, "data": {}, "path": str(path)}
    review = validate_result(obj)
    review.update({"data": obj, "path": str(path)})
    return review


def list_receipts(receipts_dir: "str | Path") -> List[Path]:
    """All ``result.json`` files under ``receipts_dir`` (sorted, stable; hidden dirs like ``.previous`` skipped)."""
    root = Path(receipts_dir)
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.glob("**/result.json") if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(root).parts)
    )