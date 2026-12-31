"""Parse, validate and summarize gsim's ``result.json`` (schema v1).

The verdict of a run is still gsim's ``grievous.log`` banner; ``result.json``
carries the same status in machine-readable form.  These helpers only check
structure/consistency and never claim a run passed on their own.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

_STATUSES = {"pass", "warn", "error"}
_RESULT_LINE = re.compile(r"^GSIM_RESULT_JSON=(.+)$", re.M)


def extract_result_json_path(text: str) -> str:
    """Return the last ``GSIM_RESULT_JSON=<path>`` value found in text/log."""
    matches = [item.strip() for item in _RESULT_LINE.findall(text or "")]
    return matches[-1] if matches else ""


def parse_result_json(text: str) -> Dict[str, Any]:
    try:
        obj = json.loads(text)
    except Exception as error:  # json.JSONDecodeError / UnicodeDecodeError
        raise ValueError(f"invalid result.json: {error}") from error
    if not isinstance(obj, dict):
        raise ValueError("result.json root must be a JSON object")
    return obj


def _as_int(value: Any) -> Any:
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _coverage_check(obj: Dict[str, Any], issues: List[str], warnings: List[str], kind: str) -> None:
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
        warnings.append("single-sim coverage.report_dir is empty (expected: coverage report is only produced by regression -cov -cm)")
    overall = coverage.get("overall_percent")
    metrics = coverage.get("metrics")
    if isinstance(metrics, dict) and metrics.get("score") is not None and overall is not None:
        if float(overall) != float(metrics.get("score")):
            issues.append(f"coverage.overall_percent ({overall}) != coverage.metrics.score ({metrics.get('score')})")
    elif overall is None and isinstance(metrics, dict) and kind == "regression" and enabled:
        warnings.append("coverage.overall_percent missing")


def review_gsim_result(obj: Dict[str, Any]) -> Dict[str, Any]:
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
    if status not in _STATUSES:
        issues.append(f"status must be one of {sorted(_STATUSES)}")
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
                if item_status not in _STATUSES:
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
        if status in _STATUSES and tests:
            expected = "error" if counts["error"] else ("warn" if counts["warn"] else "pass")
            if status != expected:
                issues.append(f"top-level status ({status}) inconsistent with tests (expected {expected})")

    _coverage_check(obj, issues, warnings, kind)
    result = {"ok": not issues, "issues": issues, "warnings": warnings, "summary": summarize_gsim_result(obj)}
    return result


def summarize_gsim_result(obj: Dict[str, Any]) -> Dict[str, Any]:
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
        out.update({"test": obj.get("test"), "seed": obj.get("seed"), "log": obj.get("log")})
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