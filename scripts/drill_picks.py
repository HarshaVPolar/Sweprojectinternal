"""Comprehension drill picks (S4-6): one merged change, one skill and one brain note per member.

    python scripts/drill_picks.py --seed 4711 A B C

Choose the seed at the start of the drill (for example, each member says a number and you add
them), so nobody can prepare the exact picks. The same seed gives the same picks. Changes are
feat and fix commits on main; notes exclude the index, log and templates.
"""

from __future__ import annotations

import argparse
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_NOTES = {"index.md", "log.md"}


def changes(root: Path = ROOT) -> list[str]:
    out = subprocess.run(
        ["git", "log", "--format=%h %s", "--no-merges"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    lines = [line for line in out.splitlines() if line.split(" ", 1)[1].startswith(("feat", "fix"))]
    return sorted(lines)


def skills(root: Path = ROOT) -> list[str]:
    return sorted(
        p.parent.relative_to(root / "skills").as_posix()
        for p in (root / "skills").rglob("SKILL.md")
    )


def notes(root: Path = ROOT) -> list[str]:
    found = []
    for p in (root / "brain").rglob("*.md"):
        if p.name in SKIP_NOTES or "templates" in p.parts:
            continue
        found.append(p.relative_to(root).as_posix())
    return sorted(found)


def picks(seed: int, members: list[str], root: Path = ROOT) -> dict[str, tuple[str, str, str]]:
    """Distinct picks per member where the pools allow it."""
    rng = random.Random(seed)
    pools = [changes(root), skills(root), notes(root)]
    drawn = [rng.sample(pool, k=min(len(members), len(pool))) for pool in pools]
    return {
        m: tuple(d[i % len(d)] for d in drawn)  # type: ignore[misc]
        for i, m in enumerate(members)
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("members", nargs="+")
    args = parser.parse_args(argv)
    for member, (change, skill, note) in picks(args.seed, args.members).items():
        print(f"{member}:")
        print(f"  change: {change}")
        print(f"  skill:  skills/{skill}/SKILL.md")
        print(f"  note:   {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
