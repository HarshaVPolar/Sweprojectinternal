"""Pinned dependencies, licence report and the security run in CI (H4, SRS SEC-9, section 6.4).

The lock must pin every direct dependency exactly; every installed third-party licence must be on
the allow-list (permissive, or MPL-2.0 used unmodified); and the CI audit job must fail the build
on a known vulnerability, a disallowed licence or a medium-or-higher bandit finding.
"""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "requirements.lock"
PYPROJECT = ROOT / "pyproject.toml"
CI = ROOT / ".github" / "workflows" / "ci.yml"

# A licence string is allowed when every AND part has an allowed alternative.
ALLOWED = (
    "MIT",
    "MIT-0",
    "BSD",
    "0BSD",
    "Apache",
    "ISC",
    "Python Software Foundation",
    "PSF",
    "MPL-2.0",
    "MPL 2.0",
    "Mozilla Public License 2.0",
    "Unlicense",
)
OWN_PACKAGE = "ytmcp"


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _lock_pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for raw in LOCK.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        requirement = line.split(";", 1)[0].strip()
        match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9.+!-]+)", requirement)
        assert match, f"not an exact pin: {raw!r}"
        name = _norm(match.group(1))
        assert name not in pins, f"pinned twice: {name}"
        pins[name] = match.group(2)
    return pins


def _direct_dependencies() -> set[str]:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    specs = list(project["dependencies"]) + list(project["optional-dependencies"]["dev"])
    return {_norm(re.split(r"[\s<>=!~;\[]", spec, maxsplit=1)[0]) for spec in specs}


def _licence_allowed(licence: str) -> bool:
    for part in re.split(r"\s+AND\s+|;", licence):
        options = re.split(r"\s+OR\s+", part.strip().strip("()"))
        if not any(any(token in option for token in ALLOWED) for option in options):
            return False
    return "GPL" not in licence or " OR " in licence


def _audit_job() -> str:
    text = CI.read_text(encoding="utf-8")
    match = re.search(r"^  audit:\n(.*?)(?=^  [a-z][\w-]*:\n|\Z)", text, re.S | re.M)
    assert match, "ci.yml has no audit job"
    return match.group(1)


def test_lock_pins_every_line_exactly_once() -> None:
    assert len(_lock_pins()) > 0


def test_lock_covers_every_direct_dependency() -> None:
    missing = _direct_dependencies() - set(_lock_pins())
    assert not missing, f"direct dependencies missing from requirements.lock: {sorted(missing)}"


def test_lock_does_not_pin_the_project_itself() -> None:
    assert OWN_PACKAGE not in _lock_pins()


@pytest.mark.parametrize(
    ("licence", "ok"),
    [
        ("MIT", True),
        ("BSD-3-Clause", True),
        ("Apache-2.0 OR BSD-3-Clause", True),
        ("Mozilla Public License 2.0 (MPL 2.0)", True),
        ("GPL-3.0-only", False),
        ("GNU General Public License v3 (GPLv3)", False),
        ("LGPL-2.1-or-later", False),
        ("MIT AND GPL-2.0-only", False),
        ("GPL-2.0-only OR MIT", True),
        ("UNKNOWN", False),
    ],
)
def test_licence_rule(licence: str, ok: bool) -> None:
    assert _licence_allowed(licence) is ok


def test_every_installed_dependency_has_an_allowed_licence() -> None:
    out = subprocess.run(
        [sys.executable, "-m", "piplicenses", "--format=json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    rows = json.loads(out)
    assert rows, "pip-licenses reported no packages"
    bad = [
        f"{row['Name']} {row['Version']}: {row['License']}"
        for row in rows
        if _norm(row["Name"]) != OWN_PACKAGE and not _licence_allowed(row["License"])
    ]
    assert not bad, f"licences not on the allow-list: {bad}"


def test_ci_audit_job_blocks_the_build() -> None:
    job = _audit_job()
    assert "continue-on-error" not in job


def test_ci_audit_job_runs_the_three_checks() -> None:
    job = _audit_job()
    assert "pip_audit -r requirements.lock" in job
    assert re.search(r"piplicenses .*--allow-only", job), "licence report must enforce the list"
    assert re.search(r"bandit -r src .*(-ll|--severity-level medium)", job)
