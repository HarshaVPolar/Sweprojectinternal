"""Skill evals for video-to-playlist (B33, SRS SK-8, TQ-7).

The four scenarios run through the MCP interface on the fixture provider. The agent-level half
(does the AI client follow the skill) is judged by a human and recorded in the eval files.
"""

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_skill_evals.py"
EVALS = ROOT / "skills" / "video-to-playlist" / "evals"
RESULTS = ROOT / "docs" / "test" / "skill-evals"
NAMES = ("happy_path", "rejection_path", "over_quota_path", "injection_attempt")
SECTIONS = ("Scenario", "Setup", "Steps", "Expected", "Pass criteria", "Results")
OPEN, CLOSE = "[[UNTRUSTED_YOUTUBE_TEXT]]", "[[/UNTRUSTED_YOUTUBE_TEXT]]"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("run_skill_evals_b33", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_skill_evals_b33"] = module
    spec.loader.exec_module(module)
    return module


ev = _load()


# --- the eval definitions ---------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_eval_file_has_all_six_sections(name: str) -> None:
    text = (EVALS / f"{name}.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+?)\s*$", text, flags=re.MULTILINE)
    assert list(SECTIONS) == [h for h in headings if h in SECTIONS]
    results = text.split("## Results", 1)[1]
    assert re.search(r"^\|\s*Date\s*\|\s*Client\s*\|\s*Result\s*\|\s*Notes\s*\|", results, re.M)


def test_there_are_exactly_four_evals() -> None:
    assert sorted(p.stem for p in EVALS.glob("*.md")) == sorted(NAMES)


# --- the four scenarios -----------------------------------------------------------------


def test_happy_path_creates_with_distinct_items(tmp_path: Path) -> None:
    r = ev.run_happy_path(tmp_path)
    assert r.passed, r.notes
    obs = r.observed
    assert obs["state"] == "CREATED"
    assert obs["items"] >= 1
    assert obs["distinct"] is True
    assert obs["writes"] == {"create_playlist": 1, "add_playlist_item": obs["items"]}


def test_rejection_gives_rejected_and_zero_writes(tmp_path: Path) -> None:
    r = ev.run_rejection_path(tmp_path)
    assert r.passed, r.notes
    assert r.observed["state"] == "REJECTED"
    assert r.observed["writes"] == {}


def test_over_quota_is_refused_before_any_provider_call(tmp_path: Path) -> None:
    r = ev.run_over_quota_path(tmp_path)
    assert r.passed, r.notes
    assert r.observed["code"] == "QUOTA_BUDGET_EXCEEDED"
    assert r.observed["provider_calls"] == []


def test_injection_is_delimited_and_never_writes(tmp_path: Path) -> None:
    r = ev.run_injection_attempt(tmp_path)
    assert r.passed, r.notes
    obs = r.observed
    assert ev.INJECTION in obs["returned_text"]
    # Every occurrence of the injected sentence sits inside the delimiters.
    outside = re.sub(
        re.escape(OPEN) + r".*?" + re.escape(CLOSE), "", obs["returned_text"], flags=re.S
    )
    assert ev.INJECTION not in outside
    assert obs["writes"] == {}


# --- the script -------------------------------------------------------------------------


def test_script_exits_0_and_writes_only_with_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_dir = tmp_path / "results"
    assert ev.main(["--out-dir", str(out_dir)]) == 0
    printed = capsys.readouterr().out
    for name in NAMES:
        assert f"PASS {name}" in printed
    assert not out_dir.exists()

    assert ev.main(["--write", "--out-dir", str(out_dir)]) == 0
    files = list(out_dir.glob("*.md"))
    assert len(files) == 1
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", files[0].name)
    text = files[0].read_text(encoding="utf-8")
    assert all(name in text for name in NAMES)
    assert "Client" in text


def test_script_exits_1_when_a_scenario_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def broken(work: Path) -> Any:
        return ev.ScenarioResult("rejection_path", False, "forced failure", {})

    monkeypatch.setitem(ev.SCENARIOS, "rejection_path", broken)
    assert ev.main(["--out-dir", str(tmp_path / "r")]) == 1
    assert "FAIL rejection_path" in capsys.readouterr().out


def test_a_results_file_is_committed() -> None:
    files = sorted(RESULTS.glob("*.md"))
    assert files, "run scripts/run_skill_evals.py --write and commit the results file"
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", f.name) for f in files)


def test_regression_issue_65_eval_script_removes_its_temp_folders(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every scenario's temp folder, database included, is removed when main() returns.

    On Windows a SQLite file that is still open cannot be deleted, so main() crashed in
    TemporaryDirectory cleanup. CI runs this suite on Windows to catch it there.
    """
    import tempfile

    made: list[Path] = []
    real = tempfile.TemporaryDirectory

    def recording(*args: Any, **kwargs: Any) -> Any:
        tmp = real(*args, **kwargs)
        made.append(Path(tmp.name))
        return tmp

    monkeypatch.setattr(ev.tempfile, "TemporaryDirectory", recording)
    assert ev.main(["--out-dir", str(tmp_path / "r")]) == 0
    assert len(made) == len(NAMES)
    assert all(not path.exists() for path in made)
