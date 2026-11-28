"""Unit tests for the SQLite-backed TTL cache."""

import dataclasses
import datetime
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from ytmcp.config import load_settings
from ytmcp.infra.cache import Cache, CacheStats
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate

pytestmark = pytest.mark.unit

KINDS = ["video", "channel", "search", "categories"]


@pytest.fixture
def cache_fixture(tmp_path: Path):
    db_path = tmp_path / "c.db"
    conn = connect(db_path)
    migrate(conn)
    start_dt = datetime.datetime(2026, 1, 15, 12, 0, 0, tzinfo=datetime.UTC)
    clock = FakeClock(start_dt)
    settings = load_settings(env={}).cache
    cache = Cache(conn, clock, settings)
    try:
        yield cache, clock, conn
    finally:
        conn.close()


@pytest.mark.parametrize("kind", KINDS)
def test_round_trip(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection], kind: str) -> None:
    cache, _, _ = cache_fixture
    val: dict[str, Any] = {"a": [1, 2], "b": {"c": None}}
    cache.put("k1", kind, val)
    assert cache.get("k1", kind) == val
    assert cache.get("other", kind) is None


@pytest.mark.parametrize(
    ("kind", "ttl"),
    [
        ("video", 86400),
        ("channel", 86400),
        ("search", 86400),
        ("categories", 604800),
    ],
)
def test_expiry_boundaries(
    cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection],
    kind: str,
    ttl: int,
) -> None:
    cache, clock, _ = cache_fixture
    val = {"test": 123}
    cache.put("k_exp", kind, val)

    clock.advance(ttl - 1)
    assert cache.get("k_exp", kind) == val

    clock.advance(1)
    assert cache.get("k_exp", kind) is None


