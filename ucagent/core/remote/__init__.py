"""Remote (SSH + tcsh) helpers for the shared Linux EDA VM.

Pilot scope (P1): read ``project.cshrc`` environment variables, run a remote
preflight against the VM over passwordless SSH, and parse/validate gsim's
``result.json``.  The module only depends on the standard library so it can
be used by the CLI, the Web Master routes and unit tests on Windows and Linux.
"""

from .config import RemoteConfig, load_preferences, save_preferences
from .cshrc import locate_local_project, parse_project_cshrc
from .preflight import preflight
from .result import (
    extract_result_json_path,
    review_gsim_result,
    summarize_gsim_result,
)
from .run import build_gsim_args, build_gsim_script, input_fingerprint, run_gsim

__all__ = [
    "RemoteConfig",
    "load_preferences",
    "save_preferences",
    "locate_local_project",
    "parse_project_cshrc",
    "preflight",
    "extract_result_json_path",
    "review_gsim_result",
    "summarize_gsim_result",
    "build_gsim_args",
    "build_gsim_script",
    "input_fingerprint",
    "run_gsim",
]