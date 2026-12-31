"""Packaging contract for the bundled uvmonvm application (wheel / sdist)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from packaging.specifiers import SpecifierSet

import ucagent

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = REPO_ROOT / "ucagent" / "applications" / "UVMonVM"


def test_framework_pyproject_and_manifest_bundle_uvmonvm():
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    package_data = data["tool"]["setuptools"]["package-data"]["ucagent.applications"]
    assert "UVMonVM/ucagent-plugin.toml" in package_data
    assert "UVMonVM/src/**/*" in package_data
    excluded = data["tool"]["setuptools"]["packages"]["find"]["exclude"]
    assert "ucagent.applications.*" in excluded
    manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "include ucagent/applications/UVMonVM/ucagent-plugin.toml" in manifest
    assert "graft ucagent/applications/UVMonVM/src" in manifest
    assert "ToffeeUT" not in manifest


def test_plugin_requires_ucagent_accepts_current_version():
    """Source runs skip requires_ucagent; an installed wheel enforces it (found via wheel validation)."""
    plugin_src = (PLUGIN_ROOT / "src" / "uvmonvm" / "plugin.py").read_text(encoding="utf-8")
    match = re.search(r'requires_ucagent\s*=\s*"([^"]+)"', plugin_src)
    assert match, "requires_ucagent missing from uvmonvm plugin"
    base_version = ucagent.__version__.split("+", 1)[0]
    assert SpecifierSet(match.group(1)).contains(base_version), (match.group(1), ucagent.__version__)
    dependencies = tomllib.loads((PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    requirement = next(item for item in dependencies if item.startswith("UCAgent"))
    assert SpecifierSet(requirement.split("UCAgent", 1)[1]).contains(base_version), (requirement, ucagent.__version__)


def test_plugin_pyproject_ships_workflows_guide_docs_and_fixtures():
    data = tomllib.loads((PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    package_data = data["tool"]["setuptools"]["package-data"]["uvmonvm"]
    assert "workflows/*.yaml" in package_data
    assert "guide_doc/*.md" in package_data
    assert "fixtures/receipts/*" in package_data
    # the bundled manifest exists at the expected location for both source and wheel layouts
    assert (PLUGIN_ROOT / "ucagent-plugin.toml").is_file()
    assert (PLUGIN_ROOT / "src" / "uvmonvm" / "workflows" / "uvm_ut.yaml").is_file()
    assert (PLUGIN_ROOT / "src" / "uvmonvm" / "guide_doc" / "ut_stages.md").is_file()
    entries = sorted((PLUGIN_ROOT / "src" / "uvmonvm" / "fixtures" / "receipts").glob("*.json"))
    assert entries, "uvmonvm receipt fixtures are missing"
    manifest = (PLUGIN_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "recursive-include src/uvmonvm *.yaml *.md *.json *.toml" in manifest