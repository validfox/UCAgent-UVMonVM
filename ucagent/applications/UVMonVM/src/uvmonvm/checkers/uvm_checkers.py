"""Deterministic stage gates for ``uvmonvm:uvm-ut``.

Every number used by a gate comes from a gsim receipt (``result.json``) or the
simulation log; LLM-written documents are only accepted when they exist, carry
their required sections and (where a receipt exists) repeat the receipt's
numbers.  No gate rewrites workspace files.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from ucagent import Checker, remote_input_fingerprint

from ..wrapper.result import (
    coverage_met,
    coverage_percent,
    read_sim_log,
    review_receipt,
    uvm_verdict,
)
from .common import check_doc, find_ids, find_placeholders, read_text
from .. import protection
from ..profile import DEFAULT_COVERAGE_WAIVER, INTERACTION_HEADINGS, ProjectProfile, load_profile

DEFAULT_OUTPUT = "ai-docs"
DEFAULT_TARGET = 100.0
_CLASS_EXTENDS = re.compile(r"\bclass\s+([A-Za-z_]\w*)\s+extends\s+([A-Za-z_]\w*)")
# Source-like files that must never be dropped into {OUT}/receipts (written by UvmRun only).
# Receipt dirs are written by UvmRun only: anything that is not a known UvmRun artifact
# (e.g. an agent-crafted sim.setup / *.sv / fake result copy) fails every stage gate.
_UVMRUN_RECEIPT_FILES = {"result.json", "grievous.log", "latest_sim.log", "receipt.json",
                         "dashboard.html", "gcc_0.log", "gcc_1.log", "failed_run.json"}
_REGR_TEST_NAME = re.compile(r"^[A-Za-z_]\w*$")
_REGR_GROUP_ITEM = re.compile(r"^[A-Za-z_]\w*=[0-9]+$")


def _case_layout_issues(root: Path) -> List[str]:
    """Enforce ``dv/tests/<dirs>/<testname>/<testname>.sv`` with ``class <testname> extends ...``.

    Folder name = file name = class name.  A file such as
    ``digital/dv/tests/new_tests/uart_smoke_top_test.sv`` (group folder holding
    loose test files) is invalid: gsim resolves a test by name, not by path.
    """
    issues: List[str] = []
    tests_root = root / "digital/dv/tests"
    if not tests_root.is_dir():
        return issues
    for source in sorted(tests_root.rglob("*.sv")):
        rel = source.relative_to(root).as_posix()
        test = source.stem
        if source.parent.name != test:
            issues.append(
                f"{rel}: case file must be digital/dv/tests/<dirs>/{test}/{test}.sv "
                f"(folder name = file name = class name; do not put the .sv directly "
                f"inside a grouping folder such as digital/dv/tests/new_tests/{test}.sv)"
            )
        text = read_text(source) or ""
        if not re.search(rf"\bclass\s+{re.escape(test)}\s+extends\b", text):
            issues.append(
                f"{rel}: class name must equal the test name "
                f"(want 'class {test} extends ...')"
            )
    return issues


def _regr_layout_issues(root: Path, regr_dir: str = "digital/dv/regr") -> List[str]:
    """Regression lists live directly under ``digital/dv/regr/ai_<time>.lst`` (no subdirs)."""
    issues: List[str] = []
    regr_root = root / regr_dir
    if not regr_root.is_dir():
        return issues
    for path in sorted(regr_root.rglob("*.lst")):
        if path.parent != regr_root:
            rel = path.relative_to(root).as_posix()
            issues.append(
                f"{rel}: regression list must be placed directly under {regr_dir}/ "
                f"(do NOT create a subdirectory; move it to {regr_dir}/{path.name})"
            )
    for path in sorted(regr_root.rglob("*")):
        if path.is_dir() and path.suffix == ".lst":
            rel = path.relative_to(root).as_posix()
            issues.append(
                f"{rel}: a directory is named like a .lst file — use EditTextFile on "
                f"{regr_dir}/{path.name} directly (no CreateDirectory for regression lists)"
            )
    return issues


def _regr_syntax_issues(text: str, rel: str) -> List[str]:
    """Per-line gsim regression-list syntax (mirrors grievous.py f_gen_regr_list).

    gsim skips empty lines and lines not starting with an alphanumeric (its
    comment convention); ``source:`` lines include another list.  Markdown
    fences are flagged as junk; anything else that gsim would crash on or
    mis-run (two colons, bad test name, bad ``group=repeat``) is an issue.
    """
    issues: List[str] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("```"):
            issues.append(f"{rel}:{lineno}: markdown code fence in regression list "
                          "(write plain gsim lines, not markdown)")
            continue
        if line.startswith("source:") or not line[0].isalnum():
            continue  # nested list reference / gsim comment (// etc.)
        if line.count(":") != 1:
            issues.append(f"{rel}:{lineno}: expected exactly one ':' per line "
                          f"('testname : group=repeat'); got: {line!r}")
            continue
        name, _, groups = line.partition(":")
        test = name.strip().split()
        if "/" in name or "\\" in name:
            issues.append(f"{rel}:{lineno}: test name must not contain a path prefix "
                          f"({name.strip()!r}); write the bare test name, e.g. "
                          f"'uart_smoke_top_test : default=1', not 'new_tests/uart_smoke_top_test : default=1'")
            continue
        if not test or not _REGR_TEST_NAME.match(test[0]):
            issues.append(f"{rel}:{lineno}: invalid test name {name.strip()!r} "
                          "(must be an identifier that matches tests/<dirs>/<name>/<name>.sv)")
            continue
        for part in groups.split():
            if not _REGR_GROUP_ITEM.match(part) or int(part.partition("=")[2]) < 1:
                issues.append(f"{rel}:{lineno}: invalid group spec {part!r} "
                              "(want 'groupname=repeat' with repeat >= 1, "
                              "space-separated for multiple groups)")
    return issues


def _regr_list_syntax_issues(root: Path, regr_dir: str = "digital/dv/regr") -> List[str]:
    """Validate every top-level ai_<time>.lst as early as env_generate / case_write."""
    issues: List[str] = []
    regr_root = root / regr_dir
    if not regr_root.is_dir():
        return issues
    for path in sorted(regr_root.glob("ai_*.lst")):
        rel = path.relative_to(root).as_posix()
        issues.extend(_regr_syntax_issues(read_text(path) or "", rel))
    return issues


def _project_test_names(root: Path, tests_dir: str = "digital/dv/tests") -> List[str]:
    """Every well-formed test name under dv/tests/<dirs>/<test>/<test>.sv (existing + new)."""
    tests_root = root / tests_dir
    if not tests_root.is_dir():
        return []
    return sorted({
        path.stem for path in tests_root.rglob("*.sv")
        if path.parent.name == path.stem
    })


def _parse_regr_repeats(text: str, group: str = "default") -> Dict[str, int]:
    """Extract ``test -> repeat`` for one group from a gsim regression list."""
    repeats: Dict[str, int] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or not line[0].isalnum() or line.count(":") != 1:
            continue
        name, _, groups = line.partition(":")
        test = name.strip().split()
        if not test or not _REGR_TEST_NAME.match(test[0]):
            continue
        for part in groups.split():
            if not _REGR_GROUP_ITEM.match(part):
                continue
            group_name, _, repeat = part.partition("=")
            if group_name == group:
                repeats[test[0]] = max(repeats.get(test[0], 0), int(repeat))
    return repeats


def _regr_coverage_issues(
    root: Path, regr_dir: str = "digital/dv/regr", group: str = "default",
    list_pattern: str = r"^ai_[0-9][0-9_.-]*\.lst$",
) -> List[str]:
    """Full coverage + differentiated-repeat gate for the newly written ai_<time>.lst.

    A) The new list must cover ALL existing + newly created tests (folder=file=class
    under dv/tests), not only the test added in this round.
    B) Every pre-existing .lst in regr_dir (``ai.lst`` or any project-provided
    reference list -- no fixed filename assumed) is read-only reference: the new
    list must not set a smaller repeat than the reference for the same test and
    group.  Different tests may legitimately use different repeat counts.
    """
    issues: List[str] = []
    regr_root = root / regr_dir
    if not regr_root.is_dir():
        return issues
    pattern = re.compile(list_pattern)
    all_lists = sorted(regr_root.glob("*.lst"))
    new_lists = [path for path in all_lists if pattern.match(path.name)]
    if not new_lists:
        return issues  # missing-list issue is reported by UvmRegrListChecker

    listed: Dict[str, int] = {}
    for path in new_lists:
        for test, repeat in _parse_regr_repeats(read_text(path) or "", group).items():
            listed[test] = max(listed.get(test, 0), repeat)
    missing = [test for test in _project_test_names(root) if test not in listed]
    if missing:
        issues.append(
            f"new regression list must cover ALL existing + new tests under digital/dv/tests "
            f"with group={group!r} and repeat >= 1 (not only the test added this round); "
            f"missing: {', '.join(missing)}"
        )

    # Reference lists: any *.lst that is not a new ai_<time>.lst, plus one level of source:.
    reference_lists = [path for path in all_lists if path not in new_lists]
    seen = {path.name for path in reference_lists}
    for path in list(reference_lists):
        for raw in (read_text(path) or "").splitlines():
            line = raw.strip()
            if not line.startswith("source:"):
                continue
            for name in line.partition(":")[2].split():
                candidate = regr_root / name
                if candidate.is_file() and name not in seen:
                    seen.add(name)
                    reference_lists.append(candidate)
    reference: Dict[str, int] = {}
    for path in reference_lists:
        for test, repeat in _parse_regr_repeats(read_text(path) or "", group).items():
            reference[test] = max(reference.get(test, 0), repeat)
    downgraded = [
        f"{test} (reference={reference[test]}, new={listed[test]})"
        for test in sorted(reference)
        if test in listed and listed[test] < reference[test]
    ]
    if downgraded:
        issues.append(
            f"new regression list reduced repeat below reference list(s) in {regr_dir} "
            "(existing project lists are read-only references; keep at least their repeat, "
            "or higher; different tests may use different repeats): " + ", ".join(downgraded)
        )
    return issues


def _uvm_test_class_names(root: Path) -> set:
    """User-defined class names whose inheritance chain reaches ``uvm_test`` (dv/**/*.sv)."""
    parents: Dict[str, set] = {}
    dv = root / "digital" / "dv"
    if dv.is_dir():
        for source in sorted(dv.rglob("*.sv")):
            text = read_text(source) or ""
            for match in _CLASS_EXTENDS.finditer(text):
                parents.setdefault(match.group(1), set()).add(match.group(2))
    known = {"uvm_test"}
    changed = True
    while changed:
        changed = False
        for cls, bases in parents.items():
            if cls not in known and bases & known:
                known.add(cls)
                changed = True
    return known - {"uvm_test"}


def _markdown_section(text: str, heading: str) -> str:
    """Return the text of one ``## ...`` section (empty when the heading is absent)."""
    idx = (text or "").find(heading)
    if idx < 0:
        return ""
    rest = text[idx + len(heading):]
    match = re.search(r"(?m)^##\s+", rest)
    return rest[:match.start()] if match else rest


