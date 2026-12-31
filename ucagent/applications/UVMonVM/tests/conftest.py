"""Load the source plugin and the UCAgent repository for the plugin tests."""

import sys
from pathlib import Path

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = str(_PLUGIN_ROOT.parents[2])
_PLUGIN_SRC = str(_PLUGIN_ROOT / "src")
for _entry in (_REPO_ROOT, _PLUGIN_SRC):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)