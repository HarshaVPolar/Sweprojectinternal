"""scripts/drill_picks.py (S4-6): random but repeatable picks for the comprehension drill."""

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "drill_picks_s46", ROOT / "scripts" / "drill_picks.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["drill_picks_s46"] = module
    spec.loader.exec_module(module)
    return module


dp = _load()

shallow = pytest.mark.skipif(
    len(dp.changes()) < 3, reason="shallow clone (CI checks out one commit)"
)


@shallow
def test_same_seed_same_picks_and_members_differ() -> None:
    first = dp.picks(4711, ["A", "B", "C"])
    assert first == dp.picks(4711, ["A", "B", "C"])
    changes = [first[m][0] for m in "ABC"]
    assert len(set(changes)) == 3


@shallow
def test_picks_are_real_items() -> None:
    for change, skill, note in dp.picks(7, ["A", "B", "C"]).values():
        assert change.split(" ", 1)[1].startswith(("feat", "fix"))
        assert (ROOT / "skills" / skill / "SKILL.md").is_file()
        assert (ROOT / note).is_file()
        assert Path(note).name not in ("index.md", "log.md")


@shallow
def test_main_prints_each_member(capsys: pytest.CaptureFixture[str]) -> None:
    assert dp.main(["--seed", "3", "Ann", "Bo"]) == 0
    out = capsys.readouterr().out
    assert "Ann:" in out and "Bo:" in out and "skills/" in out