def test_no_collision(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, _, _ = cache_fixture
    for kind in KINDS:
        cache.put("abc", kind, {"kind": kind})

    for kind in KINDS:
        res = cache.get("abc", kind)
        assert res == {"kind": kind}


def test_overwrite_refreshes(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, clock, conn = cache_fixture
    cache.put("k", "video", {"v": 1})

    clock.advance(86400 - 10)
    put_time = clock.now().isoformat()
    cache.put("k", "video", {"v": 2})

    clock.advance(20)
    assert cache.get("k", "video") == {"v": 2}

    row = conn.execute(
        "SELECT fetched_at, ttl_s FROM video_cache WHERE video_id = ?", ("k",)
    ).fetchone()
    assert row["fetched_at"] == put_time
    assert row["ttl_s"] == 86400


def test_stats(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, clock, conn = cache_fixture
    assert cache.get("missing", "video") is None
    cache.put("k", "video", {"x": 1})
    assert cache.get("k", "video") == {"x": 1}
    assert cache.get("k", "video") == {"x": 1}

    stats = cache.stats()
    assert stats == CacheStats(hits=2, misses=1)

    clock.advance(100000)
    assert cache.get("k", "video") is None
    stats_after_expiry = cache.stats()
    assert stats_after_expiry == CacheStats(hits=2, misses=2)

    with pytest.raises(dataclasses.FrozenInstanceError):
        stats_after_expiry.hits = 99  # type: ignore[misc]

    c2 = Cache(conn, clock, load_settings(env={}).cache)
    assert c2.stats() == CacheStats(hits=0, misses=0)


def test_purge_kind(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, _, conn = cache_fixture
    cache.put("v", "video", {"v": 1})
    cache.put("c", "channel", {"c": 1})
    cache.put("s", "search", {"s": 1})
    cache.put("cat", "categories", {"cat": 1})

    conn.execute(
        "INSERT INTO kv_cache (key, json, fetched_at, ttl_s) VALUES (?, ?, ?, ?)",
        ("unrelated:1", "{}", "2026-01-15T12:00:00+00:00", 100),
    )

    deleted_video = cache.purge("video")
    assert deleted_video == 1
    assert cache.get("v", "video") is None
    assert cache.get("c", "channel") == {"c": 1}

    deleted_all = cache.purge()
    assert deleted_all == 3
    assert cache.get("c", "channel") is None
    assert cache.get("s", "search") is None
    assert cache.get("cat", "categories") is None

    row = conn.execute("SELECT key FROM kv_cache WHERE key = ?", ("unrelated:1",)).fetchone()
    assert row is not None

    assert cache.purge("search") == 0


def test_purge_expired(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, clock, conn = cache_fixture
    cache.put("v1", "video", {"name": "v1"})
    clock.advance(86399)
    cache.put("c1", "channel", {"name": "c1"})
    clock.advance(2)

    deleted = cache.purge_expired()
    assert deleted == 1
    assert cache.get("v1", "video") is None
    assert cache.get("c1", "channel") == {"name": "c1"}

    assert cache.purge_expired() == 0

    cache.put("s1", "search", {"name": "s1"})
    clock.advance(86400)
    deleted_s1 = cache.purge_expired()
    assert deleted_s1 >= 1
    assert cache.get("s1", "search") is None

    conn.execute(
        "INSERT INTO kv_cache (key, json, fetched_at, ttl_s) VALUES (?, ?, ?, ?)",
        ("unrelated:keep", "{}", clock.now().isoformat(), 100),
    )
    cache.purge_expired()
    row = conn.execute("SELECT key FROM kv_cache WHERE key = ?", ("unrelated:keep",)).fetchone()
    assert row is not None


def test_unknown_kind(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, _, _ = cache_fixture
    with pytest.raises(ValueError):
        cache.get("k", "nope")
    with pytest.raises(ValueError):
        cache.put("k", "nope", {})
    with pytest.raises(ValueError):
        cache.purge("nope")


def test_bad_input(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, _, _ = cache_fixture
    with pytest.raises(TypeError):
        cache.put("k", "video", {"x": object()})
    with pytest.raises(TypeError):
        cache.put("k", "video", [1, 2])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        cache.put("", "video", {})
    with pytest.raises(ValueError):
        cache.put(5, "video", {})  # type: ignore[arg-type]


def test_ttl_from_settings(tmp_path: Path) -> None:
    settings = load_settings(env={"YTMCP_CACHE__TTL_VIDEO_CHANNEL_H": "1"}).cache
    conn = connect(tmp_path / "custom_ttl.db")
    try:
        migrate(conn)
        clock = FakeClock(datetime.datetime(2026, 1, 15, 12, 0, 0, tzinfo=datetime.UTC))
        cache = Cache(conn, clock, settings)
        cache.put("v1", "video", {"data": 1})

        clock.advance(3599)
        assert cache.get("v1", "video") == {"data": 1}

        clock.advance(1)
        assert cache.get("v1", "video") is None
    finally:
        conn.close()


def test_persistence(
    cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection], tmp_path: Path
) -> None:
    cache, clock, conn = cache_fixture
    cache.put("persisted", "video", {"hello": "world"})

    row = conn.execute(
        "SELECT fetched_at FROM video_cache WHERE video_id = ?", ("persisted",)
    ).fetchone()
    assert row["fetched_at"] == "2026-01-15T12:00:00+00:00"

    c2 = Cache(conn, clock, load_settings(env={}).cache)
    assert c2.get("persisted", "video") == {"hello": "world"}

    conn2 = connect(tmp_path / "c.db")
    try:
        c3 = Cache(conn2, clock, load_settings(env={}).cache)
        assert c3.get("persisted", "video") == {"hello": "world"}
    finally:
        conn2.close()


def test_stored_ttl_and_etag(cache_fixture: tuple[Cache, FakeClock, sqlite3.Connection]) -> None:
    cache, clock, conn = cache_fixture
    cache.put("v_check", "video", {"item": 1})
    row = conn.execute(
        "SELECT video_id, json, etag, fetched_at, ttl_s FROM video_cache WHERE video_id = ?",
        ("v_check",),
    ).fetchone()
    assert row["ttl_s"] == 86400
    assert row["etag"] is None
    assert row["fetched_at"] == clock.now().isoformat()


def test_ttl_captured_at_put(tmp_path: Path) -> None:
    conn = connect(tmp_path / "captured.db")
    try:
        migrate(conn)
        start = datetime.datetime(2026, 1, 15, 12, 0, 0, tzinfo=datetime.UTC)
        clock = FakeClock(start)
        s1 = load_settings(env={"YTMCP_CACHE__TTL_VIDEO_CHANNEL_H": "1"}).cache
        c1 = Cache(conn, clock, s1)
        c1.put("v_cap", "video", {"foo": "bar"})

        row = conn.execute(
            "SELECT ttl_s FROM video_cache WHERE video_id = ?", ("v_cap",)
        ).fetchone()
        assert row["ttl_s"] == 3600

        s2 = load_settings(env={"YTMCP_CACHE__TTL_VIDEO_CHANNEL_H": "10"}).cache
        c2 = Cache(conn, clock, s2)
        row2 = conn.execute(
            "SELECT ttl_s FROM video_cache WHERE video_id = ?", ("v_cap",)
        ).fetchone()
        assert row2["ttl_s"] == 3600

        clock.advance(3599)
        assert c2.get("v_cap", "video") == {"foo": "bar"}

        clock.advance(1)
        assert c2.get("v_cap", "video") is None
    finally:
        conn.close()
