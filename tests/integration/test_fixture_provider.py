from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ytmcp.errors import ChannelRequired, NotFoundOrPrivate, QuotaExhausted, UpstreamError
from ytmcp.models import Video
from ytmcp.providers.api_provider import CHANNEL_PARTS, VIDEO_PARTS, ApiBackedProvider
from ytmcp.providers.base import YouTubeProvider
from ytmcp.providers.fixture import (
    FixtureMissing,
    FixtureTransport,
    FixtureYouTubeProvider,
)
from ytmcp.providers.transport import ApiHttpError, fixture_key


@pytest.mark.integration
def test_transport_reads_file(tmp_fixture_dir: Path, write_fixture: Any) -> None:
    params = {"part": "snippet", "id": "abc"}
    response_data = {"items": [{"id": "abc"}]}
    write_fixture("videos_list", params, response_data)

    transport = FixtureTransport(tmp_fixture_dir)
    # Key order in params does not matter
    reversed_params = {"id": "abc", "part": "snippet"}
    result = transport.call("videos_list", reversed_params)
    assert result == response_data


@pytest.mark.integration
def test_transport_missing(tmp_fixture_dir: Path) -> None:
    transport = FixtureTransport(tmp_fixture_dir)
    params = {"part": "snippet", "id": "nonexistent"}
    expected_filename = fixture_key("videos_list", params) + ".json"

    with pytest.raises(FixtureMissing) as exc:
        transport.call("videos_list", params)
    assert expected_filename in str(exc.value)

    # Missing directory also raises FixtureMissing
    bad_transport = FixtureTransport(tmp_fixture_dir / "does_not_exist")
    with pytest.raises(FixtureMissing):
        bad_transport.call("videos_list", params)


@pytest.mark.integration
def test_transport_mismatch(tmp_fixture_dir: Path, write_fixture: Any) -> None:
    params = {"part": "snippet", "id": "test"}
    # File with right name but wrong method inside
    file_path = write_fixture("videos_list", params, {"items": []})
    file_path.write_text(
        '{"method": "wrong_method", "args": {"part": "snippet", "id": "test"}, "response": {}}',
        encoding="utf-8",
    )
    transport = FixtureTransport(tmp_fixture_dir)
    with pytest.raises(FixtureMissing):
        transport.call("videos_list", params)

    # File with right name but wrong args inside
    file_path.write_text(
        '{"method": "videos_list", "args": {"part": "other"}, "response": {}}',
        encoding="utf-8",
    )
    with pytest.raises(FixtureMissing):
        transport.call("videos_list", params)


@pytest.mark.integration
def test_transport_error_status(tmp_fixture_dir: Path, write_fixture: Any) -> None:
    params = {"part": "snippet", "id": "err"}
    err_body = {"error": {"message": "bad"}}
    write_fixture("videos_list", params, err_body, status=403)

    transport = FixtureTransport(tmp_fixture_dir)
    with pytest.raises(ApiHttpError) as exc403:
        transport.call("videos_list", params)
    assert exc403.value.status == 403
    assert exc403.value.body == err_body

    p500 = {"part": "snippet", "id": "err500"}
    write_fixture("videos_list", p500, {}, status=500)
    with pytest.raises(ApiHttpError) as exc500:
        transport.call("videos_list", p500)
    assert exc500.value.status == 500


@pytest.mark.integration
def test_transport_post(tmp_fixture_dir: Path) -> None:
    transport = FixtureTransport(tmp_fixture_dir)
    with pytest.raises(NotImplementedError):
        transport.post("playlists_insert", {}, {})


@pytest.mark.integration
def test_provider_reads_fixture(
    tmp_fixture_dir: Path, write_fixture: Any, make_video_item: Any
) -> None:
    v_item = make_video_item(video_id="vid00000001")
    write_fixture(
        "videos_list",
        {"part": VIDEO_PARTS, "id": "vid00000001"},
        {"items": [v_item]},
    )
    provider = FixtureYouTubeProvider(tmp_fixture_dir)
    videos = provider.get_videos(["vid00000001"])
    assert len(videos) == 1
    assert isinstance(videos[0], Video)
    assert videos[0].id == "vid00000001"