def _firmware_issues(root: Path, profile: ProjectProfile, test_files: List[Path]) -> List[str]:
    """SoC projects: handshake-using SV tests need their sibling C firmware (non-empty, no placeholders)."""
    if not profile.has_processor:
        return []
    issues: List[str] = []
    subdir = profile.firmware_subdir.format(index=0)
    for source in test_files:
        rel = source.relative_to(root).as_posix()
        text = read_text(source) or ""
        hits = profile.uses_sv_handshake(text)
        fw = source.parent / subdir / profile.firmware_main
        try:
            fw_rel = fw.relative_to(root).as_posix()
        except ValueError:
            fw_rel = str(fw)
        if hits and not fw.is_file():
            issues.append(
                f"{rel}: uses C/SV handshake API ({', '.join(hits)}) but firmware is missing: {fw_rel} "
                "(write the firmware in the new test directory; the default firmware has no handshake "
                "and the test would hang)"
            )
            continue
        if fw.is_file():
            fw_text = read_text(fw) or ""
            if len(fw_text.strip()) < 10:
                issues.append(f"firmware file is empty: {fw_rel}")
            placeholder_hits = find_placeholders(fw_text)
            if placeholder_hits:
                issues.append(f"{fw_rel}: placeholder text {', '.join(sorted(set(placeholder_hits)))}")
    return issues


