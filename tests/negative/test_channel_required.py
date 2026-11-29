"""Negative tests: no YouTube channel (B25, FR-5.13)."""

from collections.abc import Generator
from pathlib import Path

import pytest

from confirm_helpers import EIGHT, ConfirmEnv, FakeCtx, MakeRow, confirm
from ytmcp.errors import ChannelRequired, ProposalInvalid
from ytmcp.providers.fixture import FixtureYouTubeProvider

pytestmark = pytest.mark.negative


@pytest.fixture
def env(tmp_path: Path, tmp_fixture_dir: Path) -> Generator[ConfirmEnv, None, None]:
    e = ConfirmEnv(tmp_path, tmp_fixture_dir)
    try:
        yield e
    finally:
        e.close()


def test_no_channel_fails_without_retry(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service(channel_present=False)
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    with pytest.raises(ChannelRequired):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert env.state(pid) == "FAILED"
    assert env.provider is not None
    assert env.provider.created_playlists == []
    assert env.provider.added_items == []
    # FAILED is terminal: a second call is refused and nothing is retried.
    with pytest.raises(ProposalInvalid):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert env.provider.created_playlists == []


class SignupRequiredProvider(FixtureYouTubeProvider):
    """my_channel succeeds, but the insert reports youtubeSignupRequired."""

    def __init__(self, fixture_dir: Path) -> None:
        super().__init__(fixture_dir)
        self.create_attempts = 0

    def create_playlist(self, *args: object, **kwargs: object) -> str:
        self.create_attempts += 1
        raise ChannelRequired()


def test_signup_required_on_insert_is_not_retried(
    env: ConfirmEnv, make_proposal_row: MakeRow
) -> None:
    provider = SignupRequiredProvider(env.fixture_dir)
    svc = env.service(provider=provider)
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    with pytest.raises(ChannelRequired):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert provider.create_attempts == 1
    assert provider.added_items == []
    assert env.state(pid) == "FAILED"
