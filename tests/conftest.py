"""Shared pytest fixtures for the YouTube Video Intelligence MCP test suite."""

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from ytmcp.models import PlaylistRequest
from ytmcp.providers.transport import fixture_key
from ytmcp.services.confirmation_gate import items_hash


@pytest.fixture
def tmp_fixture_dir(tmp_path: Path) -> Path:
    """Create and return a fresh directory named youtube inside pytest tmp_path."""
    d = tmp_path / "youtube"
    d.mkdir(parents=True, exist_ok=True)
    return d


@pytest.fixture
def write_fixture(
    tmp_fixture_dir: Path,
) -> Callable[..., Path]:
    """Return a callable that writes a JSON fixture file and returns its path."""

    def _writer(
        method: str,
        params: Mapping[str, Any],
        response: Any,
        status: int | None = None,
    ) -> Path:
        key = fixture_key(method, params)
        file_path = tmp_fixture_dir / f"{key}.json"
        payload: dict[str, Any] = {
            "method": method,
            "args": dict(params),
            "response": response,
        }
        if status is not None:
            payload["status"] = status
        file_path.write_text(json.dumps(payload), encoding="utf-8")
        return file_path

    return _writer


@pytest.fixture
def make_video_item() -> Callable[..., dict[str, Any]]:
    """Return a factory for raw API video items."""

    def _factory(
        video_id: str = "vid00000001",
        title: str = "Linear algebra basics",
    ) -> dict[str, Any]:
        return {
            "id": video_id,
            "snippet": {
                "publishedAt": "2024-05-01T10:00:00Z",
                "channelId": "UC" + "a" * 22,
                "title": title,
                "description": "Vectors and matrices.",
                "channelTitle": "Math Channel",
                "tags": ["algebra", "math"],
                "categoryId": "27",
                "liveBroadcastContent": "none",
                "defaultAudioLanguage": "en",
            },
            "contentDetails": {
                "duration": "PT10M",
            },
            "status": {
                "privacyStatus": "public",
                "embeddable": True,
            },
            "statistics": {
                "viewCount": "100",
                "likeCount": "10",
            },
        }

    return _factory


@pytest.fixture
def make_channel_item() -> Callable[[str], dict[str, Any]]:
    """Return a factory for raw API channel items."""

    def _factory(channel_id: str) -> dict[str, Any]:
        return {
            "id": channel_id,
            "snippet": {
                "title": f"Channel {channel_id}",
                "description": "Channel description",
                "publishedAt": "2020-01-01T00:00:00Z",
            },
            "statistics": {
                "subscriberCount": "100",
                "hiddenSubscriberCount": False,
                "videoCount": "5",
            },
            "contentDetails": {
                "relatedPlaylists": {
                    "uploads": "UU" + channel_id[2:],
                },
            },
        }

    return _factory


@pytest.fixture
def make_proposal_row() -> Callable[..., str]:
    """Return a factory function that inserts a playlist_proposal and its items."""

    def make(
        conn: Any,
        clock: Any,
        *,
        proposal_id: str | None = None,
        state: str = "PROPOSED",
        video_ids: Sequence[str] = ("vid00000001", "vid00000002"),
        request: PlaylistRequest | None = None,
        expires_in_s: int = 900,
        feasible: bool = True,
        total_s: int | None = None,
        playlist_id: str | None = None,
    ) -> str:
        req = (
            request
            if request is not None
            else PlaylistRequest(
                topic="linear algebra",
                total_duration_s=7200,
                max_video_duration_s=1200,
                language="en",
            )
        )
        pid = proposal_id if proposal_id is not None else str(uuid.uuid4())
        req_json = req.model_dump_json()
        v_ids = list(video_ids)
        i_hash = items_hash(req, v_ids)
        dur_total = total_s if total_s is not None else 600 * len(v_ids)
        feas = 1 if feasible else 0
        now = clock.now()
        created_at = now.isoformat()
        expires_at = (now + timedelta(seconds=expires_in_s)).isoformat()

        conn.execute(
            "INSERT INTO playlist_proposal (proposal_id, request_json, items_hash,"
            " total_s, feasible, state, playlist_id, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                pid,
                req_json,
                i_hash,
                dur_total,
                feas,
                state,
                playlist_id,
                created_at,
                expires_at,
            ),
        )

        for idx, vid in enumerate(v_ids, start=1):
            conn.execute(
                "INSERT INTO proposal_item (proposal_id, pos, video_id, score,"
                " duration_s, added_ok) VALUES (?, ?, ?, ?, ?, ?)",
                (pid, idx, vid, 0.5, 600, 0),
            )

        return pid

    return make
