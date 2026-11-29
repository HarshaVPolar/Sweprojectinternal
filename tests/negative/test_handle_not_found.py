"""Negative tests: unresolvable and malformed channel input (B27, FR-2.1)."""

import json
from collections.abc import Generator
from pathlib import Path

import pytest

from similar_helpers import SimilarEnv
from ytmcp.errors import InvalidId, NotFoundOrPrivate
from ytmcp.providers.transport import fixture_key

pytestmark = pytest.mark.negative


@pytest.fixture
def env(tmp_path: Path, tmp_fixture_dir: Path) -> Generator[SimilarEnv, None, None]:
    params = {"part": "id", "forHandle": "@nosuchchannel"}
    payload = {"method": "channels_list", "args": params, "response": {"items": []}}
    (tmp_fixture_dir / f"{fixture_key('channels_list', params)}.json").write_text(
        json.dumps(payload)
    )
    e = SimilarEnv(tmp_path, tmp_fixture_dir)
    try:
        yield e
    finally:
        e.close()


def test_unknown_handle_is_not_found_without_partial_list(env: SimilarEnv) -> None:
    with pytest.raises(NotFoundOrPrivate):
        env.service.similar_channels("@nosuchchannel", 10)
    # only the handle lookup was made: no search, no candidate fetch, nothing returned
    assert env.provider.calls == ["resolve_channel"]


@pytest.mark.parametrize(
    "bad",
    [
        "not a channel!!",
        "https://evil.example/@khanacademy",
        "https://www.youtube.com/channel/short",
        "https://www.youtube.com/playlist?list=PL123",
    ],
)
def test_malformed_channel_input_makes_no_provider_call(env: SimilarEnv, bad: str) -> None:
    with pytest.raises(InvalidId):
        env.service.similar_channels(bad, 10)
    assert env.provider.calls == []
    assert env.guard.units == []
