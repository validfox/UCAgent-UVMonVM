"""Project profile for uvmonvm: is this project SoC (with CPU firmware) or RTL-only?

The canonical, user-owned configuration lives in ``digital/dv/uvmonvm_project.yaml``
(bool/int/string facts only, protected as an existing project asset).  When that file is
missing, the profile is auto-detected from the project skeleton (``sim.setup`` PRE_SIM_CMD,
``dv/script/default_main.c``, ``dv/tests/**/src_mcu*/main.c`` and toolchain names), and
when nothing points to a processor the project is treated as RTL-only.

Priority: user profile file > auto-detection > RTL-only default.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

PROFILE_REL = "digital/dv/uvmonvm_project.yaml"
DEFAULT_INTERACTION_DOC = "inputs/uvm_c_interaction.md"
# Headings the interaction contract document must contain (checked at preflight for SoC projects).
INTERACTION_HEADINGS = ("## 固件与构建", "## C-SV 交互", "## 分工规则")
# Optional project-owned waiver file for the coverage hard gate (approved by the project, not the agent).
DEFAULT_COVERAGE_WAIVER = "digital/dv/coverage_waiver.yaml"

# Defaults for projects that follow the mcuplus-style C/SV handshake; a profile may override them.
DEFAULT_C_API = ("wait4tb", "sync2tb", "info")
DEFAULT_SV_API = ("wait_for_sync", "send_sync", "wait_for_main")
PROJECT_KINDS = ("soc", "rtl_only")
ARCHES = ("arm", "riscv", "other", "none")


@dataclass
class ProjectProfile:
    """Resolved project profile (facts used by prompts, gates and firmware checks)."""

    project_kind: str = "rtl_only"       # soc | rtl_only
    source: str = "default"              # config | detected | default
    arch: str = "none"                   # arm | riscv | other | none
    core: str = ""
    toolchain: str = ""
    cores: int = 1
    firmware_subdir: str = "src_mcu{index}"
    firmware_main: str = "main.c"
    default_firmware: str = "digital/dv/script/default_main.c"
    build_hook: str = ""
    interaction_doc: str = DEFAULT_INTERACTION_DOC
    mechanism: str = ""
    c_api: List[str] = field(default_factory=list)
    sv_api: List[str] = field(default_factory=list)
    reference_tests: List[str] = field(default_factory=list)
    coverage_target: Optional[float] = None   # project-configured coverage goal (None = workflow default)
    coverage_waiver: str = ""                 # waiver file path ("" = default location, still optional)
    errors: List[str] = field(default_factory=list)

    @property
    def has_processor(self) -> bool:
        return self.project_kind == "soc"

    def firmware_rel(self, test: str, index: int = 0) -> str:
        """Workspace-relative firmware entry file for ``test`` (e.g. .../tests/<test>/src_mcu0/main.c)."""
        sub = self.firmware_subdir.format(index=index)
        return f"digital/dv/tests/{test}/{sub}/{self.firmware_main}"

    def uses_sv_handshake(self, text: str) -> List[str]:
        """Handshake API tokens from the profile found in ``text`` (empty when none)."""
        import re

        found: List[str] = []
        for token in self.sv_api:
            if token and re.search(rf"\b{re.escape(token)}\b", text or ""):
                found.append(token)
        return found


def _str_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _rel(value: Any, default: str) -> str:
    text = str(value or "").strip().replace("\\", "/").lstrip("/")
    return text or default


def _auto_detect(root: Path) -> ProjectProfile:
    """Infer a profile from the project skeleton when no profile file exists."""
    dv = root / "digital" / "dv"
    sim_setup = ""
    sim_path = dv / "sim.setup"
    if sim_path.is_file():
        try:
            sim_setup = sim_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            sim_setup = ""
    makefile = ""
    for candidate in ("makefile", "Makefile"):
        mf = dv / "script" / candidate
        if mf.is_file():
            try:
                makefile = mf.read_text(encoding="utf-8", errors="replace")
                break
            except OSError:
                continue
    blob = (sim_setup + "\n" + makefile).lower()
    has_src_mcu = bool(list((dv / "tests").rglob("src_mcu*"))) if (dv / "tests").is_dir() else False
    has_default_main = (dv / "script" / "default_main.c").is_file()
    builds_firmware = "pre_sim_cmd" in blob and ("makefile" in blob or "gcc" in blob or "src_mcu" in blob)
    if not (has_src_mcu or has_default_main or builds_firmware):
        return ProjectProfile(project_kind="rtl_only", source="default")
    arch, toolchain = "other", ""
    if "arm-none-eabi" in blob or "cortex-m" in blob or "cortex_m" in blob:
        arch, toolchain = "arm", "arm-none-eabi-gcc"
    elif "riscv" in blob:
        arch = "riscv"
        for candidate in ("riscv64-unknown-elf-gcc", "riscv32-unknown-elf-gcc", "riscv-none-elf-gcc"):
            if candidate in blob:
                toolchain = candidate
                break
    return ProjectProfile(
        project_kind="soc",
        source="detected",
        arch=arch,
        toolchain=toolchain,
        c_api=list(DEFAULT_C_API),
        sv_api=list(DEFAULT_SV_API),
    )


def _from_file(root: Path, path: Path) -> ProjectProfile:
    profile = ProjectProfile(project_kind="rtl_only", source="config")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as error:
        profile.errors.append(f"{PROFILE_REL}: cannot parse YAML ({error})")
        return profile
    if not isinstance(data, dict):
        profile.errors.append(f"{PROFILE_REL}: root must be a mapping")
        return profile
    kind = str(data.get("project_kind") or "").strip().lower()
    if kind not in PROJECT_KINDS:
        profile.errors.append(
            f"{PROFILE_REL}: project_kind must be one of {list(PROJECT_KINDS)} (got {kind!r})"
        )
        kind = "rtl_only"
    profile.project_kind = kind
    processor = data.get("processor") if isinstance(data.get("processor"), dict) else {}
    firmware = processor.get("firmware") if isinstance(processor.get("firmware"), dict) else {}
    uvm_c = data.get("uvm_c") if isinstance(data.get("uvm_c"), dict) else {}
    profile.arch = str(processor.get("arch") or "none").strip().lower()
    profile.core = str(processor.get("core") or "").strip()
    profile.toolchain = str(processor.get("toolchain") or "").strip()
    try:
        profile.cores = max(1, int(processor.get("cores") or 1))
    except (TypeError, ValueError):
        profile.errors.append(f"{PROFILE_REL}: processor.cores must be an integer >= 1")
        profile.cores = 1
    subdir = str(firmware.get("test_subdir") or "src_mcu{index}").strip()
    if kind == "soc" and "{index}" not in subdir:
        profile.errors.append(
            f"{PROFILE_REL}: processor.firmware.test_subdir must contain '{{index}}' (got {subdir!r})"
        )
    profile.firmware_subdir = subdir
    profile.firmware_main = _rel(firmware.get("main_file"), "main.c")
    profile.default_firmware = _rel(firmware.get("default_main"), "digital/dv/script/default_main.c")
    profile.build_hook = str(firmware.get("build_hook") or "").strip()
    if kind == "soc":
        if profile.arch not in ARCHES:
            profile.errors.append(
                f"{PROFILE_REL}: processor.arch must be one of {list(ARCHES)} (got {profile.arch!r})"
            )
    profile.interaction_doc = _rel(uvm_c.get("interaction_doc"), DEFAULT_INTERACTION_DOC)
    profile.mechanism = str(uvm_c.get("mechanism") or "").strip()
    profile.c_api = _str_list(uvm_c.get("c_api")) if "c_api" in uvm_c else list(DEFAULT_C_API)
    profile.sv_api = _str_list(uvm_c.get("sv_api")) if "sv_api" in uvm_c else list(DEFAULT_SV_API)
    profile.reference_tests = _str_list(uvm_c.get("reference_tests"))
    coverage = data.get("coverage") if isinstance(data.get("coverage"), dict) else {}
    if "target" in coverage:
        try:
            goal = float(coverage.get("target"))
            if not 0 <= goal <= 100:
                raise ValueError(goal)
            profile.coverage_target = goal
        except (TypeError, ValueError):
            profile.errors.append(
                f"{PROFILE_REL}: coverage.target must be a number in [0, 100] (got {coverage.get('target')!r})"
            )
    waiver = str(coverage.get("waiver_file") or "").strip().replace("\\", "/").lstrip("/")
    profile.coverage_waiver = waiver
    return profile


def load_profile(root) -> ProjectProfile:
    """Load the project profile (file > auto-detect > RTL-only default)."""
    root_path = Path(root)
    path = root_path / PROFILE_REL
    if path.is_file():
        return _from_file(root_path, path)
    return _auto_detect(root_path)
