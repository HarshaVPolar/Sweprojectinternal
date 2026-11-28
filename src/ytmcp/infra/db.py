"""SQLite database connection and migration infrastructure."""

import collections.abc
import contextlib
import os
import re
import sqlite3
from pathlib import Path

MIGRATIONS_DIR: Path = Path(__file__).resolve().parents[3] / "migrations"


def connect(path: str | Path) -> sqlite3.Connection:
    """Connect to SQLite database and configure connection pragmas.

    A connection may be used by only one thread at a time. check_same_thread=False
    does not make concurrent shared-connection access safe. Callers must serialize access.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    if os.name == "posix" and p.exists():
        p.chmod(0o600)
    return conn


@contextlib.contextmanager
def transaction(
    conn: sqlite3.Connection,
) -> collections.abc.Iterator[sqlite3.Connection]:
    """Execute a block within an IMMEDIATE SQLite transaction."""
    if conn.in_transaction:
        raise RuntimeError(
            "A transaction is already active; nested transactions are not supported."
        )
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        if conn.in_transaction:
            conn.execute("COMMIT")


def _check_standalone_transaction_control(stmt: str) -> None:
    cleaned = re.sub(r"/\*.*?\*/", "", stmt, flags=re.DOTALL)
    cleaned = re.sub(r"--[^\r\n]*", "", cleaned).strip()
    if not cleaned:
        return
    tokens = cleaned.split()
    first_token = tokens[0].upper()
    if first_token in {
        "BEGIN",
        "COMMIT",
        "END",
        "ROLLBACK",
        "SAVEPOINT",
        "RELEASE",
    }:
        raise ValueError(
            f"Standalone transaction control statement '{first_token}' is not allowed in migrations"
        )


def _has_sql_content(text: str) -> bool:
    cleaned = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    cleaned = re.sub(r"--[^\r\n]*", "", cleaned)
    return bool(cleaned.strip())


def _get_migrations(migrations_dir: Path) -> list[tuple[int, Path]]:
    pattern = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
    migrations: list[tuple[int, Path]] = []
    for entry in sorted(migrations_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file():
            continue
        if entry.name.endswith(".sql"):
            m = pattern.match(entry.name)
            if not m:
                raise ValueError(f"Invalid migration filename: {entry.name}")
            migrations.append((int(m.group(1)), entry))
    expected = list(range(1, len(migrations) + 1))
    actual = [num for num, _ in migrations]
    if actual != expected:
        raise ValueError(
            f"Migration numbers must be sequential 1..N without gaps or duplicates, got {actual}"
        )
    return migrations


def _get_current_version(conn: sqlite3.Connection) -> int:
    cur = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'")
    if cur.fetchone() is None:
        return 0
    rows = conn.execute("SELECT version FROM schema_version").fetchall()
    if len(rows) > 1:
        raise ValueError(f"schema_version has multiple rows ({len(rows)})")
    if not rows:
        return 0
    val = rows[0][0]
    return 0 if val is None else int(val)


def _execute_migration_statements(conn: sqlite3.Connection, sql_text: str) -> None:
    accum = ""
    for line in sql_text.splitlines(keepends=True):
        accum += line
        if sqlite3.complete_statement(accum):
            stmt = accum.strip()
            accum = ""
            if stmt:
                _check_standalone_transaction_control(stmt)
                conn.execute(stmt)
    remainder = accum.strip()
    if remainder and _has_sql_content(remainder):
        raise ValueError(f"Incomplete SQL statement at end of migration: {remainder!r}")


def _update_schema_version(conn: sqlite3.Connection, ver: int) -> None:
    cur = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'")
    if cur.fetchone() is None:
        raise ValueError(f"Migration {ver} did not create or preserve schema_version table")
    rows = conn.execute("SELECT version FROM schema_version").fetchall()
    if len(rows) > 1:
        raise ValueError(f"schema_version has multiple rows ({len(rows)})")
    if not rows:
        conn.execute("INSERT INTO schema_version(version) VALUES (?)", (ver,))
    else:
        conn.execute("UPDATE schema_version SET version = ?", (ver,))


def migrate(conn: sqlite3.Connection, migrations_dir: Path | None = None) -> int:
    """Apply migrations up to the latest available version."""
    if conn.in_transaction:
        raise RuntimeError("Cannot run migrations within an active transaction.")
    mdir = MIGRATIONS_DIR if migrations_dir is None else migrations_dir
    migrations = _get_migrations(mdir)
    current_version = _get_current_version(conn)
    total_migrations = len(migrations)

    if total_migrations == 0:
        if current_version == 0:
            return 0
        raise ValueError(
            f"Database version {current_version} is higher than available migrations (0)"
        )

    if current_version > total_migrations:
        msg = (
            f"Database version {current_version} is higher than "
            f"available migrations ({total_migrations})"
        )
        raise ValueError(msg)

    for ver, file_path in migrations:
        if ver <= current_version:
            continue
        sql_text = file_path.read_text(encoding="utf-8")
        conn.execute("BEGIN IMMEDIATE")
        try:
            _execute_migration_statements(conn, sql_text)
            _update_schema_version(conn, ver)
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    return total_migrations
