"""mutmut's sandbox must hold everything the selected tests import or read (H2, issue #20).

mutmut copies only source_paths, also_copy and tests/ into mutants/. A module or file left out makes
its baseline test run fail before any mutant is tested, and mutation.yml then reports success.
"""

import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "ytmcp"
# Repository files read by tests in the mutation selection (tests/unit, security, negative).
READ_BY_TESTS = ("requirements.lock", ".github/workflows/ci.yml", "config/default.toml")


def _mutmut() -> dict[str, list[str]]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["tool"]["mutmut"]  # type: ignore[no-any-return]


def _covered(rel: str, entries: list[str]) -> bool:
    for entry in entries:
        e = entry.rstrip("/")
        if rel == e or rel.startswith(e + "/"):
            return True
    return False


def test_every_source_module_is_copied_into_the_sandbox() -> None:
    cfg = _mutmut()
    entries = list(cfg["source_paths"]) + list(cfg["also_copy"])
    missing = [
        p.relative_to(ROOT).as_posix()
        for p in sorted(SRC.rglob("*.py"))
        if "__pycache__" not in p.parts and not _covered(p.relative_to(ROOT).as_posix(), entries)
    ]
    assert not missing, f"not copied into mutants/: {missing}"


def test_files_read_by_the_selected_tests_are_copied() -> None:
    entries = list(_mutmut()["also_copy"])
    missing = [f for f in READ_BY_TESTS if not _covered(f, entries)]
    assert not missing, f"not copied into mutants/: {missing}"
