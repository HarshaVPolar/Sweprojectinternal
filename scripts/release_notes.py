"""Check a release's version everywhere and print its notes from CHANGELOG.md (S4-7).

    python scripts/release_notes.py 1.0.0 > notes.md

Exit code 1 unless pyproject.toml, ytmcp.__version__ and a `## [1.0.0]` CHANGELOG section all
say the same version. release.yml runs it before building and publishing the release.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def project_version(root: Path = ROOT) -> str:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def package_version(root: Path = ROOT) -> str:
    text = (root / "src" / "ytmcp" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else ""


def section(changelog: str, version: str) -> str | None:
    """The body of `## [version]` up to the next `## [`, or None."""
    match = re.search(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog, re.S | re.M
    )
    return match.group(1).strip() if match else None


def problems(version: str, root: Path = ROOT) -> list[str]:
    found = []
    if project_version(root) != version:
        found.append(f"pyproject.toml has {project_version(root)}, not {version}")
    if package_version(root) != version:
        found.append(f"ytmcp.__version__ is {package_version(root)}, not {version}")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    if not section(changelog, version):
        found.append(f"CHANGELOG.md has no '## [{version}]' section")
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: release_notes.py VERSION", file=sys.stderr)
        return 2
    version = args[0].removeprefix("v")
    found = problems(version)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    print(section(changelog, version))
    return 0


if __name__ == "__main__":
    sys.exit(main())