@pytest.mark.integration
def test_provider_translates_error_fixture(tmp_fixture_dir: Path, write_fixture: Any) -> None:
    err_body = {"error": {"errors": [{"reason": "quotaExceeded"}]}}
    write_fixture(
        "videos_list",
        {"part": VIDEO_PARTS, "id": "vid00000001"},
        err_body,
        status=403,
    )
    provider = FixtureYouTubeProvider(tmp_fixture_dir)
    with pytest.raises(QuotaExhausted):
        provider.get_videos(["vid00000001"])


@pytest.mark.integration
def test_write_simulation(tmp_fixture_dir: Path) -> None:
    provider = FixtureYouTubeProvider(tmp_fixture_dir)

    pl1 = provider.create_playlist("Title 1", "Desc 1", "private")
    pl2 = provider.create_playlist("Title 2", "Desc 2", "public")
    assert pl1 == "PLfixture0001"
    assert pl2 == "PLfixture0002"

    assert provider.created_playlists == [
        {
            "id": "PLfixture0001",
            "title": "Title 1",
            "description": "Desc 1",
            "visibility": "private",
        },
        {
            "id": "PLfixture0002",
            "title": "Title 2",
            "description": "Desc 2",
            "visibility": "public",
        },
    ]

    provider.add_playlist_item(pl1, "vid00000001")
    provider.add_playlist_item(pl1, "vid00000001")
    assert provider.added_items == [(pl1, "vid00000001"), (pl1, "vid00000001")]
    assert provider.add_attempts == 2


@pytest.mark.integration
def test_list_playlist_items_in_memory(tmp_fixture_dir: Path, write_fixture: Any) -> None:
    provider = FixtureYouTubeProvider(tmp_fixture_dir)
    pl = provider.create_playlist("List")
    provider.add_playlist_item(pl, "vid00000001")
    provider.add_playlist_item(pl, "vid00000002")
    provider.add_playlist_item(pl, "vid00000003")

    items = provider.list_playlist_items(pl)
    assert len(items) == 3
    for i, it in enumerate(items):
        assert it.position == i
        assert it.playlist_id == pl
        assert it.video_id == f"vid0000000{i + 1}"
        assert it.added_at == datetime(2026, 1, 1, 0, 0, i, tzinfo=UTC)

    # cap 2
    items_cap2 = provider.list_playlist_items(pl, cap=2)
    assert len(items_cap2) == 2

    # Other playlist reads fixture
    write_fixture(
        "playlist_items_list",
        {"part": "snippet,contentDetails", "playlistId": "PLother", "maxResults": 50},
        {
            "items": [
                {
                    "snippet": {
                        "playlistId": "PLother",
                        "position": 0,
                        "publishedAt": "2024-01-01T00:00:00Z",
                        "resourceId": {"videoId": "vidfixture1"},
                    }
                }
            ]
        },
    )
    other_items = provider.list_playlist_items("PLother")
    assert len(other_items) == 1
    assert other_items[0].video_id == "vidfixture1"


@pytest.mark.integration
def test_failure_injection(tmp_fixture_dir: Path) -> None:
    provider = FixtureYouTubeProvider(tmp_fixture_dir, fail_add_item_at=3)
    pl = provider.create_playlist("Fail Playlist")

    # Unknown playlist raises NotFoundOrPrivate and does NOT count as attempt
    with pytest.raises(NotFoundOrPrivate):
        provider.add_playlist_item("PLunknown", "v1")
    assert provider.add_attempts == 0

    provider.add_playlist_item(pl, "v1")
    assert provider.add_attempts == 1

    provider.add_playlist_item(pl, "v2")
    assert provider.add_attempts == 2

    # 3rd attempt raises UpstreamError and is not recorded
    with pytest.raises(UpstreamError):
        provider.add_playlist_item(pl, "v3")
    assert provider.add_attempts == 3
    assert len(provider.added_items) == 2

    # Custom fail_error
    p2 = FixtureYouTubeProvider(
        tmp_fixture_dir,
        fail_add_item_at=1,
        fail_error=QuotaExhausted,
    )
    pl2 = p2.create_playlist("Custom Error")
    with pytest.raises(QuotaExhausted):
        p2.add_playlist_item(pl2, "v1")