class _UvmChecker(Checker):
    """Shared plumbing: workspace helpers and structured pass/fail diagnostics."""

    def __init__(self, *, output_dir: str = DEFAULT_OUTPUT, cfg=None):
        super().__init__()
        self.output_dir = str(output_dir or DEFAULT_OUTPUT)
        self.cfg = cfg

    def _root(self) -> Path:
        return Path(self.workspace).resolve()

    def _doc(self, name: str) -> str:
        return f"{self.output_dir}/{name}"

    def _receipt_junk(self) -> List[str]:
        """Flag agent-written files under {OUT}/receipts (only UvmRun artifacts belong there).

        Hidden dirs (``.previous/``, retired receipts) are skipped; known UvmRun artifact names pass.
        """
        receipts = self._root() / self.output_dir / "receipts"
        if not receipts.is_dir():
            return []
        issues: List[str] = []
        for path in sorted(receipts.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(receipts).parts
            if any(part.startswith(".") for part in rel_parts):
                continue
            if path.name.lower() in _UVMRUN_RECEIPT_FILES:
                continue
            rel = path.relative_to(self._root()).as_posix()
            issues.append(
                f"unexpected file under {self.output_dir}/receipts: {rel} "
                f"(receipts are written by UvmRun only; write your files under digital/dv or {self.output_dir} docs)"
            )
        return issues

    def _verdict(self, issues: List[str], **extra: Any) -> tuple:
        # Existing project assets recorded at preflight must stay untouched (adopt mode).
        profile = load_profile(self._root())
        issues = [*issues, *protection.check(self._root()), *self._receipt_junk(), *profile.errors]
        payload: Dict[str, Any] = {"ok": not issues, "issues": issues}
        payload.update(extra)
        return (not issues), payload

    def _review(self, rel: str, issues: List[str]) -> Dict[str, Any]:
        """Load and structurally review one receipt; append its issues and return it.

        Also performs the strong freshness check: the archived ``receipt.json`` next to the
        result must carry an ``input_fingerprint`` equal to the current sources (RTL + dv).
        """
        path = self._root() / rel
        if not path.is_file():
            issues.append(f"missing receipt: {rel}")
            return {"ok": False, "issues": [], "warnings": [], "summary": {}, "data": {}}
        review = review_receipt(path)
        if not review.get("ok"):
            issues.extend(f"{rel}: {item}" for item in review.get("issues", []))
        self._fingerprint_issue(rel, issues)
        return review

    def _fingerprint_issue(self, rel: str, issues: List[str]) -> None:
        """Append a stale-receipt issue when receipt.json is missing or its fingerprint differs."""
        meta_path = (self._root() / rel).parent / "receipt.json"
        if not meta_path.is_file():
            issues.append(f"{rel}: missing receipt.json (no input_fingerprint; rerun UvmRun)")
            return
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            issues.append(f"{rel}: receipt.json is unreadable (no input_fingerprint; rerun UvmRun)")
            return
        recorded = str(meta.get("input_fingerprint") or "").strip() if isinstance(meta, dict) else ""
        if not recorded:
            issues.append(f"{rel}: receipt.json has no input_fingerprint (rerun UvmRun)")
            return
        try:
            current = remote_input_fingerprint(str(self._root()))
        except Exception:  # noqa: BLE001 - fingerprint failure must not mask other findings
            return
        if current and recorded != current:
            issues.append(
                f"{rel}: stale receipt - input_fingerprint differs from the current sources "
                f"(receipt={recorded[:12]}, current={current[:12]}); rerun UvmRun after source changes"
            )


class _ReceiptChecker(_UvmChecker):
    """Checker bound to one gsim receipt under ``{OUT}/receipts/<name>/result.json``."""

    receipt_name = ""

    def __init__(self, receipt: str = "", *, output_dir: str = DEFAULT_OUTPUT, cfg=None):
        super().__init__(output_dir=output_dir, cfg=cfg)
        self.receipt = receipt or f"{self.output_dir}/receipts/{self.receipt_name}/result.json"


class UvmPreflightChecker(_UvmChecker):
    """preflight: project skeleton (project.cshrc / sim.setup / gsim / uvc/_template) + input inventory."""

    REQUIRED_FILES = (
        "digital/project.cshrc",
        "digital/dv/sim.setup",
        "digital/dv/script/grievous.py",
    )

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the project skeleton and the input inventory document."""
        root = self._root()
        # Record the protected-asset baseline once, before any agent edit.
        protection.ensure_manifest(root)
        issues: List[str] = []
        for rel in self.REQUIRED_FILES:
            if not (root / rel).is_file():
                issues.append(f"missing project file: {rel}")
        template = root / "digital/dv/uvc/_template"
        if not template.is_dir():
            issues.append("missing UVC template directory: digital/dv/uvc/_template")
        elif not (template / "rename.csh").is_file():
            issues.append("missing UVC template script: digital/dv/uvc/_template/rename.csh")
        rc = root / "digital/project.cshrc"
        if rc.is_file():
            text = read_text(rc) or ""
            for variable in ("PRJ_NAME", "DV_ROOT", "SIM_ROOT"):
                if variable not in text:
                    issues.append(f"digital/project.cshrc does not define {variable}")
        issues.extend(check_doc(root, self._doc("inputs_inventory.md"), headings=("## 输入清单",)))
        profile = load_profile(root)
        if profile.has_processor:
            # SoC project: the C/SV interaction contract must be written (or user-provided) before work starts.
            issues.extend(check_doc(
                root, self._doc(profile.interaction_doc),
                headings=INTERACTION_HEADINGS, min_chars=40,
            ))
        return self._verdict(issues, project_kind=profile.project_kind,
                             processor_arch=profile.arch, profile_source=profile.source)


class UvmSpecChecker(_UvmChecker):
    """spec_analysis: functional points (F-*) and risks in ``{OUT}/spec_analysis.md``.

    When the project provides ``{OUT}/inputs/spec.md`` with bullet entries ``**P0-n`` /
    ``**P1-n``, every P0 entry must be tagged in spec_analysis.md (blocking); missing P1
    tags are warnings only.
    """

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate spec_analysis.md headings, functional point ids and spec.md mapping."""
        root = self._root()
        doc = self._doc("spec_analysis.md")
        issues = check_doc(root, doc, headings=("## 功能点", "## 风险"), min_chars=20)
        text = read_text(root / doc) or ""
        points = find_ids(text, "F")
        if not points:
            issues.append(f"{doc} must list at least one functional point id (e.g. F-1)")
        warnings: List[str] = []
        p0, p1, spec_rel = _spec_entry_ids(root, self.output_dir)
        if p0 or p1:
            tagged = set(_SPEC_ID_TAG.findall(text))
            missing_p0 = sorted(p0 - tagged)
            if missing_p0:
                issues.append(
                    f"{doc} misses spec.md P0 entries (every P0 entry must map to at least one F-* "
                    f"tagged with its spec id, e.g. 'F-1 (P0-1)'): {', '.join(missing_p0)}"
                )
            missing_p1 = sorted(p1 - tagged)
            if missing_p1:
                warnings.append(
                    f"{doc} does not tag spec.md P1 entries (warning only): {', '.join(missing_p1)}"
                )
        return self._verdict(
            issues, warnings=warnings, functional_points=points,
            spec_entries={"file": spec_rel, "p0": sorted(p0), "p1": sorted(p1)},
        )


class UvmPlanChecker(_UvmChecker):
    """verification_plan: test points (TP-*) and coverage targets (CG-*) cover every F-*."""

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate verification_plan.md ids and that every F-* is mapped."""
        root = self._root()
        doc = self._doc("verification_plan.md")
        issues = check_doc(root, doc, headings=("## 测试点", "## 覆盖项"), min_chars=20)
        text = read_text(root / doc) or ""
        test_points = find_ids(text, "TP")
        coverage_ids = find_ids(text, "CG")
        if not test_points:
            issues.append(f"{doc} must list at least one test point id (e.g. TP-1)")
        if not coverage_ids:
            issues.append(f"{doc} must list at least one coverage item id (e.g. CG-1)")
        spec = read_text(root / self._doc("spec_analysis.md")) or ""
        missing = [item for item in find_ids(spec, "F") if item not in text]
        if missing:
            issues.append("functional points not mapped in verification_plan: " + ", ".join(missing))
        return self._verdict(issues, test_points=test_points, coverage_ids=coverage_ids)


class UvmTemplateChecker(_UvmChecker):
    """env_generate: UVC generated from ``_template`` (real UVM code), env.f entry, tests and a clean compile."""

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate generated UVC files, env.f entry, test files and the compile receipt."""
        root = self._root()
        issues: List[str] = []
        uvc_root = root / "digital/dv/uvc"
        if not (uvc_root / "_template").is_dir():
            issues.append("missing UVC template directory: digital/dv/uvc/_template")
        generated = sorted(path for path in uvc_root.glob("*_uvc") if path.is_dir()) if uvc_root.is_dir() else []
        if not generated:
            issues.append("no generated UVC directory under digital/dv/uvc/<name>_uvc")
        env_text = read_text(root / "digital/dv/etc/env.f") or ""
        template_token = re.compile(r"xwing_[A-Za-z0-9_]+")
        for uvc in generated:
            packages = sorted(uvc.glob("*_package.sv"))
            if not packages:
                issues.append(f"{uvc.relative_to(root).as_posix()}: missing *_package.sv")
            referenced = (uvc.name in env_text
                          or any(p.name in env_text or p.stem in env_text for p in packages))
            if not referenced:
                issues.append(f"digital/dv/etc/env.f does not reference generated UVC {uvc.name!r} or its package")
            for source in sorted(uvc.rglob("*.sv")):
                text = read_text(source) or ""
                hit = template_token.search(text)
                if hit:
                    issues.append(f"{source.relative_to(root).as_posix()}: template token {hit.group(0)!r} was not renamed")
                hits = find_placeholders(text)
                if hits:
                    issues.append(f"{source.relative_to(root).as_posix()}: placeholder text {', '.join(sorted(set(hits)))}")
            # Generated components must be real UVM code, not an empty skeleton.
            for package in packages:
                text = read_text(package) or ""
                rel = package.relative_to(root).as_posix()
                if not re.search(rf"\bpackage\s+{re.escape(package.stem)}\b", text):
                    issues.append(f"{rel}: missing 'package {package.stem}' declaration")
                if "uvm_pkg::*" not in text:
                    issues.append(f"{rel}: must import uvm_pkg::*")
                if "uvm_macros.svh" not in text:
                    issues.append(f'{rel}: must include "uvm_macros.svh"')
            if not any(re.search(r"\bextends\s+uvm_[a-z_]+", read_text(source) or "")
                       for source in uvc.rglob("*.sv")):
                issues.append(f"{uvc.relative_to(root).as_posix()}: no UVM class (class ... extends uvm_*) found")
        tests_dir = root / "digital/dv/tests"
        sv_files = sorted(tests_dir.rglob("*.sv")) if tests_dir.is_dir() else []
        if not sv_files:
            issues.append("no test *.sv under digital/dv/tests/")
        else:
            # Accept a test that extends uvm_test directly or a project base test (e.g. mcuplus_base_test).
            known_tests = _uvm_test_class_names(root) | {"uvm_test"}
            has_uvm_test = False
            for source in sv_files:
                text = read_text(source) or ""
                for match in _CLASS_EXTENDS.finditer(text):
                    if match.group(2) in known_tests:
                        has_uvm_test = True
                        break
                if has_uvm_test:
                    break
            if not has_uvm_test:
                issues.append(
                    "no UVM test class (class ... extends uvm_test or a base test that extends uvm_test) "
                    "under digital/dv/tests/"
                )
        # The environment must actually compile before this stage may complete.
        receipt = f"{self.output_dir}/receipts/compile/result.json"
        if not (root / receipt).is_file():
            issues.append(
                f"{receipt}: run UvmRun(mode='single', test='hello_world', receipt_name='compile') "
                "as env_generate step 6; a missing receipt is NOT a sim.setup/DESIGN_FILES error"
            )
        review = self._review(receipt, issues)
        data = review.get("data") or {}
        if data and data.get("compile_ok") is not True:
            issues.append(f"{receipt}: compile_ok must be true")
        issues.extend(_case_layout_issues(root))
        issues.extend(_regr_layout_issues(root))
        issues.extend(_regr_list_syntax_issues(root))
        issues.extend(_firmware_issues(root, load_profile(root), sv_files))
        return self._verdict(issues, generated_uvc=sorted(path.name for path in generated))


class UvmCompileChecker(_ReceiptChecker):
    """compile: the compile receipt is structurally valid and ``compile_ok=true``."""

    receipt_name = "compile"

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the compile receipt is structurally valid with compile_ok=true."""
        issues: List[str] = []
        review = self._review(self.receipt, issues)
        data = review.get("data") or {}
        if data and data.get("compile_ok") is not True:
            issues.append(f"{self.receipt}: compile_ok must be true")
        return self._verdict(issues, receipt=self.receipt)


class UvmSmokeChecker(_ReceiptChecker):
    """smoke: single-test receipt passes the agreed verdict (status/compile/sim/UVM log)."""

    receipt_name = "smoke"

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the smoke receipt verdict (status, flags, UVM log counts)."""
        issues: List[str] = []
        review = self._review(self.receipt, issues)
        data = review.get("data") or {}
        verdict: Dict[str, Any] = {}
        if data:
            if data.get("kind") != "sim":
                issues.append(f"{self.receipt}: smoke receipt must be kind=sim")
            if data.get("status") != "pass":
                issues.append(
                    f"{self.receipt}: status must be 'pass' (warn/error do not pass), got {data.get('status')!r}"
                )
            if data.get("compile_ok") is not True:
                issues.append(f"{self.receipt}: compile_ok must be true")
            if data.get("sim_done") is not True:
                issues.append(f"{self.receipt}: sim_done must be true")
            log_text = read_sim_log(self._root() / self.receipt, data)
            verdict = uvm_verdict(data, log_text)
            if verdict.get("uvm_error") != 0:
                issues.append(f"{self.receipt}: UVM_ERROR must be 0 (got {verdict.get('uvm_error')!r}, source={verdict.get('source')})")
            if verdict.get("uvm_fatal") != 0:
                issues.append(f"{self.receipt}: UVM_FATAL must be 0 (got {verdict.get('uvm_fatal')!r}, source={verdict.get('source')})")
            if not verdict.get("test_done"):
                issues.append(f"{self.receipt}: simulation log has no test_done marker")
        return self._verdict(issues, receipt=self.receipt, uvm=verdict)


class UvmCasePlanChecker(_UvmChecker):
    """case_plan: the case list (TC-*) exists in ``{OUT}/test_plan.md``."""

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the case list document and its case ids."""
        root = self._root()
        doc = self._doc("test_plan.md")
        issues = check_doc(root, doc, headings=("## 用例清单",), min_chars=20)
        text = read_text(root / doc) or ""
        cases = find_ids(text, "TC")
        if not cases:
            issues.append(f"{doc} must list at least one case id (e.g. TC-1)")
        profile = load_profile(root)
        if profile.has_processor:
            section = _markdown_section(text, "## C/SV 分工")
            if not section.strip():
                issues.append(
                    f"{doc}: missing '## C/SV 分工' section (SoC project: one line per TC with "
                    "C firmware behavior / SV testbench behavior / sync point / checkpoints)"
                )
            else:
                missing = [tc for tc in cases if not re.search(rf"\b{re.escape(tc)}\b", section)]
                if missing:
                    issues.append(f"{doc}: '## C/SV 分工' does not cover: " + ", ".join(missing))
                if not re.search(r"\bC\b", section) or not re.search(r"\bSV\b", section):
                    issues.append(f"{doc}: '## C/SV 分工' must state both C (firmware) and SV (testbench) parts")
        return self._verdict(issues, cases=cases)


class UvmCaseWriteChecker(_UvmChecker):
    """case_write: every test has a non-empty SV file and the new list covers all tests."""

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate every test SystemVerilog file under digital/dv/tests (recursively)."""
        root = self._root()
        issues: List[str] = []
        tests_dir = root / "digital/dv/tests"
        sv_files = sorted(tests_dir.rglob("*.sv")) if tests_dir.is_dir() else []
        if not sv_files:
            issues.append("no test *.sv under digital/dv/tests/")
        for source in sv_files:
            rel = source.relative_to(root).as_posix()
            text = read_text(source) or ""
            if len(text.strip()) < 20:
                issues.append(f"test file is empty: {rel}")
            if "```" in text:
                issues.append(f"{rel}: markdown code fence (```) inside SystemVerilog "
                              "(the compiler rejects it; write plain SV, no markdown)")
            if "class" not in text:
                issues.append(f"test file has no class declaration: {rel}")
            hits = find_placeholders(text)
            if hits:
                issues.append(f"{rel}: placeholder text {', '.join(sorted(set(hits)))}")
        issues.extend(_case_layout_issues(root))
        issues.extend(_regr_layout_issues(root))
        issues.extend(_regr_list_syntax_issues(root))
        issues.extend(_regr_coverage_issues(root))
        issues.extend(_firmware_issues(root, load_profile(root), sv_files))
        return self._verdict(issues, tests=sorted({path.stem for path in sv_files}))


class UvmCaseRunChecker(_ReceiptChecker):
    """case_run: the regression receipt passes (status=pass, consistent summary/tests)."""

    receipt_name = "case_run"

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the case_run regression receipt passes."""
        issues: List[str] = []
        review = self._review(self.receipt, issues)
        data = review.get("data") or {}
        if data:
            if data.get("kind") != "regression":
                issues.append(f"{self.receipt}: case_run receipt must be kind=regression")
            if data.get("status") != "pass":
                issues.append(f"{self.receipt}: status must be 'pass' (warn/error do not pass), got {data.get('status')!r}")
            tests = data.get("tests") if isinstance(data.get("tests"), list) else []
            if not tests:
                issues.append(f"{self.receipt}: tests[] must not be empty")
        return self._verdict(issues, receipt=self.receipt)


_SPEC_BULLET_ID = re.compile(r"^\s*[-*]\s+\*\*(P[012]-\d+)\b")
_SPEC_ID_TAG = re.compile(r"\bP[012]-\d+\b")


def _spec_entry_ids(root: Path, output_dir: str) -> Tuple[set, set, str]:
    """Parse prioritized bullet ids (``P0-n``/``P1-n``) from the project spec ``{OUT}/inputs/spec.md``.

    The spec is user-authored; entries are bullets like ``- **P0-1 UART0 loopback**: ...``.
    Returns ``(p0_ids, p1_ids, spec_rel)``; empty sets when the file is absent (gate skips).
    """
    rel = f"{output_dir}/inputs/spec.md"
    path = root / rel
    if not path.is_file():
        return set(), set(), rel
    p0: set = set()
    p1: set = set()
    for line in (read_text(path) or "").splitlines():
        m = _SPEC_BULLET_ID.match(line)
        if not m:
            continue
        sid = m.group(1)
        if sid.startswith("P0"):
            p0.add(sid)
        elif sid.startswith("P1"):
            p1.add(sid)
    return p0, p1, rel


def _coverage_waiver(root: Path, waiver_rel: str, percent: float) -> Tuple[Optional[Dict[str, Any]], str]:
    """Validate the project-owned coverage waiver file.

    Returns ``(waiver_info, "")`` when the project approved a waiver covering ``percent``,
    or ``(None, reason)`` when there is no waiver or the file is invalid/incomplete.
    The waiver file is written by the project (never by the agent) and must contain
    ``approved: true``, a non-empty ``reason`` and a ``gap`` floor the coverage meets.
    """
    rel = (waiver_rel or "").strip() or DEFAULT_COVERAGE_WAIVER
    path = root / rel
    if not path.is_file():
        return None, f"no waiver file ({rel} not found)"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as error:
        return None, f"{rel}: cannot parse YAML ({error})"
    if not isinstance(data, dict) or data.get("approved") is not True:
        return None, f"{rel}: waiver must be a mapping with approved: true (project-approved only)"
    reason = str(data.get("reason") or "").strip()
    if not reason:
        return None, f"{rel}: waiver.reason must not be empty"
    try:
        gap = float(data.get("gap"))
        if not 0 <= gap <= 100:
            raise ValueError(gap)
    except (TypeError, ValueError):
        return None, f"{rel}: waiver.gap must be a number in [0, 100] (got {data.get('gap')!r})"
    if percent < gap:
        return None, f"{rel}: coverage {percent:.2f} is below the waived floor gap={gap:.2f}"
    info = {"file": rel, "approved_by": str(data.get("approved_by") or ""), "reason": reason, "gap": gap}
    return info, ""


class UvmCoverageChecker(_ReceiptChecker):
    """coverage_closure: coverage receipt reaches the target and the review doc restates it."""

    receipt_name = "coverage"

    def __init__(
        self, receipt: str = "", *, output_dir: str = DEFAULT_OUTPUT,
        target: float = DEFAULT_TARGET, cfg=None,
    ):
        super().__init__(receipt, output_dir=output_dir, cfg=cfg)
        self.target = float(target)

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate coverage receipt target and the review document restates it."""
        root = self._root()
        issues: List[str] = []
        profile = load_profile(root)
        target = profile.coverage_target if profile.coverage_target is not None else self.target
        review = self._review(self.receipt, issues)
        data = review.get("data") or {}
        percent = None
        waiver: Optional[Dict[str, Any]] = None
        if data:
            if data.get("kind") != "regression":
                issues.append(f"{self.receipt}: coverage receipt must be kind=regression")
            percent = coverage_percent(data)
            if percent is None:
                issues.append(f"{self.receipt}: coverage.overall_percent is missing")
            elif not coverage_met(data, target):
                waiver, why = _coverage_waiver(root, profile.coverage_waiver, percent)
                if waiver is None:
                    issues.append(
                        f"{self.receipt}: coverage overall_percent(SCORE)={percent:.2f} < target {target:.2f} "
                        f"({why}; the project may lower coverage.target or approve {DEFAULT_COVERAGE_WAIVER} "
                        "in digital/dv/uvmonvm_project.yaml)"
                    )
        doc = self._doc("coverage_review.md")
        issues.extend(check_doc(root, doc, headings=("## 缺口",), min_chars=20))
        text = read_text(root / doc) or ""
        if percent is not None and f"{percent:.2f}" not in text:
            issues.append(f"{doc} does not restate the receipt coverage overall_percent ({percent:.2f})")
        return self._verdict(
            issues, receipt=self.receipt, overall_percent=percent, target=target, waiver=waiver,
        )


class UvmFinalRegressionChecker(_ReceiptChecker):
    """final_regression: full regression receipt passes and reaches the coverage target."""

    receipt_name = "final_regression"

    def __init__(
        self, receipt: str = "", *, output_dir: str = DEFAULT_OUTPUT,
        target: float = DEFAULT_TARGET, cfg=None,
    ):
        super().__init__(receipt, output_dir=output_dir, cfg=cfg)
        self.target = float(target)

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the final regression passes and reaches the coverage target."""
        issues: List[str] = []
        root = self._root()
        profile = load_profile(root)
        target = profile.coverage_target if profile.coverage_target is not None else self.target
        review = self._review(self.receipt, issues)
        data = review.get("data") or {}
        waiver: Optional[Dict[str, Any]] = None
        if data:
            if data.get("kind") != "regression":
                issues.append(f"{self.receipt}: final regression receipt must be kind=regression")
            if data.get("status") != "pass":
                issues.append(f"{self.receipt}: status must be 'pass' (warn/error do not pass), got {data.get('status')!r}")
            tests = data.get("tests") if isinstance(data.get("tests"), list) else []
            if not tests:
                issues.append(f"{self.receipt}: tests[] must not be empty")
            if not coverage_met(data, target):
                percent = coverage_percent(data)
                if percent is not None:
                    waiver, why = _coverage_waiver(root, profile.coverage_waiver, percent)
                else:
                    waiver, why = None, "coverage.overall_percent is missing"
                if waiver is None:
                    issues.append(
                        f"{self.receipt}: coverage not reached (overall_percent(SCORE)={coverage_percent(data)!r}, "
                        f"target {target:.2f}; {why})"
                    )
        return self._verdict(issues, receipt=self.receipt, target=target, waiver=waiver)


class UvmDeliveryChecker(_UvmChecker):
    """delivery: the delivery report exists, has a conclusion and agrees with the final receipt."""

    def __init__(self, receipt: str = "", *, output_dir: str = DEFAULT_OUTPUT, cfg=None):
        super().__init__(output_dir=output_dir, cfg=cfg)
        self.receipt = receipt or f"{self.output_dir}/receipts/final_regression/result.json"

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the delivery document exists and restates the final receipt numbers."""
        root = self._root()
        issues: List[str] = []
        doc = self._doc("delivery_report.md")
        issues.extend(check_doc(root, doc, headings=("## 结论",), min_chars=40))
        text = read_text(root / doc) or ""
        review = self._review(self.receipt, issues)
        data = review.get("data") or {}
        if data:
            percent = coverage_percent(data)
            if percent is not None and f"{percent:.2f}" not in text:
                issues.append(f"{doc} does not restate the final coverage overall_percent ({percent:.2f})")
            summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
            total = summary.get("total")
            passed = summary.get("pass")
            if total is not None and passed is not None and f"{passed}/{total}" not in text:
                issues.append(f"{doc} does not restate the final pass ratio ({passed}/{total})")
        return self._verdict(issues, receipt=self.receipt)


class UvmRegrListChecker(_UvmChecker):
    """case_run: the new ai_<time>.lst covers all tests with group default and reference repeat floors."""

    def __init__(
        self, *, output_dir: str = DEFAULT_OUTPUT, regr_dir: str = "digital/dv/regr",
        group: str = "default", list_pattern: str = r"^ai_[0-9][0-9_.-]*\.lst$", cfg=None,
    ):
        super().__init__(output_dir=output_dir, cfg=cfg)
        self.regr_dir = regr_dir
        self.group = group or "default"
        self.list_pattern = re.compile(list_pattern)

    @staticmethod
    def _parse_list(text: str) -> Dict[str, Dict[str, int]]:
        """Parse ``<test> : <group>=<repeat> [<group>=<repeat>...]`` lines (gsim: groups are whitespace-separated)."""
        entries: Dict[str, Dict[str, int]] = {}
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            name, _, groups = line.partition(":")
            test = name.strip()
            if not test:
                continue
            for part in groups.split():
                part = part.strip()
                if not part:
                    continue
                if "=" in part:
                    group_name, _, repeat = part.partition("=")
                    try:
                        count = int(repeat)
                    except ValueError:
                        count = -1
                    entries.setdefault(test, {})[group_name.strip()] = count
                else:
                    entries.setdefault(test, {})[part] = 1
        return entries

    def do_check(self, is_complete: bool = False, **kwargs) -> tuple:
        """Validate the new ai_<time>.lst regression list covers every planned test with group default."""
        root = self._root()
        issues: List[str] = []
        issues.extend(_regr_layout_issues(root, self.regr_dir))
        issues.extend(_case_layout_issues(root))
        regr_root = root / self.regr_dir
        lst_files = sorted(regr_root.glob("*.lst")) if regr_root.is_dir() else []
        new_lists = [path for path in lst_files if self.list_pattern.match(path.name)]
        if not new_lists:
            issues.append(
                f"no new regression list ai_<time>.lst under {self.regr_dir} "
                f"(write the new cases into a new file such as ai_20261231_1600.lst)"
            )
        plan_text = read_text(root / self._doc("test_plan.md")) or ""
        planned = sorted(set(re.findall(r"-\s*TC-\d+\s+([A-Za-z_][A-Za-z0-9_]*)", plan_text)))
        if not planned:
            issues.append(f"{self._doc('test_plan.md')}: no '- TC-n <test_name>' lines found")
        listed: Dict[str, Dict[str, int]] = {}
        for path in new_lists:
            rel = path.relative_to(root).as_posix()
            issues.extend(self._syntax_issues(read_text(path) or "", rel))
            for test, groups in self._parse_list(read_text(path) or "").items():
                listed.setdefault(test, {}).update(groups)
        missing = [test for test in planned if test not in listed]
        if missing and new_lists:
            issues.append("planned tests missing from the new regression list(s): " + ", ".join(missing))
        bad_group = [test for test in planned if test in listed and self.group not in listed[test]]
        if bad_group:
            issues.append(f"tests without group {self.group!r} in the new regression list: " + ", ".join(bad_group))
        bad_repeat = [test for test in planned if self.group in listed.get(test, {}) and listed[test][self.group] < 1]
        if bad_repeat:
            issues.append(f"tests with repeat < 1 for group {self.group!r}: " + ", ".join(bad_repeat))
        tests_root = root / "digital/dv/tests"
        for test in sorted(listed):
            if not tests_root.is_dir():
                continue
            sv = self._test_file(tests_root, test)
            if sv is None:
                issues.append(
                    f"regression list test has no matching case file (want "
                    f"digital/dv/tests/<dirs>/{test}/{test}.sv, folder name = file name = class name): {test}"
                )
                continue
            text = read_text(sv) or ""
            if not re.search(rf"\bclass\s+{re.escape(test)}\s+extends\b", text):
                issues.append(
                    f"{sv.relative_to(root).as_posix()}: class name must equal the test name "
                    f"(want 'class {test} extends ...')"
                )
        issues.extend(_regr_coverage_issues(
            root, self.regr_dir, self.group, self.list_pattern.pattern,
        ))
        return self._verdict(issues, new_lists=sorted(path.name for path in new_lists), planned=planned, listed=sorted(listed))

    @staticmethod
    def _test_file(tests_root: Path, test: str) -> Path | None:
        """The case file of ``test``: ``tests/<any levels>/<test>/<test>.sv``."""
        for path in sorted(tests_root.rglob("*.sv")):
            if path.stem == test and path.parent.name == test:
                return path
        return None

    def _syntax_issues(self, text: str, rel: str) -> List[str]:
        return _regr_syntax_issues(text, rel)
