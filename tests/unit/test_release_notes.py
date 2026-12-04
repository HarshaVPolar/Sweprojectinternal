"""scripts/release_notes.py and release.yml (S4-7): no release with mismatched versions."""

import importlib.util
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "release_notes_s47", ROOT / "scripts" / "release_notes.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_notes_s47"] = module
    spec.loader.exec_module(module)
    return module


rn = _load()


def _repo(tmp_path: Path, version: str, changelog_heading: str) -> Path:
    (tmp_path / "src" / "ytmcp").mkdir(parents=True)
    shutil.copy(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    text = text.replace(f'version = "{rn.project_version()}"', f'version = "{version}"', 1)
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    (tmp_path / "src" / "ytmcp" / "__init__.py").write_text(
        f'__version__ = "{version}"\n', encoding="utf-8"
    )
    (tmp_path / "CHANGELOG.md").write_text(
        f"# Changelog\n\n{changelog_heading}\n\n### Added\n\n- Everything.\n\n"
        "## [0.1.0]\n\n- Old.\n",
        encoding="utf-8",
    )
    return tmp_path


def test_versions_agree_today() -> None:
    assert rn.project_version() == rn.package_version()


def test_a_consistent_release_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path, "1.0.0", "## [1.0.0] - 2026-12-10")
    assert rn.problems("1.0.0", root) == []
    notes = rn.section((root / "CHANGELOG.md").read_text(encoding="utf-8"), "1.0.0")
    assert notes == "### Added\n\n- Everything."


def test_mismatches_are_reported(tmp_path: Path) -> None:
    root = _repo(tmp_path, "0.9.0", "## [Unreleased]")
    found = rn.problems("1.0.0", root)
    assert any("pyproject.toml" in f for f in found)
    assert any("__version__" in f for f in found)
    assert any("CHANGELOG" in f for f in found)


def test_the_unreleased_tree_is_not_releasable_as_1_0_0() -> None:
    assert rn.main(["v1.0.0"]) == 1


def test_release_workflow_checks_before_publishing() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    order = [
        text.index("scripts/release_notes.py"),
        text.index("pytest"),
        text.index("gh release create"),
    ]
    assert order == sorted(order)
    assert 'tags: ["v*.*.*"]' in text