@pytest.mark.integration
def test_no_channel(tmp_fixture_dir: Path, write_fixture: Any, make_channel_item: Any) -> None:
    p_no_chan = FixtureYouTubeProvider(tmp_fixture_dir, channel_present=False)
    assert p_no_chan.my_channel() is None
    with pytest.raises(ChannelRequired):
        p_no_chan.create_playlist("Title")

    p_has_chan = FixtureYouTubeProvider(tmp_fixture_dir, channel_present=True)
    c_item = make_channel_item("UC" + "a" * 22)
    write_fixture(
        "channels_list",
        {"part": CHANNEL_PARTS, "mine": "true"},
        {"items": [c_item]},
    )
    channel = p_has_chan.my_channel()
    assert channel is not None
    assert channel.id == "UC" + "a" * 22


@pytest.mark.integration
def test_is_a_provider(tmp_fixture_dir: Path) -> None:
    provider = FixtureYouTubeProvider(tmp_fixture_dir)
    assert isinstance(provider, ApiBackedProvider)
    assert isinstance(provider, YouTubeProvider)


# --- Synthetic fallbacks (docs/design/provider.md section 8, B24) -----------------


def _video(vid: str, title: str, tags: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": vid,
        "snippet": {
            "publishedAt": "2024-05-01T10:00:00Z",
            "channelId": "UC" + "a" * 22,
            "title": title,
            "tags": tags or [],
            "liveBroadcastContent": "none",
        },
        "contentDetails": {"duration": "PT10M"},
        "status": {"privacyStatus": "public", "embeddable": True},
    }


def _channel(cid: str, title: str, description: str = "", keywords: str = "") -> dict[str, Any]:
    return {
        "id": cid,
        "snippet": {"title": title, "description": description},
        "brandingSettings": {"channel": {"keywords": keywords}},
    }


CH_A = "UC" + "A" * 22
CH_B = "UC" + "B" * 22


@pytest.fixture
def indexed_dir(tmp_fixture_dir: Path, write_fixture: Any) -> Path:
    write_fixture(
        "videos_list",
        {"part": "snippet", "id": "batch1"},
        {
            "items": [
                _video("vid00000001", "Linear algebra lecture", ["matrices"]),
                _video("vid00000002", "Cooking pasta"),
                _video("vid00000003", "Matrices explained", ["linear", "algebra"]),
                _video("vid00000004", "Algebra basics"),
            ]
        },
    )
    write_fixture(
        "videos_list",
        {"part": "snippet", "id": "broken"},
        {"items": [_video("vid0000000X", "Linear algebra from an error file")]},
        status=500,
    )
    write_fixture(
        "channels_list",
        {"part": "snippet", "id": "batch1"},
        {
            "items": [
                _channel(CH_A, "Maths hub", keywords="linear algebra"),
                _channel(CH_B, "Food hub", description="pasta recipes"),
            ]
        },
    )
    return tmp_fixture_dir


@pytest.mark.integration
def test_fallback_videos_by_id_preserves_order_and_omits_unknown(indexed_dir: Path) -> None:
    t = FixtureTransport(indexed_dir)
    res = t.call("videos_list", {"part": VIDEO_PARTS, "id": "vid00000003,unknown0001,vid00000001"})
    assert [it["id"] for it in res["items"]] == ["vid00000003", "vid00000001"]
    assert len(t.synthetic_calls) == 1
    assert t.synthetic_calls[0][0] == "videos_list"


@pytest.mark.integration
def test_fallback_indexes_only_successful_files(indexed_dir: Path) -> None:
    t = FixtureTransport(indexed_dir)
    res = t.call("videos_list", {"part": VIDEO_PARTS, "id": "vid0000000X"})
    assert res["items"] == []


@pytest.mark.integration
def test_fallback_channels_by_id(indexed_dir: Path) -> None:
    t = FixtureTransport(indexed_dir)
    res = t.call("channels_list", {"part": CHANNEL_PARTS, "id": f"{CH_B},{CH_A}"})
    assert [it["id"] for it in res["items"]] == [CH_B, CH_A]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("channels_list", {"part": CHANNEL_PARTS, "mine": "true"}),
        ("channels_list", {"part": "id", "forHandle": "@maths"}),
        ("channels_list", {"part": "id", "forUsername": "maths"}),
        ("videos_list", {"part": VIDEO_PARTS, "myRating": "like", "id": "vid00000001"}),
    ],
)
def test_no_fallback_for_user_or_handle_requests(
    indexed_dir: Path, method: str, params: dict[str, Any]
) -> None:
    t = FixtureTransport(indexed_dir)
    with pytest.raises(FixtureMissing):
        t.call(method, params)
    assert t.synthetic_calls == []


