import dataclasses
import pathlib
import sqlite3
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from ytmcp.infra.audit_log import ACTORS, EVENTS, AuditEntry, AuditLog
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate

pytestmark = pytest.mark.unit

IDA = str(uuid.UUID(int=1, version=4))
IDB = str(uuid.UUID(int=2, version=4))


@pytest.fixture
def audit_env(
    tmp_path: pathlib.Path,
) -> Iterator[tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path]]:
    db_path = tmp_path / "a.db"
    conn = connect(db_path)
    migrate(conn)
    clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    log = AuditLog(conn, clock)
    try:
        yield log, clock, conn, tmp_path
    finally:
        conn.close()


def test_round_trip(
    audit_env: tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    log, _, _, _ = audit_env
    log.write("confirm", IDA, "user_confirm")
    log.write("create", IDA, "system")
    log.write("reject", IDB, "user_confirm")

    entries = log.list()
    assert len(entries) == 3

    assert entries[0].audit_id < entries[1].audit_id < entries[2].audit_id

    assert entries[0].event == "confirm"
    assert entries[0].proposal_id == IDA
    assert entries[0].actor == "user_confirm"
    assert entries[0].created_at == "2026-01-15T12:00:00+00:00"

    assert entries[1].event == "create"
    assert entries[1].proposal_id == IDA
    assert entries[1].actor == "system"
    assert entries[1].created_at == "2026-01-15T12:00:00+00:00"

    assert entries[2].event == "reject"
    assert entries[2].proposal_id == IDB
    assert entries[2].actor == "user_confirm"
    assert entries[2].created_at == "2026-01-15T12:00:00+00:00"


def test_created_at_follows_clock(
    audit_env: tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    log, clock, _, _ = audit_env
    log.write("confirm", IDA, "user_confirm")
    clock.advance(90)
    log.write("create", IDA, "system")

    entries = log.list()
    assert len(entries) == 2
    assert entries[0].created_at == "2026-01-15T12:00:00+00:00"
    assert entries[1].created_at == "2026-01-15T12:01:30+00:00"


@pytest.mark.parametrize("event", ["confirm", "create", "reject", "resume", "fail"])
@pytest.mark.parametrize("actor", ["user_confirm", "system"])
def test_allowed_values(
    audit_env: tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path],
    event: str,
    actor: str,
) -> None:
    log, _, _, _ = audit_env
    log.write(event, IDA, actor)
    entries = log.list()
    assert len(entries) == 1
    assert entries[0].event == event
    assert entries[0].actor == actor


def test_invalid_values(
    audit_env: tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    log, _, _, _ = audit_env

    # Invalid events
    for invalid_event in ["delete", "", "Confirm", 5, None]:
        with pytest.raises(ValueError):
            log.write(invalid_event, IDA, "user_confirm")  # type: ignore[arg-type]

    # Invalid actors
    for invalid_actor in ["admin", "", None]:
        with pytest.raises(ValueError):
            log.write("confirm", IDA, invalid_actor)  # type: ignore[arg-type]

    # Invalid proposal IDs
    uuid1_str = str(uuid.uuid1())
    for invalid_pid in [
        "not-a-uuid",
        str(uuid.UUID(int=0xA, version=4)).upper(),
        uuid1_str,
        "",
        None,
        IDA + " ",
    ]:
        with pytest.raises(ValueError):
            log.write("confirm", invalid_pid, "user_confirm")  # type: ignore[arg-type]


def test_filter(
    audit_env: tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    log, _, _, _ = audit_env
    log.write("confirm", IDA, "user_confirm")
    log.write("create", IDA, "system")
    log.write("reject", IDB, "user_confirm")

    entries_a = log.list(IDA)
    assert len(entries_a) == 2
    assert all(e.proposal_id == IDA for e in entries_a)
    assert entries_a[0].audit_id < entries_a[1].audit_id

    entries_b = log.list(IDB)
    assert len(entries_b) == 1
    assert entries_b[0].proposal_id == IDB

    all_entries = log.list()
    assert len(all_entries) == 3
    assert all_entries[0].audit_id < all_entries[1].audit_id < all_entries[2].audit_id

    with pytest.raises(ValueError):
        log.list("bad")


def test_persistence(
    audit_env: tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    log, clock, conn, tmp_path = audit_env
    log.write("confirm", IDA, "user_confirm")
    log.write("create", IDA, "system")

    # Second connection to the same SQLite database file
    db_path = tmp_path / "a.db"
    conn2 = connect(db_path)
    try:
        log2 = AuditLog(conn2, clock)
        entries2 = log2.list()
        assert len(entries2) == 2
        assert entries2[0].event == "confirm"
        assert entries2[1].event == "create"
    finally:
        conn2.close()

    # New AuditLog object using the original connection
    log3 = AuditLog(conn, clock)
    entries3 = log3.list()
    assert len(entries3) == 2


def test_only_allowed_text_stored(
    audit_env: tuple[AuditLog, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    log, _, conn, _ = audit_env
    log.write("confirm", IDA, "user_confirm")
    log.write("create", IDA, "system")

    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT event FROM audit_log")
    stored_events = {row[0] for row in cursor.fetchall()}
    assert stored_events.issubset(EVENTS)

    cursor.execute("SELECT DISTINCT actor FROM audit_log")
    stored_actors = {row[0] for row in cursor.fetchall()}
    assert stored_actors.issubset(ACTORS)

    cursor.execute("PRAGMA table_info(audit_log)")
    columns = [row[1] for row in cursor.fetchall()]
    assert columns == ["audit_id", "event", "proposal_id", "actor", "created_at"]


def test_entry_frozen() -> None:
    entry = AuditEntry(
        audit_id=1,
        event="confirm",
        proposal_id=IDA,
        actor="user_confirm",
        created_at="2026-01-15T12:00:00+00:00",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry.audit_id = 2  # type: ignore[misc]


def test_constants() -> None:
    assert EVENTS == frozenset({"confirm", "create", "reject", "resume", "fail"})
    assert ACTORS == frozenset({"user_confirm", "system"})
