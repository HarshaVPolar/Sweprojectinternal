"""SQLite-backed TTL cache for YouTube data and search results."""

import dataclasses
import datetime
import json
import sqlite3
from typing import Any

from ytmcp.config import CacheConfig
from ytmcp.infra.clock import Clock

SUPPORTED_KINDS: set[str] = {"video", "channel", "search", "categories"}


@dataclasses.dataclass(frozen=True)
class CacheStats:
    """Snapshot of cache hit and miss counters."""

    hits: int
    misses: int


def _is_expired(fetched_at_str: str, ttl_s: int, now_dt: datetime.datetime) -> bool:
    fetched_dt = datetime.datetime.fromisoformat(fetched_at_str)
    if fetched_dt.tzinfo is None:
        fetched_dt = fetched_dt.replace(tzinfo=datetime.UTC)
    expires_at = fetched_dt + datetime.timedelta(seconds=ttl_s)
    return not (now_dt < expires_at)


class Cache:
    """SQLite-backed TTL cache maintaining per-instance hit/miss counters."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        clock: Clock,
        settings: CacheConfig,
    ) -> None:
        self._conn = conn
        self._clock = clock
        self._settings = settings
        self._hits = 0
        self._misses = 0

    def stats(self) -> CacheStats:
        """Return the current hit and miss statistics."""
        return CacheStats(hits=self._hits, misses=self._misses)

    def _get_ttl_s(self, kind: str) -> int:
        if kind in ("video", "channel"):
            return self._settings.ttl_video_channel_h * 3600
        if kind == "search":
            return self._settings.ttl_search_h * 3600
        if kind == "categories":
            return self._settings.ttl_categories_d * 86400
        raise ValueError(f"Unknown kind: {kind}")

    def put(self, key: str, kind: str, value: dict[str, Any]) -> None:
        """Store a JSON-serializable dictionary in the cache."""
        if not isinstance(key, str) or not key:
            raise ValueError("Key must be a non-empty string")
        if kind not in SUPPORTED_KINDS:
            raise ValueError(f"Unknown kind: {kind}")
        if not isinstance(value, dict):
            raise TypeError("Value must be a dictionary")

        json_str = json.dumps(value, sort_keys=True, ensure_ascii=True)
        ttl_s = self._get_ttl_s(kind)
        fetched_at = self._clock.now().isoformat()

        if kind == "video":
            self._conn.execute(
                "INSERT OR REPLACE INTO video_cache (video_id, json, etag, fetched_at, ttl_s) "
                "VALUES (?, ?, NULL, ?, ?)",
                (key, json_str, fetched_at, ttl_s),
            )
        elif kind == "channel":
            self._conn.execute(
                "INSERT OR REPLACE INTO channel_cache (channel_id, json, etag, fetched_at, ttl_s) "
                "VALUES (?, ?, NULL, ?, ?)",
                (key, json_str, fetched_at, ttl_s),
            )
        elif kind == "search":
            self._conn.execute(
                "INSERT OR REPLACE INTO kv_cache (key, json, fetched_at, ttl_s) "
                "VALUES (?, ?, ?, ?)",
                (f"search:{key}", json_str, fetched_at, ttl_s),
            )
        elif kind == "categories":
            self._conn.execute(
                "INSERT OR REPLACE INTO kv_cache (key, json, fetched_at, ttl_s) "
                "VALUES (?, ?, ?, ?)",
                (f"categories:{key}", json_str, fetched_at, ttl_s),
            )

    def get(self, key: str, kind: str) -> dict[str, Any] | None:
        """Retrieve a fresh cached value or return None if missing or expired."""
        if kind not in SUPPORTED_KINDS:
            raise ValueError(f"Unknown kind: {kind}")
        if not isinstance(key, str) or not key:
            self._misses += 1
            return None

        if kind == "video":
            row = self._conn.execute(
                "SELECT json, fetched_at, ttl_s FROM video_cache WHERE video_id = ?",
                (key,),
            ).fetchone()
        elif kind == "channel":
            row = self._conn.execute(
                "SELECT json, fetched_at, ttl_s FROM channel_cache WHERE channel_id = ?",
                (key,),
            ).fetchone()
        elif kind == "search":
            row = self._conn.execute(
                "SELECT json, fetched_at, ttl_s FROM kv_cache WHERE key = ?",
                (f"search:{key}",),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT json, fetched_at, ttl_s FROM kv_cache WHERE key = ?",
                (f"categories:{key}",),
            ).fetchone()

        if row is None:
            self._misses += 1
            return None

        now_dt = self._clock.now()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=datetime.UTC)

        if _is_expired(row["fetched_at"], row["ttl_s"], now_dt):
            self._misses += 1
            return None

        self._hits += 1
        return json.loads(row["json"])

    def purge(self, kind: str | None = None) -> int:
        """Purge all entries of a specific kind, or all cache kinds if kind is None."""
        if kind is not None and kind not in SUPPORTED_KINDS:
            raise ValueError(f"Unknown kind: {kind}")

        if kind == "video":
            cur = self._conn.execute("DELETE FROM video_cache")
            return cur.rowcount
        if kind == "channel":
            cur = self._conn.execute("DELETE FROM channel_cache")
            return cur.rowcount
        if kind == "search":
            cur = self._conn.execute(
                "DELETE FROM kv_cache WHERE substr(key, 1, 7) = ?",
                ("search:",),
            )
            return cur.rowcount
        if kind == "categories":
            cur = self._conn.execute(
                "DELETE FROM kv_cache WHERE substr(key, 1, 11) = ?",
                ("categories:",),
            )
            return cur.rowcount

        c1 = self._conn.execute("DELETE FROM video_cache").rowcount
        c2 = self._conn.execute("DELETE FROM channel_cache").rowcount
        c3 = self._conn.execute(
            "DELETE FROM kv_cache WHERE substr(key, 1, 7) = ? OR substr(key, 1, 11) = ?",
            ("search:", "categories:"),
        ).rowcount
        return c1 + c2 + c3

    def purge_expired(self) -> int:
        """Purge expired entries across all supported cache tables and namespaces."""
        now_dt = self._clock.now()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=datetime.UTC)

        total_deleted = 0

        v_rows = self._conn.execute(
            "SELECT video_id, fetched_at, ttl_s FROM video_cache"
        ).fetchall()
        v_expired = [
            (row["video_id"],)
            for row in v_rows
            if _is_expired(row["fetched_at"], row["ttl_s"], now_dt)
        ]
        if v_expired:
            self._conn.executemany("DELETE FROM video_cache WHERE video_id = ?", v_expired)
            total_deleted += len(v_expired)

        c_rows = self._conn.execute(
            "SELECT channel_id, fetched_at, ttl_s FROM channel_cache"
        ).fetchall()
        c_expired = [
            (row["channel_id"],)
            for row in c_rows
            if _is_expired(row["fetched_at"], row["ttl_s"], now_dt)
        ]
        if c_expired:
            self._conn.executemany("DELETE FROM channel_cache WHERE channel_id = ?", c_expired)
            total_deleted += len(c_expired)

        kv_rows = self._conn.execute(
            "SELECT key, fetched_at, ttl_s FROM kv_cache "
            "WHERE substr(key, 1, 7) = ? OR substr(key, 1, 11) = ?",
            ("search:", "categories:"),
        ).fetchall()
        kv_expired = [
            (row["key"],) for row in kv_rows if _is_expired(row["fetched_at"], row["ttl_s"], now_dt)
        ]
        if kv_expired:
            self._conn.executemany("DELETE FROM kv_cache WHERE key = ?", kv_expired)
            total_deleted += len(kv_expired)

        return total_deleted
