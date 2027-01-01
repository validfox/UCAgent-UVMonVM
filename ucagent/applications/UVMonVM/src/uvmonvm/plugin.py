"""UCAgent plugin provider for UVMonVM (UVM unit verification on the gsim wrapper)."""
from pathlib import Path

from ucagent import Plugin, PluginWorkflow

from . import __version__
from .checkers import (
    UvmCasePlanChecker,
    UvmCaseRunChecker,
    UvmCaseWriteChecker,
    UvmCompileChecker,
    UvmCoverageChecker,
    UvmDeliveryChecker,
    UvmFinalRegressionChecker,
    UvmPlanChecker,
    UvmPreflightChecker,
    UvmRegrListChecker,
    UvmSmokeChecker,
    UvmSpecChecker,
    UvmTemplateChecker,
)
from .preparation import UvmPreparationOptions, prepare_uvmonvm_workspace
from .tools import create_tools


def get_plugin() -> Plugin:
    """Return the validated UCAgent contribution descriptor for UVMonVM."""
    root = Path(__file__).resolve().parent
    return Plugin(
        name="uvmonvm",
        version=__version__,
        description=(
            "UVM unit verification on the project's UVMonVM/gsim wrapper: "
            "spec -> UVC/env/tests -> gsim smoke/regression -> coverage closure -> delivery."
        ),
        root=root,
        config_sections=("uvmonvm",),
        tool_factories=(create_tools,),
        checkers=(
            UvmPreflightChecker,
            UvmSpecChecker,
            UvmPlanChecker,
            UvmTemplateChecker,
            UvmCompileChecker,
            UvmSmokeChecker,
            UvmCasePlanChecker,
            UvmCaseWriteChecker,
            UvmCaseRunChecker,
            UvmRegrListChecker,
            UvmCoverageChecker,
            UvmFinalRegressionChecker,
            UvmDeliveryChecker,
        ),
        workflows=(
            PluginWorkflow(
                name="uvm-ut",
                config_file=root / "workflows" / "uvm_ut.yaml",
                purpose=(
                    "UVM unit verification for a project that follows the dv/ layout and the "
                    "gsim (dv/script/grievous.py) wrapper: 12 stages from preflight to delivery."
                ),
                guide_doc_paths=(root / "guide_doc",),
                prepare_workspace=prepare_uvmonvm_workspace,
                preparation_schema=UvmPreparationOptions,
                launch_source_help=(
                    "选择共享项目根目录（含 digital/ 与 ai-docs/，例如 mcuplus 目录）。"
                    "uvmonvm 采用 adopt 就地模式：只把该目录下的 digital/ 与 ai-docs/ 链接进任务工作区，"
                    "不复制文件，也无需勾选 DUT 文件。"
                ),
            ),
        ),
        requires_ucagent=">=2.0.0,<4.0.0",
        default_workflow="uvm-ut",
    )