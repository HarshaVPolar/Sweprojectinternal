"""Negative test: a seed without tags (B26, FR-1.12)."""

from collections.abc import Generator
from pathlib import Path

import pytest

from similar_helpers import SimilarEnv, raw_video, write_videos

pytestmark = pytest.mark.negative

NOTICE = "Seed has no tags: tags ignored, weights renormalised."


@pytest.fixture
def env(tmp_path: Path, tmp_fixture_dir: Path) -> Generator[SimilarEnv, None, None]:
    e = SimilarEnv(tmp_path, tmp_fixture_dir)
    try:
        yield e
    finally:
        e.close()


def test_seed_without_tags_returns_results_and_notice(
    env: SimilarEnv, tmp_fixture_dir: Path
) -> None:
    write_videos(
        tmp_fixture_dir,
        [
            raw_video("seednotags1", "Linear algebra lecture", tags=[]),
            raw_video("cand0000001", "Linear algebra lecture one"),
            raw_video("cand0000002", "Linear algebra lecture two"),
        ],
    )
    result = env.service.similar_videos("seednotags1", 10)
    assert {v.id for v, _ in result.results} == {"cand0000001", "cand0000002"}
    assert NOTICE in result.notices
    for _, scored in result.results:
        assert scored.components["tag"] is None


def test_seed_with_tags_has_no_notice(env: SimilarEnv, tmp_fixture_dir: Path) -> None:
    write_videos(
        tmp_fixture_dir,
        [
            raw_video("seedtags001", "Linear algebra lecture"),
            raw_video("cand0000001", "Linear algebra lecture one"),
        ],
    )
    assert NOTICE not in env.service.similar_videos("seedtags001", 10).notices
