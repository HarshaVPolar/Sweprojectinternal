"""Live smoke tests executing real YouTube API calls when explicitly opted in."""

import os
from pathlib import Path

import httpx
import pytest

from ytmcp.config import load_settings
from ytmcp.infra.clock import SystemClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.providers.live import LiveYouTubeProvider

pytestmark = pytest.mark.live


def test_live_smoke(tmp_path: Path) -> None:
    api_key = os.environ.get("YT_API_KEY", "").strip()
    opt_in = os.environ.get("YTMCP_RUN_LIVE_SMOKE", "")

    if not api_key:
        pytest.skip("YT_API_KEY environment variable is missing or whitespace.")

    if opt_in != "1":
        pytest.skip("YTMCP_RUN_LIVE_SMOKE is not set to '1'.")

    smoke_db_env = os.environ.get("YTMCP_SMOKE_DB", "").strip()
    db_path = Path(smoke_db_env) if smoke_db_env else tmp_path / "smoke.db"

    conn = connect(db_path)
    try:
        migrate(conn)
        clock = SystemClock()
        ledger = QuotaLedger(conn, clock)

        with httpx.Client() as client:
            provider = LiveYouTubeProvider.create(
                http_client=client,
                settings=load_settings(env={}),
                api_key=api_key,
                quota_recorder=lambda method, units: ledger.record("smoke", method, units),
            )

            ids = provider.search("linear algebra", max_results=5)
            videos = provider.get_videos(ids)
            categories = provider.video_categories("US")

            assert 1 <= len(ids) <= 5
            assert len(videos) > 0
            assert all(bool(v.title.strip()) for v in videos)
            assert "27" in categories

            spent = ledger.spent_for("smoke")
            assert 102 <= spent <= 500
            print(f"\nLive smoke test completed. Units used: {spent}")
    finally:
        conn.close()
