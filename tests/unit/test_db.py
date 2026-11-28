"""Unit tests for SQLite database infrastructure and migrations."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from ytmcp.infra.db import MIGRATIONS_DIR, connect, migrate, transaction

pytestmark = pytest.mark.unit

TEN = {
    "schema_version",
    "oauth_token",
    "quota_ledger",
    "request_log",
    "video_cache",
    "channel_cache",
    "kv_cache",
    "playlist_proposal",
    "proposal_item",
    "audit_log",
}


def tables(conn: sqlite3.Connection) -> set[str]:
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    return {row[0] for row in cur.fetchall() if not row[0].startswith("sqlite_")}


@pytest.fixture
def db(tmp_path: Path):
    db_path = tmp_path / "sub" / "t.db"
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


def test_pragmas(db: sqlite3.Connection, tmp_path: Path) -> None:
    journal_mode = db.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(journal_mode).lower() == "wal"

    busy_timeout = db.execute("PRAGMA busy_timeout").fetchone()[0]
    assert busy_timeout == 5000

    foreign_keys = db.execute("PRAGMA foreign_keys").fetchone()[0]
    assert foreign_keys == 1

    synchronous = db.execute("PRAGMA synchronous").fetchone()[0]
    assert synchronous == 1

    row = db.execute("SELECT 1 AS x").fetchone()
    assert row["x"] == 1

    assert (tmp_path / "sub").is_dir()


def test_file_mode(db: sqlite3.Connection, tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("POSIX only")
    db_path = tmp_path / "sub" / "t.db"
    assert db_path.stat().st_mode & 0o777 == 0o600


def test_migrate_creates(db: sqlite3.Connection) -> None:
    assert migrate(db) == 1
    assert tables(db) == TEN
    rows = db.execute("SELECT version FROM schema_version").fetchall()
    assert len(rows) == 1
    assert rows[0]["version"] == 1


def test_migrate_twice(db: sqlite3.Connection) -> None:
    assert migrate(db) == 1
    assert migrate(db) == 1
    rows = db.execute("SELECT version FROM schema_version").fetchall()
    assert len(rows) == 1
    assert rows[0]["version"] == 1


def test_migrate_gap(db: sqlite3.Connection, tmp_path: Path) -> None:
    gap_dir = tmp_path / "gap_mig"
    gap_dir.mkdir(parents=True, exist_ok=True)
    (gap_dir / "001_a.sql").write_text("CREATE TABLE a(x INTEGER);", encoding="utf-8")
    (gap_dir / "003_c.sql").write_text("CREATE TABLE c(x INTEGER);", encoding="utf-8")

    with pytest.raises(ValueError):
        migrate(db, gap_dir)

    assert "a" not in tables(db)


def test_migrate_incremental(db: sqlite3.Connection, tmp_path: Path) -> None:
    inc_dir = tmp_path / "inc_mig"
    inc_dir.mkdir(parents=True, exist_ok=True)
    (inc_dir / "001_init.sql").write_text(
        "CREATE TABLE schema_version(version INTEGER NOT NULL);",
        encoding="utf-8",
    )
    (inc_dir / "002_x.sql").write_text(
        "CREATE TABLE extra(x INTEGER);",
        encoding="utf-8",
    )

    assert migrate(db, inc_dir) == 2
    assert "extra" in tables(db)

    (inc_dir / "003_y.sql").write_text(
        "CREATE TABLE more(x INTEGER);",
        encoding="utf-8",
    )

    assert migrate(db, inc_dir) == 3
    assert "more" in tables(db)

    rows = db.execute("SELECT version FROM schema_version").fetchall()
    assert len(rows) == 1
    assert rows[0]["version"] == 3


def test_migrate_bad_names(db: sqlite3.Connection, tmp_path: Path) -> None:
    bad_dir = tmp_path / "bad_mig"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "bad.sql").write_text("CREATE TABLE b(x INTEGER);", encoding="utf-8")

    with pytest.raises(ValueError):
        migrate(db, bad_dir)

    good_dir = tmp_path / "good_mig"
    good_dir.mkdir(parents=True, exist_ok=True)
    (good_dir / "001_init.sql").write_text(
        "CREATE TABLE schema_version(version INTEGER NOT NULL);",
        encoding="utf-8",
    )
    (good_dir / "notes.txt").write_text("Some notes", encoding="utf-8")

    p_fresh = tmp_path / "good.db"
    conn_fresh = connect(p_fresh)
    try:
        assert migrate(conn_fresh, good_dir) == 1
    finally:
        conn_fresh.close()


def test_migrate_newer_database(db: sqlite3.Connection) -> None:
    assert migrate(db) == 1
    db.execute("UPDATE schema_version SET version = 5")
    with pytest.raises(ValueError):
        migrate(db)


def test_migrate_rolls_back(db: sqlite3.Connection, tmp_path: Path) -> None:
    rb_dir = tmp_path / "rb_mig"
    rb_dir.mkdir(parents=True, exist_ok=True)
    (rb_dir / "001_init.sql").write_text(
        "CREATE TABLE schema_version(version INTEGER NOT NULL);",
        encoding="utf-8",
    )
    (rb_dir / "002_broken.sql").write_text(
        "CREATE TABLE ok(x INTEGER); THIS IS NOT SQL;",
        encoding="utf-8",
    )

    p_rb = tmp_path / "rb.db"
    conn_rb = connect(p_rb)
    try:
        with pytest.raises(sqlite3.Error):
            migrate(conn_rb, rb_dir)
        assert "ok" not in tables(conn_rb)
        assert "schema_version" in tables(conn_rb)
        rows = conn_rb.execute("SELECT version FROM schema_version").fetchall()
        assert len(rows) == 1
        assert rows[0]["version"] == 1
    finally:
        conn_rb.close()


def test_migration_must_create_version_table(db: sqlite3.Connection, tmp_path: Path) -> None:
    z_dir = tmp_path / "z_mig"
    z_dir.mkdir(parents=True, exist_ok=True)
    (z_dir / "001_z.sql").write_text("CREATE TABLE z(x INTEGER);", encoding="utf-8")

    with pytest.raises(ValueError):
        migrate(db, z_dir)

    assert "z" not in tables(db)
    assert "schema_version" not in tables(db)


def test_transaction(db: sqlite3.Connection, tmp_path: Path) -> None:
    assert migrate(db) == 1
    db_path = tmp_path / "sub" / "t.db"

    with transaction(db):
        db.execute(
            "INSERT INTO audit_log (event, proposal_id, actor, created_at) VALUES (?, ?, ?, ?)",
            ("ev1", "p1", "act1", "2026-01-01T00:00:00Z"),
        )

    conn2 = connect(db_path)
    try:
        row = conn2.execute(
            "SELECT event, proposal_id, actor, created_at FROM audit_log"
        ).fetchone()
        assert row is not None
        assert row["event"] == "ev1"
        assert not db.in_transaction
    finally:
        conn2.close()

    with pytest.raises(ValueError, match="fail"):
        with transaction(db):
            db.execute(
                "INSERT INTO audit_log (event, proposal_id, actor, created_at) VALUES (?, ?, ?, ?)",
                ("ev2", "p2", "act2", "2026-01-02T00:00:00Z"),
            )
            raise ValueError("fail")

    conn3 = connect(db_path)
    try:
        rows = conn3.execute("SELECT event FROM audit_log WHERE event = 'ev2'").fetchall()
        assert len(rows) == 0
        assert not db.in_transaction
    finally:
        conn3.close()


def test_foreign_key(db: sqlite3.Connection) -> None:
    assert migrate(db) == 1
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO proposal_item (proposal_id, pos, video_id, score, duration_s) "
            "VALUES (?, ?, ?, ?, ?)",
            ("nope", 1, "v1", 1.0, 100),
        )


def test_crash_consistency(tmp_path: Path) -> None:
    db_path = tmp_path / "crash.db"
    repo_root = Path(__file__).resolve().parents[2]
    script = (
        "import os, sys, ytmcp.infra.db as db\n"
        "path = sys.argv[1]\n"
        "conn = db.connect(path)\n"
        "db.migrate(conn)\n"
        "conn.execute('BEGIN IMMEDIATE')\n"
        'conn.execute("INSERT INTO audit_log (event, proposal_id, actor, created_at) '
        "VALUES ('test_event', 'prop1', 'user', '2026-01-01T00:00:00Z')\")\n"
        "os._exit(1)\n"
    )

    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root / "src")

    proc = subprocess.run(
        [sys.executable, "-c", script, str(db_path)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 1

    conn = connect(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        assert count == 0
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        assert integrity == "ok"
    finally:
        conn.close()


def test_sql_matches_contract() -> None:
    contract_path = Path(__file__).resolve().parents[2] / "docs" / "design" / "build-contract.md"
    content = contract_path.read_text(encoding="utf-8")
    sec5_start = content.find("## 5.")
    assert sec5_start != -1
    sec6_start = content.find("## 6.", sec5_start)
    assert sec6_start != -1
    sec5_text = content[sec5_start:sec6_start]

    open_fence = sec5_text.find("```sql\n")
    assert open_fence != -1
    open_fence += len("```sql\n")
    close_fence = sec5_text.find("```\n", open_fence)
    assert close_fence != -1
    sql_block = sec5_text[open_fence:close_fence]

    init_sql_path = Path(__file__).resolve().parents[2] / "migrations" / "001_init.sql"
    init_sql = init_sql_path.read_text(encoding="utf-8")

    assert " ".join(sql_block.split()) == " ".join(init_sql.split())


def test_migrations_dir() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    assert MIGRATIONS_DIR == repo_root / "migrations"
    assert (MIGRATIONS_DIR / "001_init.sql").is_file()


def test_transaction_nested_rejected(db: sqlite3.Connection) -> None:
    db.execute("BEGIN IMMEDIATE")
    assert db.in_transaction is True

    with pytest.raises(RuntimeError):
        with transaction(db):
            pass

    assert db.in_transaction is True
    db.execute("ROLLBACK")
    assert db.in_transaction is False


def test_incomplete_sql_rolls_back(db: sqlite3.Connection, tmp_path: Path) -> None:
    mig_dir = tmp_path / "incomplete_mig"
    mig_dir.mkdir(parents=True, exist_ok=True)
    (mig_dir / "001_inc.sql").write_text(
        "CREATE TABLE schema_version(version INTEGER NOT NULL);\n"
        "CREATE TABLE prior_tbl(x INTEGER);\n"
        "CREATE TABLE incomplete (",
        encoding="utf-8",
    )

    with pytest.raises((sqlite3.Error, ValueError)):
        migrate(db, mig_dir)

    assert "prior_tbl" not in tables(db)
    cur = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'")
    assert cur.fetchone() is None


def test_schema_version_multiple_rows_rejected(db: sqlite3.Connection, tmp_path: Path) -> None:
    db.execute("CREATE TABLE schema_version(version INTEGER NOT NULL)")
    db.execute("INSERT INTO schema_version(version) VALUES (1)")
    db.execute("INSERT INTO schema_version(version) VALUES (2)")

    with pytest.raises(ValueError):
        migrate(db, tmp_path)

    rows = db.execute("SELECT version FROM schema_version").fetchall()
    assert len(rows) == 2


def test_empty_migrations_newer_database(db: sqlite3.Connection, tmp_path: Path) -> None:
    assert migrate(db) == 1
    empty_dir = tmp_path / "empty_mig"
    empty_dir.mkdir(parents=True, exist_ok=True)

    with pytest.raises(ValueError):
        migrate(db, empty_dir)

    fresh_path = tmp_path / "fresh.db"
    conn_fresh = connect(fresh_path)
    try:
        assert migrate(conn_fresh, empty_dir) == 0
    finally:
        conn_fresh.close()
