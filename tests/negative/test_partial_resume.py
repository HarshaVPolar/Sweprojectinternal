"""Negative tests: partial creation and resume (B25, FR-5.10, FR-5.11, FR-5.14)."""

from collections.abc import Generator
from pathlib import Path

import pytest

from confirm_helpers import EIGHT, ConfirmEnv, FakeCtx, MakeRow, confirm
from ytmcp.errors import ProposalInvalid, QuotaExhausted, UpstreamError
from ytmcp.models import ProposalState
from ytmcp.providers.fixture import FixtureYouTubeProvider

pytestmark = pytest.mark.negative


@pytest.fixture
def env(tmp_path: Path, tmp_fixture_dir: Path) -> Generator[ConfirmEnv, None, None]:
    e = ConfirmEnv(tmp_path, tmp_fixture_dir)
    try:
        yield e
    finally:
        e.close()


def _added_ok(env: ConfirmEnv, pid: str) -> list[int]:
    rows = env.conn.execute(
        "SELECT pos FROM proposal_item WHERE proposal_id = ? AND added_ok = 1 ORDER BY pos", (pid,)
    ).fetchall()
    return [r[0] for r in rows]


def test_failure_on_fifth_insert_then_resume(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service(fail_add_item_at=5)
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    ctx = FakeCtx(["accept", "accept"])

    first = confirm(svc, pid, ctx)
    assert first.state is ProposalState.PARTIALLY_CREATED
    assert first.items_added == 4
    assert first.items_missing == 4
    assert first.playlist_id is not None
    assert first.notices, "partial progress must be reported"
    assert env.state(pid) == "PARTIALLY_CREATED"
    assert _added_ok(env, pid) == [1, 2, 3, 4]

    second = confirm(svc, pid, ctx)
    assert len(ctx.messages) == 2, "resume must ask for a new approval"
    assert second.state is ProposalState.CREATED
    assert second.playlist_id == first.playlist_id
    assert second.items_missing == 0
    assert env.provider is not None
    added = [v for _, v in env.provider.added_items]
    assert added == EIGHT
    assert len(set(added)) == 8
    assert len(env.provider.created_playlists) == 1
    assert env.state(pid) == "CREATED"
    assert "resume" in env.events(pid)


def test_resume_declined_adds_nothing(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service(fail_add_item_at=5)
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    confirm(svc, pid, FakeCtx(["accept"]))
    assert env.provider is not None
    before = list(env.provider.added_items)
    with pytest.raises(ProposalInvalid):
        confirm(svc, pid, FakeCtx(["decline"]))
    assert env.provider.added_items == before


class LostResponseProvider(FixtureYouTubeProvider):
    """The 5th insert succeeds on YouTube but its response is lost."""

    def add_playlist_item(self, playlist_id: str, video_id: str) -> None:
        super().add_playlist_item(playlist_id, video_id)
        if self.add_attempts == 5:
            raise UpstreamError()


def test_resume_after_lost_response_has_no_duplicate(
    env: ConfirmEnv, make_proposal_row: MakeRow
) -> None:
    provider = LostResponseProvider(env.fixture_dir)
    svc = env.service(provider=provider)
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    first = confirm(svc, pid, FakeCtx(["accept"]))
    assert first.state is ProposalState.PARTIALLY_CREATED
    second = confirm(svc, pid, FakeCtx(["accept"]))
    assert second.state is ProposalState.CREATED
    added = [v for _, v in provider.added_items]
    assert sorted(added) == sorted(EIGHT)
    assert len(added) == 8, "the item whose response was lost must not be added twice"


def test_quota_exhausted_marks_the_day(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service(fail_add_item_at=5, fail_error=QuotaExhausted)
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    result = confirm(svc, pid, FakeCtx(["accept"]))
    assert result.state is ProposalState.PARTIALLY_CREATED
    assert result.items_added == 4
    assert env.guard is not None
    assert env.guard.status().exhausted is True


def test_failure_before_playlist_exists_is_failed(
    env: ConfirmEnv, make_proposal_row: MakeRow
) -> None:
    class BrokenCreate(FixtureYouTubeProvider):
        def create_playlist(self, *args: object, **kwargs: object) -> str:
            raise UpstreamError()

    svc = env.service(provider=BrokenCreate(env.fixture_dir))
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    with pytest.raises(UpstreamError):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert env.state(pid) == "FAILED"
    assert "fail" in env.events(pid)
