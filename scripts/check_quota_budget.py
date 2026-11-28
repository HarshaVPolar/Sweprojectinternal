"""scripts/check_quota_budget.py: Check YouTube API quota budget against local SQLite ledger."""

from __future__ import annotations

import argparse
import datetime
import sqlite3
import sys
from pathlib import Path

from ytmcp.infra.clock import SystemClock


def parse_arguments(argv: list[str] | None = None) -> tuple[argparse.Namespace | None, int]:
    """Parse command line arguments; return (args, 0) or (None, exit_code)."""
    parser = argparse.ArgumentParser(
        description="Check YouTube API quota budget against local SQLite ledger."
    )
    parser.add_argument(
        "--db",
        required=True,
        help="Path to SQLite database file.",
    )
    parser.add_argument(
        "--max",
        dest="max_units",
        type=int,
        default=500,
        help="Maximum allowable quota units (default: 500).",
    )
    parser.add_argument(
        "--day",
        default=None,
        help="Pacific reset day formatted as YYYY-MM-DD (default: today's Pacific reset day).",
    )

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return None, code

    return args, 0


def validate_inputs(args: argparse.Namespace) -> tuple[str | None, int]:
    """Validate max_units and day; return (validated_day, 0) or (None, 2)."""
    if args.max_units < 0:
        sys.stderr.write(f"Error: --max must be non-negative, got {args.max_units}\n")
        return None, 2

    if args.day is None:
        day = SystemClock().reset_day()
    else:
        try:
            datetime.date.fromisoformat(args.day)
        except ValueError:
            sys.stderr.write(f"Error: invalid day format: {args.day!r}\n")
            return None, 2
        day = args.day

    return day, 0


def query_spent_units(db_path: Path, day: str) -> tuple[int | None, int]:
    """Open read-only connection, query spent units for day; return (units, 0) or (None, 2)."""
    if not db_path.exists():
        sys.stderr.write(f"Error: database file does not exist: {db_path}\n")
        return None, 2

    wal_path = Path(f"{db_path}-wal")
    shm_path = Path(f"{db_path}-shm")
    had_wal = wal_path.exists()
    had_shm = shm_path.exists()

    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        cursor = conn.execute(
            "SELECT COALESCE(SUM(units), 0) FROM quota_ledger WHERE pt_day = ?",
            (day,),
        )
        row = cursor.fetchone()
        spent = int(row[0]) if row and row[0] is not None else 0
        return spent, 0
    except sqlite3.Error as exc:
        sys.stderr.write(f"Error: SQLite query failed: {exc}\n")
        return None, 2
    finally:
        if conn is not None:
            conn.close()
        if not had_wal and wal_path.exists() and wal_path.stat().st_size == 0:
            wal_path.unlink(missing_ok=True)
        if not had_shm and shm_path.exists():
            shm_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    """Entry point for checking quota budget."""
    args, parse_code = parse_arguments(argv)
    if args is None:
        return parse_code

    day, val_code = validate_inputs(args)
    if day is None:
        return val_code

    spent, query_code = query_spent_units(Path(args.db), day)
    if spent is None:
        return query_code

    sys.stdout.write(f"used {spent} of {args.max_units} units on {day}\n")
    return 0 if spent <= args.max_units else 1


if __name__ == "__main__":
    sys.exit(main())
