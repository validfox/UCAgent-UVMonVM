"""Run gsim on the Linux VM over SSH and archive the result (P1 / W3)."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .cshrc import locate_local_project
from .result import extract_result_json_path, parse_result_json, review_gsim_result
from .ssh import ExecResult, RemoteError, run_remote, tcsh_quote

_FINGERPRINT_SUFFIXES = {".sv", ".svh", ".v", ".vh", ".f", ".c", ".h", ".mk", ".yaml", ".yml"}
_FINGERPRINT_NAMES = {"sim.setup", "project.cshrc"}


def _single(value: Any) -> str:
    return "'" + str(value).replace("'", "'\\''") + "'"


def build_gsim_args(
    mode: str = "single", *, test: str = "", seed: str = "", wave: bool = False,
    clean: bool = False, block: str = "", regr_list: str = "", group: str = "",
    cov: bool = False,
) -> List[str]:
    """Build gsim flags. Values are validated by the caller (no leading '-')."""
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
    return f"cd {tcsh_quote(digital_dir)} && source project.cshrc && python3 \"$DV_ROOT/script/grievous.py\" {quoted_args}"


def _fingerprint_groups(project_root: str) -> Tuple[List[Path], List[Path]]:
    """Collect (rtl_side, dv_side) source files for the fingerprint.

    dv side: digital/project.cshrc + digital/dv/** source files (UVC/tests/env/sim.setup/.f).
    rtl side: digital/design/** source files + any other digital/** RTL/model file lists outside dv.
    """
    root = Path(project_root)
    digital = root / "digital"
    dv = digital / "dv"
    design = digital / "design"
    dv_files: List[Path] = []
    rtl_files: List[Path] = []
    cshrc = digital / "project.cshrc"
    if cshrc.is_file():
        dv_files.append(cshrc)

    def wanted(path: Path) -> bool:
        return path.suffix.lower() in _FINGERPRINT_SUFFIXES or path.name in _FINGERPRINT_NAMES

    if dv.is_dir():
        for path in dv.rglob("*"):
            if path.is_file() and wanted(path):
                dv_files.append(path)
    if design.is_dir():
        for path in design.rglob("*"):
            if path.is_file() and wanted(path):
                rtl_files.append(path)
    if digital.is_dir():
        rtl_suffixes = {".f", ".sv", ".svh", ".v", ".vh", ".s", ".inc", ".mem", ".hex"}
        for path in digital.rglob("*"):
            if not path.is_file() or path in dv_files or path == cshrc:
                continue
            if design in path.parents:
                continue
            if path.suffix.lower() in rtl_suffixes or path.name in _FINGERPRINT_NAMES:
                rtl_files.append(path)

    def unique(paths: List[Path]) -> List[Path]:
        seen = {}
        for path in paths:
            try:
                seen[path.resolve()] = path
            except OSError:
                continue
        return list(seen.values())

    return unique(rtl_files), unique(dv_files)


def _hash_paths(root: Path, files: List[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        try:
            relative = path.relative_to(root).as_posix()
            digest.update(relative.encode("utf-8") + b"\0")
            digest.update(path.read_bytes())
        except OSError:
            continue
    return digest.hexdigest()


def split_fingerprints(project_root: str) -> Dict[str, str]:
    """Return combined + split (RTL side / dv verification side) source fingerprints."""
    root = Path(project_root)
    rtl_files, dv_files = _fingerprint_groups(project_root)
    return {
        "input_fingerprint": _hash_paths(root, rtl_files + dv_files),
        "rtl_fingerprint": _hash_paths(root, rtl_files),
        "dv_fingerprint": _hash_paths(root, dv_files),
    }


def input_fingerprint(project_root: str) -> str:
    """Combined source fingerprint over RTL + dv verification sources (stale-receipt check)."""
    return split_fingerprints(project_root)["input_fingerprint"]


def _tail(text: str, limit: int = 2000) -> str:
    return (text or "")[-limit:]


def _fetch_text(config: Dict[str, Any], remote_path: str, runner: Callable, timeout: float = 30.0) -> Optional[str]:
    if not remote_path:
        return None
    try:
        result = runner(config, f"cat {tcsh_quote(remote_path)}", timeout)
    except RemoteError:
        return None
    if result.exit_code != 0 or result.timed_out:
        return None
    return result.stdout


def _remote_epoch(config: Dict[str, Any], runner: Callable, timeout: float = 15.0) -> Optional[int]:
    """Current epoch seconds on the VM (used to reject stale result.json files)."""
    try:
        result = runner(config, "date +%s", timeout)
    except RemoteError:
        return None
    if result.exit_code != 0 or result.timed_out:
        return None
    try:
        return int(result.stdout.strip().splitlines()[-1].strip())
    except (IndexError, ValueError):
        return None


def _recent_result_paths(config: Dict[str, Any], digital_dir: str, since_epoch: float, runner: Callable) -> List[str]:
    """result.json files under $SIM_ROOT whose mtime is at/after since_epoch (newest first)."""
    script = (
        f"cd {tcsh_quote(digital_dir)} && source project.cshrc && "
        'find "$SIM_ROOT" -maxdepth 3 -name result.json -printf "%T@ %p\\n" | sort -nr'
    )
    try:
        found = runner(config, script, 30.0)
    except RemoteError:
        return []
    if found.exit_code != 0 or found.timed_out:
        return []
    paths: List[str] = []
    for line in found.stdout.splitlines():
        parts = line.strip().split(" ", 1)
        if len(parts) != 2:
            continue
        try:
            timestamp = float(parts[0])
        except ValueError:
            continue
        path = parts[1].strip()
        if path.endswith("result.json") and timestamp >= since_epoch:
            paths.append(path)
    return paths


def _result_matches(obj: Dict[str, Any], *, mode: str, test: str, block: str, group: str, regr_list: str) -> bool:
    """Make sure a result.json actually belongs to this invocation (kind/test/group/list)."""
    if not isinstance(obj, dict) or obj.get("schema_version") != 1:
        return False
    kind = obj.get("kind")
    if mode == "regression":
        if kind != "regression":
            return False
        groups = [str(item).lower() for item in (obj.get("groups") or [])]
        if group and group.lower() not in groups:
            return False
        if regr_list:
            lists = [str(item) for item in (obj.get("regr_lists") or [])]
            if lists and not any(item == regr_list or item.endswith("/" + regr_list) for item in lists):
                return False
        return True
    if kind != "sim":
        return False
    if test and str(obj.get("test") or "") != test:
        return False
    if block and str(obj.get("block") or "") != block:
        return False
    return True


def run_gsim(
    host: str,
    windows_path: str,
    linux_path: str,
    *,
    mode: str = "single",
    test: str = "",
    seed: str = "",
    wave: bool = False,
    clean: bool = False,
    block: str = "",
    regr_list: str = "",
    group: str = "",
    cov: bool = False,
    load_bashrc: bool = False,
    timeout: float = 1200.0,
    connect_timeout: int = 15,
    archive_root: Optional[str] = None,
    runner: Callable[[Dict[str, Any], str, float], ExecResult] = run_remote,
) -> Dict[str, Any]:
    """Run gsim (single test or regression), read result.json and archive a receipt.

    ``runner`` is injectable for tests.  ``ok`` means the gsim result was valid
    and archived; whether tests passed is ``review.summary.status``.
    """
    local = locate_local_project(windows_path)
    linux_clean = (linux_path or "").strip().rstrip("/") or "/"
    digital_dir = linux_clean if linux_clean.endswith("/digital") else linux_clean + "/digital"
    config: Dict[str, Any] = {
        "host": (host or "").strip(),
        "connect_timeout": connect_timeout,
        "load_bashrc": bool(load_bashrc),
    }
    args = build_gsim_args(mode, test=test, seed=seed, wave=wave, clean=clean, block=block,
                           regr_list=regr_list, group=group, cov=cov)
    script = build_gsim_script(digital_dir, args)

    started = datetime.now(timezone.utc)
    start_epoch = _remote_epoch(config, runner)
    t0 = time.monotonic()
    try:
        executed = runner(config, script, timeout)
    except RemoteError as error:
        return {"ok": False, "error": str(error), "mode": mode, "args": args, "command": script}
    duration = round(time.monotonic() - t0, 3)

    # Gather result.json candidates produced by THIS run: GSIM_RESULT_JSON from
    # stdout first, then result.json files modified after the remote start time.
    marker_path = extract_result_json_path(executed.stdout)
    candidates: List[str] = []
    if marker_path:
        candidates.append(marker_path)
    if start_epoch is not None and not executed.timed_out:
        for recent in _recent_result_paths(config, digital_dir, start_epoch - 1, runner):
            if recent not in candidates:
                candidates.append(recent)

    raw_result = None
    obj: Optional[Dict[str, Any]] = None
    result_path = ""
    result_sha = None
    rejected: List[str] = []
    for candidate in candidates:
        text = _fetch_text(config, candidate, runner)
        if text is None:
            rejected.append(f"{candidate}: missing or unreadable")
            continue
        try:
            candidate_obj = parse_result_json(text)
        except ValueError as error:
            rejected.append(f"{candidate}: invalid JSON ({error})")
            continue
        if not _result_matches(candidate_obj, mode=mode, test=test, block=block, group=group, regr_list=regr_list):
            rejected.append(
                f"{candidate}: result does not match this {mode} run "
                f"(kind={candidate_obj.get('kind')!r}, test={candidate_obj.get('test')!r}, groups={candidate_obj.get('groups')!r})"
            )
            continue
        raw_result = text
        obj = candidate_obj
        result_path = candidate
        break

    if raw_result is None:
        missing = "no valid result.json produced by this run"
        if rejected:
            missing += "; rejected: " + "; ".join(rejected[:3])
        if marker_path:
            missing += " (gsim printed GSIM_RESULT_JSON but the file does not exist; check the single-mode result.json writer in grievous.py)"
        review = {"ok": False, "issues": [missing], "warnings": [], "summary": {}}
    else:
        review = review_gsim_result(obj)
        result_sha = hashlib.sha256(raw_result.encode("utf-8")).hexdigest()

    ok = bool(review.get("ok")) and not executed.timed_out

    # Archive artifacts into <project>/ai-docs/remote-runs/<run_id>/ (or archive_root for tests).
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + (block + "_" if block else "") + mode
    archive_dir = Path(archive_root) if archive_root else Path(local["project_root"]) / "ai-docs" / "remote-runs" / run_id
    archived: List[Dict[str, Any]] = []
    archive_error = ""
    receipt_path = ""

    def save(name: str, text: Optional[str]) -> None:
        if text is None:
            return
        try:
            archive_dir.mkdir(parents=True, exist_ok=True)
            target = archive_dir / name
            data = text.encode("utf-8", errors="replace")
            target.write_bytes(data)
            archived.append({"name": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
        except OSError as error:
            nonlocal archive_error
            archive_error = str(error)

    try:
        archive_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        archive_error = str(error)

    save("result.json", raw_result)
    result_dir = result_path.rsplit("/", 1)[0] if result_path else ""
    if result_dir:
        save("grievous.log", _fetch_text(config, result_dir + "/grievous.log", runner))
        save("latest_sim.log", _fetch_text(config, result_dir + "/latest_sim.log", runner))
        # C firmware compiler log (SoC tests): gsim's makefile redirects gcc output here.
        for gcc_name in ("gcc_0.log", "gcc_1.log"):
            save(gcc_name, _fetch_text(config, result_dir + "/" + gcc_name, runner))
        if isinstance(obj, dict):
            coverage = obj.get("coverage") if isinstance(obj.get("coverage"), dict) else {}
            report_dir = str(coverage.get("report_dir") or "").strip().rstrip("/")
            if report_dir:
                save("dashboard.html", _fetch_text(config, report_dir + "/dashboard.html", runner))

    fingerprints = split_fingerprints(local["project_root"])
    receipt: Dict[str, Any] = {
        "schema_version": 1,
        "kind": "gsim_run_receipt",
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": config["host"],
        "windows_project": local["project_root"],
        "linux_digital_dir": digital_dir,
        "mode": mode,
        "args": args,
        "command": script,
        "exit_code": executed.exit_code,
        "timed_out": executed.timed_out,
        "duration_s": duration,
        "started_at": started.isoformat(timespec="seconds"),
        "result_path": result_path,
        "result_sha256": result_sha,
        "input_fingerprint": fingerprints["input_fingerprint"],
        "rtl_fingerprint": fingerprints["rtl_fingerprint"],
        "dv_fingerprint": fingerprints["dv_fingerprint"],
        "review": review,
        "stdout_tail": _tail(executed.stdout),
        "stderr_tail": _tail(executed.stderr, 1000),
        "archived": archived,
    }
    if not archive_error:
        try:
            receipt_path = str(archive_dir / "receipt.json")
            (archive_dir / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as error:
            archive_error = str(error)
    else:
        archive_error = archive_error

    return {
        "ok": ok,
        "run_id": run_id,
        "mode": mode,
        "args": args,
        "command": script,
        "exit_code": executed.exit_code,
        "timed_out": executed.timed_out,
        "duration_s": duration,
        "result_path": result_path,
        "review": review,
        "archive_dir": str(archive_dir),
        "receipt_path": receipt_path,
        "archived": archived,
        "archive_error": archive_error,
        "stdout_tail": _tail(executed.stdout, 1000),
        "stderr_tail": _tail(executed.stderr, 500),
    }


# ---------------------------------------------------------------------------
# Shared "uvmonvm receipt" archive semantics (used by the UvmRun tool, Web API and CLI).
RECEIPT_NAMES = ("compile", "smoke", "case_run", "coverage", "final_regression")
DEFAULT_RECEIPT_NAMES = {"single": "smoke", "regression": "case_run"}
_RECEIPT_FILES = ("result.json", "grievous.log", "latest_sim.log", "receipt.json", "dashboard.html",
                  "gcc_0.log", "gcc_1.log")


def normalize_receipt_name(receipt_name: str, mode: str) -> str:
    """Return a valid uvmonvm receipt name ('' -> default by mode)."""
    name = (receipt_name or "").strip() or DEFAULT_RECEIPT_NAMES.get(mode, "smoke")
    if name not in RECEIPT_NAMES:
        raise ValueError(f"receipt_name must be one of {list(RECEIPT_NAMES)}")
    return name


RETIRED_DIRNAME = ".previous"


def retire_receipt_files(archive_root: Path) -> None:
    """Retire previous receipt files before a rerun (same-name overwrite semantics).

    Old artifacts are moved to ``<receipt_dir>/.previous/`` instead of deleted: a failed rerun
    must not present a stale receipt to the gates, but the last successful receipt is kept as
    evidence (and shows the agent which arguments worked). Hidden dirs are ignored by the
    receipt listers/checkers.
    """
    retired = archive_root / RETIRED_DIRNAME
    retired.mkdir(parents=True, exist_ok=True)
    for name in (*_RECEIPT_FILES, "failed_run.json"):
        target = archive_root / name
        if target.is_file():
            os.replace(target, retired / name)
    for stale in retired.iterdir():
        if stale.is_file() and stale.name not in _RECEIPT_FILES and stale.name != "failed_run.json":
            stale.unlink()


def run_gsim_receipt(host: str, windows_path: str, linux_path: str, *, receipt_name: str = "",
                     output_dir: str = "ai-docs", save: bool = True, **kwargs: Any) -> Dict[str, Any]:
    """Run gsim and archive into ``{project_root}/{output_dir}/receipts/<receipt_name>/`` (uvmonvm semantics).

    Extra kwargs are passed straight to :func:`run_gsim`
    (mode/test/regr_list/group/block/cov/wave/clean/seed/load_bashrc/timeout/connect_timeout/runner).
    Same-name overwrite: the previous receipt files are retired to ``<receipt_dir>/.previous/`` before the
    run (a failed rerun leaves no stale receipt but keeps the last successful one as evidence, plus a
    ``failed_run.json`` describing the failure). ``save=False`` archives to a scratch
    directory outside the project. Returns the run_gsim payload plus ``receipt_name``, ``receipt_dir``
    and ``receipt_rel_path`` (relative to project_root; '' when save=False or no receipt.json was written).
    """
    mode = str(kwargs.get("mode", "single"))
    name = normalize_receipt_name(receipt_name, mode)
    local = locate_local_project(windows_path)
    project_root = Path(local["project_root"])
    if save:
        archive_root = project_root / output_dir / "receipts" / name
        archive_root.mkdir(parents=True, exist_ok=True)
        retire_receipt_files(archive_root)
    else:
        archive_root = Path(tempfile.mkdtemp(prefix="uvmonvm_run_"))
    result = dict(run_gsim(host, windows_path, linux_path, archive_root=str(archive_root), **kwargs))
    receipt_rel = ""
    if save and (archive_root / "receipt.json").is_file():
        receipt_rel = (archive_root / "receipt.json").relative_to(project_root).as_posix()
    result["receipt_name"] = name
    result["receipt_dir"] = str(archive_root)
    result["receipt_rel_path"] = receipt_rel
    if save and not result.get("ok"):
        # Failed rerun: keep the retired (last successful) receipt in .previous/ and record why this
        # run failed, so the agent can diff its parameter changes against the working invocation.
        (archive_root / "failed_run.json").write_text(json.dumps({
            "run_id": result.get("run_id"),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "mode": result.get("mode"),
            "args": result.get("args"),
            "exit_code": result.get("exit_code"),
            "timed_out": result.get("timed_out"),
            "issues": (result.get("review") or {}).get("issues", []),
            "stdout_tail": result.get("stdout_tail", "")[-2000:],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        result["previous_receipt_dir"] = (archive_root / RETIRED_DIRNAME).relative_to(project_root).as_posix() \
            if any((archive_root / RETIRED_DIRNAME).iterdir()) else ""
    return result