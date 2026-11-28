"""tests/unit/test_check_quota_budget.py: Unit tests for quota budget checking script."""

from __future__ import annotations

import datetime
import hashlib
import importlib.util
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from ytmcp.infra.clock import FakeClock, SystemClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "check_quota_budget.py"


def load_check_quota_budget_main() -> Callable[[list[str] | None], int]:
    """Load scripts/check_quota_budget.py via importlib registering in sys.modules first."""
    module_name = "check_quota_budget"
    if module_name in sys.modules:
        main_fn = sys.modules[module_name].main
        return main_fn  # type: ignore[no-any-return]

    spec = importlib.util.spec_from_file_location(module_name, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    main_fn = module.main
    return main_fn  # type: ignore[no-any-return]


def make_db(tmp_path: Path, units_by_day: dict[str, int]) -> Path:
    """Create a migrated SQLite database with specified quota ledger entries."""
    db_path = tmp_path / "quota_test.db"
    conn = connect(db_path)
    try:
        migrate(conn)
        for idx, (day_str, units) in enumerate(units_by_day.items()):
            d = datetime.date.fromisoformat(day_str)
            dt = datetime.datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=datetime.UTC)
            clock = FakeClock(start=dt)
            ledger = QuotaLedger(conn, clock)
            ledger.record(
                request_id=f"test_req_{idx}_{day_str}",
                endpoint="videos_list",
                units=units,
            )
    finally:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
    return db_path


def compute_file_hash(path: Path) -> str:
    """Compute SHA-256 hash of a file."""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


@pytest.mark.unit
def test_within_budget(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 1: Normal execution within budget returns exit code 0."""
    main_fn = load_check_quota_budget_main()
    db_path = make_db(tmp_path, {"2026-01-15": 400})

    code = main_fn(["--db", str(db_path), "--max", "500", "--day", "2026-01-15"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.out == "used 400 of 500 units on 2026-01-15\n"
    assert captured.err == ""


@pytest.mark.unit
def test_exactly_at_max(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 2: Exactly at max returns 0; one over max returns 1."""
    main_fn = load_check_quota_budget_main()

    # Case A: exactly 500 units
    db_500 = make_db(tmp_path / "a", {"2026-01-15": 500})
    code_500 = main_fn(["--db", str(db_500), "--max", "500", "--day", "2026-01-15"])
    captured_500 = capsys.readouterr()
    assert code_500 == 0
    assert captured_500.out == "used 500 of 500 units on 2026-01-15\n"
    assert captured_500.err == ""

    # Case B: 501 units
    db_501 = make_db(tmp_path / "b", {"2026-01-15": 501})
    code_501 = main_fn(["--db", str(db_501), "--max", "500", "--day", "2026-01-15"])
    captured_501 = capsys.readouterr()
    assert code_501 == 1
    assert captured_501.out == "used 501 of 500 units on 2026-01-15\n"
    assert captured_501.err == ""


@pytest.mark.unit
def test_other_days_ignored(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 3: Only the requested day's units are counted."""
    main_fn = load_check_quota_budget_main()
    db_path = make_db(tmp_path, {"2026-01-14": 400, "2026-01-15": 300})

    code = main_fn(["--db", str(db_path), "--max", "500", "--day", "2026-01-15"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.out == "used 300 of 500 units on 2026-01-15\n"
    assert captured.err == ""


@pytest.mark.unit
def test_default_max_and_day(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 4: Omitting --max and --day defaults to 500 and today's Pacific reset day."""
    main_fn = load_check_quota_budget_main()
    today_pt = SystemClock().reset_day()
    db_path = make_db(tmp_path, {today_pt: 250})

    code = main_fn(["--db", str(db_path)])
    captured = capsys.readouterr()

    assert code == 0
    assert f"used 250 of 500 units on {today_pt}\n" == captured.out
    assert captured.err == ""


@pytest.mark.unit
def test_empty_ledger(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 5: Empty quota ledger counts 0 units and succeeds."""
    main_fn = load_check_quota_budget_main()
    db_path = make_db(tmp_path, {})

    code = main_fn(["--db", str(db_path), "--max", "500", "--day", "2026-01-15"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.out == "used 0 of 500 units on 2026-01-15\n"
    assert captured.err == ""


@pytest.mark.unit
def test_missing_database(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 6: Non-existent database path returns code 2 and reports missing path."""
    main_fn = load_check_quota_budget_main()
    missing_path = tmp_path / "does_not_exist.db"

    code = main_fn(["--db", str(missing_path)])
    captured = capsys.readouterr()

    assert code == 2
    assert str(missing_path) in captured.err
    assert captured.out == ""


@pytest.mark.unit
def test_not_a_database(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 7: Plain text file and unmigrated database return code 2 with error detail."""
    main_fn = load_check_quota_budget_main()

    # Case A: plain text file
    txt_file = tmp_path / "not_db.txt"
    txt_file.write_text("Hello plain text file\n", encoding="utf-8")
    code_txt = main_fn(["--db", str(txt_file)])
    cap_txt = capsys.readouterr()
    assert code_txt == 2
    assert "Error:" in cap_txt.err
    assert cap_txt.out == ""

    # Case B: valid SQLite database without quota_ledger table
    raw_db = tmp_path / "raw.db"
    conn = sqlite3.connect(raw_db)
    conn.execute("CREATE TABLE other_table (id INT);")
    conn.commit()
    conn.close()

    code_raw = main_fn(["--db", str(raw_db)])
    cap_raw = capsys.readouterr()
    assert code_raw == 2
    assert "quota_ledger" in cap_raw.err
    assert cap_raw.out == ""


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_argv",
    [
        ["--db", "dummy.db", "--max", "abc"],
        ["--db", "dummy.db", "--max", "-1"],
        ["--max", "500"],
        ["--db", "dummy.db", "--day", "2026-13-40"],
        ["--db", "dummy.db", "--day", "tomorrow"],
    ],
)
def test_bad_arguments(bad_argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """Test 8: Invalid CLI arguments return exit code 2."""
    main_fn = load_check_quota_budget_main()
    code = main_fn(bad_argv)
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""


@pytest.mark.unit
def test_read_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Test 9: Script opens database read-only and does not modify it."""
    main_fn = load_check_quota_budget_main()
    db_path = make_db(tmp_path, {"2026-01-15": 100})

    wal_file = Path(f"{db_path}-wal")
    shm_file = Path(f"{db_path}-shm")
    wal_before = wal_file.exists()
    shm_before = shm_file.exists()

    hash_before = compute_file_hash(db_path)
    code = main_fn(["--db", str(db_path), "--day", "2026-01-15"])
    capsys.readouterr()
    hash_after = compute_file_hash(db_path)

    assert code == 0
    assert hash_before == hash_after

    if not wal_before:
        assert not wal_file.exists()
    if not shm_before:
        assert not shm_file.exists()
