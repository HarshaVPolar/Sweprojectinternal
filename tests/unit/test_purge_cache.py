"""scripts/purge_cache.py: delete cached YouTube data on request (H3, SRS NFR-CMP-1, SEC-7).

The privacy notice tells users to run this script, so it must remove every cached API record and
every stored proposal, leave nothing readable in the database file, and keep the records that hold
no personal data (quota ledger, audit log).
"""

import importlib.util
import sqlite3
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ytmcp.config import load_settings
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "purge_cache.py"
MARKER = "Zyxwv purge marker title"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("purge_cache_h3", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["purge_cache_h3"] = module
    spec.loader.exec_module(module)
    return module


pc = _load()


class FakeKeyring:
    def __init__(self) -> None:
        self.deleted: list[tuple[str, str]] = []

    def delete_password(self, service: str, user: str) -> None:
        self.deleted.append((service, user))


def _env(data_dir: Path) -> dict[str, str]:
    return {"YTMCP_DATA_DIR": str(data_dir)}


def _count(db: Path, table: str) -> int:
    conn = sqlite3.connect(db)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


@pytest.fixture
def seeded(tmp_path: Path, make_proposal_row: Callable[..., str]) -> Path:
    """A data dir with fresh and expired cache rows, a proposal, a ledger row and an audit row."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db = data_dir / "ytmcp.db"
    settings = load_settings(env=_env(data_dir))
    now = datetime.now(UTC)
    old = FakeClock(now - timedelta(days=30))
    fresh = FakeClock(now)
    conn = connect(db)
    try:
        migrate(conn)
        old_cache = Cache(conn, old, settings.cache)
        old_cache.put("old00000001", "video", {"title": MARKER})
        old_cache.put("old", "search", {"ids": ["old00000001"]})
        new_cache = Cache(conn, fresh, settings.cache)
        new_cache.put("new00000001", "video", {"title": "fresh video"})
        new_cache.put("UCnew", "channel", {"title": "fresh channel"})
        new_cache.put("US", "categories", {"names": {"27": "Education"}})
        make_proposal_row(conn, fresh)
        conn.execute(
            "INSERT INTO quota_ledger (request_id, endpoint, units, pt_day, created_at)"
            " VALUES ('r1', 'videos_list', 1, '2026-12-01', '2026-12-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO audit_log (event, proposal_id, actor, created_at)"
            " VALUES ('confirm', 'p1', 'user', '2026-12-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO oauth_token (token_id, account_hash, scopes, keyring_ref,"
            " issued_at, expires_at) VALUES (1, 'h', 'youtube.readonly', 'keyring',"
            " '2026-12-01T00:00:00+00:00', '2026-12-08T00:00:00+00:00')"
        )
    finally:
        conn.close()
    return data_dir


def test_purge_with_yes_deletes_all_cached_data_and_proposals(
    seeded: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = seeded / "ytmcp.db"
    assert pc.main(["--yes"], env=_env(seeded)) == 0
    for table in ("video_cache", "channel_cache", "kv_cache", "playlist_proposal", "proposal_item"):
        assert _count(db, table) == 0, table
    out = capsys.readouterr().out
    assert "cache" in out.lower() and "proposal" in out.lower()


def test_purge_keeps_records_without_personal_data(seeded: Path) -> None:
    db = seeded / "ytmcp.db"
    assert pc.main(["--yes"], env=_env(seeded)) == 0
    assert _count(db, "quota_ledger") == 1
    assert _count(db, "audit_log") == 1
    assert _count(db, "schema_version") == 1


def test_purge_keeps_the_sign_in_unless_asked(seeded: Path) -> None:
    assert pc.main(["--yes"], env=_env(seeded)) == 0
    assert _count(seeded / "ytmcp.db", "oauth_token") == 1


def test_tokens_option_deletes_the_stored_sign_in(seeded: Path) -> None:
    keyring = FakeKeyring()
    settings = load_settings(env=_env(seeded))
    report = pc.purge(settings, tokens=True, keyring_module=keyring)
    assert report["tokens"] == 1
    assert len(keyring.deleted) == 1
    assert _count(seeded / "ytmcp.db", "oauth_token") == 0


def test_expired_only_keeps_fresh_entries_and_proposals(seeded: Path) -> None:
    db = seeded / "ytmcp.db"
    assert pc.main(["--yes", "--expired-only"], env=_env(seeded)) == 0
    conn = sqlite3.connect(db)
    try:
        videos = {r[0] for r in conn.execute("SELECT video_id FROM video_cache")}
        keys = {r[0] for r in conn.execute("SELECT key FROM kv_cache")}
    finally:
        conn.close()
    assert videos == {"new00000001"}
    assert "search:old" not in keys and "categories:US" in keys
    assert _count(db, "channel_cache") == 1
    assert _count(db, "playlist_proposal") == 1


def test_deleted_data_is_not_left_readable_in_the_file(seeded: Path) -> None:
    assert pc.main(["--yes"], env=_env(seeded)) == 0
    for path in seeded.glob("ytmcp.db*"):
        assert MARKER.encode() not in path.read_bytes(), path.name


def test_without_yes_it_asks_and_a_no_changes_nothing(
    seeded: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: list[str] = []

    def answer(prompt: str) -> str:
        asked.append(prompt)
        return "n"

    assert pc.main([], env=_env(seeded), input_fn=answer) == 1
    assert len(asked) == 1
    assert _count(seeded / "ytmcp.db", "video_cache") == 2
    assert "nothing" in capsys.readouterr().out.lower()


def test_without_yes_a_yes_answer_purges(seeded: Path) -> None:
    assert pc.main([], env=_env(seeded), input_fn=lambda _prompt: "y") == 0
    assert _count(seeded / "ytmcp.db", "video_cache") == 0


def test_no_database_means_nothing_to_purge(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "never-used"
    assert pc.main(["--yes"], env=_env(data_dir)) == 0
    assert not data_dir.exists()
    assert "nothing to purge" in capsys.readouterr().out.lower()


def test_the_database_is_closed_afterwards(seeded: Path) -> None:
    """Windows cannot delete an open file; the script must not keep the database open."""
    assert pc.main(["--yes"], env=_env(seeded)) == 0
    for path in seeded.glob("ytmcp.db*"):
        path.unlink()
    assert not list(seeded.glob("ytmcp.db*"))