@pytest.mark.integration
def test_exact_file_wins_and_is_not_recorded(indexed_dir: Path, write_fixture: Any) -> None:
    params = {"part": VIDEO_PARTS, "id": "vid00000001"}
    write_fixture("videos_list", params, {"items": [_video("vid00000001", "Exact copy")]})
    t = FixtureTransport(indexed_dir)
    res = t.call("videos_list", params)
    assert res["items"][0]["snippet"]["title"] == "Exact copy"
    assert t.synthetic_calls == []


@pytest.mark.integration
def test_index_is_built_once(indexed_dir: Path, write_fixture: Any) -> None:
    t = FixtureTransport(indexed_dir)
    t.call("videos_list", {"part": VIDEO_PARTS, "id": "vid00000001"})
    write_fixture(
        "videos_list", {"part": "snippet", "id": "late"}, {"items": [_video("vid00000009", "x")]}
    )
    res = t.call("videos_list", {"part": VIDEO_PARTS, "id": "vid00000009"})
    assert res["items"] == []


@pytest.mark.integration
def test_fallback_search_videos_scores_title_and_tags(indexed_dir: Path) -> None:
    t = FixtureTransport(indexed_dir)
    params = {"part": "snippet", "q": "linear algebra", "type": "video", "maxResults": 50}
    res = t.call("search_list", params)
    ids = [it["id"]["videoId"] for it in res["items"]]
    # 001 and 003 match both tokens; tie broken by id; 004 matches one token.
    assert ids == ["vid00000001", "vid00000003", "vid00000004"]
    assert all(it["id"]["kind"] == "youtube#video" for it in res["items"])
    assert "nextPageToken" not in res
    assert t.synthetic_calls == [("search_list", params)]


@pytest.mark.integration
def test_fallback_search_respects_max_results(indexed_dir: Path) -> None:
    t = FixtureTransport(indexed_dir)
    res = t.call(
        "search_list", {"part": "snippet", "q": "linear algebra", "type": "video", "maxResults": 2}
    )
    assert [it["id"]["videoId"] for it in res["items"]] == ["vid00000001", "vid00000003"]


@pytest.mark.integration
def test_fallback_search_channels(indexed_dir: Path) -> None:
    t = FixtureTransport(indexed_dir)
    res = t.call(
        "search_list", {"part": "snippet", "q": "pasta", "type": "channel", "maxResults": 5}
    )
    assert res["items"] == [{"id": {"kind": "youtube#channel", "channelId": CH_B}}]


@pytest.mark.integration
def test_fallback_can_be_disabled(indexed_dir: Path) -> None:
    t = FixtureTransport(indexed_dir, synthetic_fallback=False)
    with pytest.raises(FixtureMissing):
        t.call("videos_list", {"part": VIDEO_PARTS, "id": "vid00000001"})


@pytest.mark.integration
def test_provider_get_videos_uses_fallback(indexed_dir: Path) -> None:
    provider = FixtureYouTubeProvider(indexed_dir)
    videos = provider.get_videos(["vid00000004", "vid00000001"])
    assert [v.id for v in videos] == ["vid00000004", "vid00000001"]


@pytest.mark.integration
def test_fallback_prefers_full_items_over_bare_ids(
    tmp_fixture_dir: Path, write_fixture: Any
) -> None:
    # File names sort the bare part=id lookup first; it must not hide the full channel.
    write_fixture("channels_list", {"part": "id", "forHandle": "@maths"}, {"items": [{"id": CH_A}]})
    write_fixture(
        "channels_list", {"part": "snippet", "id": "full"}, {"items": [_channel(CH_A, "Maths hub")]}
    )
    t = FixtureTransport(tmp_fixture_dir)
    res = t.call("channels_list", {"part": CHANNEL_PARTS, "id": CH_A})
    assert res["items"][0]["snippet"]["title"] == "Maths hub"
