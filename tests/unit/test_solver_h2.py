"""Solver cases found by mutation testing (H2, issue #20; SRS FR-5.5, FR-5.6).

Each test pins behaviour that a surviving mutant changed without any existing test noticing:
input boundaries, per-channel cap counting, cap repair, and which set wins inside and outside the
target window.
"""

import pytest

from ytmcp.domain.constraint_solver import (
    GREEDY_THRESHOLD,
    enforce_cap,
    greedy_select,
    knapsack,
    prepare_candidates,
    solve,
    window_seconds,
)
from ytmcp.models import Candidate, SolveSpec

pytestmark = pytest.mark.unit


def ch(letter: str) -> str:
    return "UC" + letter * 22


def c(video_id: str, duration_s: int, relevance: float, channel: str = "a") -> Candidate:
    return Candidate(
        video_id=video_id.ljust(11, "_"),
        channel_id=ch(channel),
        duration_s=duration_s,
        relevance=relevance,
    )


def ids(items: list[Candidate]) -> list[str]:
    return [i.video_id.rstrip("_") for i in items]


# --- input boundaries: the smallest valid values are accepted ---------------------------


def test_full_tolerance_is_accepted() -> None:
    assert window_seconds(1000, 100) == (0, 2000)


def test_prepare_accepts_one_second_videos_and_top_one() -> None:
    pool, usable = prepare_candidates([c("one", 1, 0.5), c("two", 1, 0.9)], 1, 1)
    assert ids(pool) == ["two"]
    assert usable == 2


def test_knapsack_accepts_unit_one_and_zero_capacity() -> None:
    table = knapsack([c("x", 5, 0.5)], 1, 0)
    assert table.values == [0.0]
    assert [len(row) for row in table.take] == [1]


def test_knapsack_takes_an_item_that_fills_capacity_exactly() -> None:
    table = knapsack([c("x", 10, 0.5)], 10, 1)
    assert table.values == [0.0, 0.5]


# --- per-channel cap counting -------------------------------------------------------------


@pytest.mark.parametrize("cap", [1, 2])
def test_greedy_takes_exactly_cap_videos_per_channel(cap: int) -> None:
    pool = [c("v1", 10, 0.9), c("v2", 10, 0.8), c("v3", 10, 0.7)]
    assert ids(greedy_select(pool, 1000, cap)) == ["v1", "v2", "v3"][:cap]


def test_cap_repair_leaves_a_set_at_the_cap_unchanged() -> None:
    chosen = [c("a1", 10, 0.9), c("a2", 10, 0.8)]
    pool = [*chosen, c("b1", 10, 0.7, "b")]
    assert ids(enforce_cap(chosen, pool, 1000, 2)) == ["a1", "a2"]


def test_cap_repair_drops_the_excess_and_refills_within_the_limit() -> None:
    chosen = [c("a1", 30, 0.9), c("a2", 30, 0.8)]
    pool = [
        *chosen,
        c("b1", 40, 0.7, "b"),
        c("b2", 20, 0.6, "b"),
        c("c1", 30, 0.5, "c"),  # brings the total to exactly the limit
        c("d1", 10, 0.4, "d"),  # would pass it
    ]
    # a2 is dropped (cap 1); a2 cannot come back; b2 is over the cap; c1 fits exactly.
    assert ids(enforce_cap(chosen, pool, 100, 1)) == ["a1", "b1", "c1"]


def test_cap_repair_counts_refills_per_channel() -> None:
    chosen = [c("a1", 30, 0.9), c("a2", 30, 0.8), c("a3", 30, 0.7), c("d1", 10, 0.65, "d")]
    pool = [
        *chosen,
        c("d2", 10, 0.6, "d"),  # d has one retained video, so one more fits the cap of 2
        c("b1", 20, 0.5, "b"),
        c("b2", 20, 0.4, "b"),
        c("b3", 20, 0.3, "b"),  # third b: over the cap
        c("e1", 80, 0.2, "e"),  # fits exactly once b3 is refused
    ]
    result = enforce_cap(chosen, pool, 200, 2)
    assert ids(result) == ["a1", "a2", "d1", "d2", "b1", "b2", "e1"]
    assert sum(i.duration_s for i in result) == 200


# --- which set wins -----------------------------------------------------------------------


def spec(target_s: int, tolerance_pct: int = 5, max_item_s: int = 1200) -> SolveSpec:
    return SolveSpec(
        target_s=target_s,
        tolerance_pct=tolerance_pct,
        max_item_s=max_item_s,
        per_channel_cap=3,
        dp_unit_s=10,
        dp_top_n=60,
    )


def test_inside_the_window_relevance_beats_length() -> None:
    # Window 950..1050. Two long videos fill it best (1040 s) but are less relevant than the
    # five short ones (1000 s). FR-5.5: highest relevance inside the window.
    filler = [c(f"z{i}", 1200, 0.01, chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    short = [c(f"s{i}", 200, 0.5, chr(ord("a") + i)) for i in range(5)]
    long = [c("l1", 520, 0.3, "x"), c("l2", 520, 0.3, "y")]
    result = solve([*filler, *short, *long], spec(1000))
    assert result.feasible
    assert sorted(ids(result.items)) == [f"s{i}" for i in range(5)]
    assert result.total_s == 1000


def test_inside_the_window_small_relevance_differences_count() -> None:
    # Both sets fit the window; they differ in relevance by 0.2, less than one whole unit.
    filler = [c(f"z{i}", 1200, 0.01, chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    pair_low = [c("p1", 500, 0.4, "a"), c("p2", 500, 0.4, "b")]
    pair_high = [c("q1", 490, 0.5, "c"), c("q2", 490, 0.5, "d")]
    result = solve([*filler, *pair_low, *pair_high], spec(1000))
    assert result.feasible
    assert sorted(ids(result.items)) == ["q1", "q2"]


def test_the_best_set_at_the_top_of_the_window_is_found() -> None:
    # Window 950..1050 (units 95..105). The most relevant set fills it exactly (1050 s),
    # with durations that convert to whole 10 s units, so the DP can reach it.
    filler = [c(f"z{i}", 1200, 0.01, chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    top = [c("t1", 530, 0.5, "a"), c("t2", 520, 0.5, "b")]  # 53 + 52 units = 105
    mid = [c("m1", 500, 0.3, "c"), c("m2", 500, 0.3, "d")]
    result = solve([*filler, *top, *mid], spec(1000))
    assert result.feasible
    assert sorted(ids(result.items)) == ["t1", "t2"]
    assert result.total_s == 1050


def test_below_the_window_the_longest_set_wins() -> None:
    # Window 3800..4200 is out of reach: all usable videos together last 2300 s. The DP path
    # (10 or more usable videos) must return the longest set under the limit: all of them.
    short = [c(f"s{i}", 60, 0.01 * (i + 1), chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    pool = [*short, c("big", 1100, 0.2, "a"), c("mid", 600, 0.9, "b")]
    result = solve(pool, spec(4000))
    assert not result.feasible
    assert sorted(ids(result.items)) == sorted(ids(pool))
    assert result.total_s == 2300
    assert result.shortfall_s == 3800 - 2300


def test_below_the_window_dp_beats_a_shorter_greedy_set() -> None:
    # No subset lands in 950..1050. Greedy (by relevance) takes the 600 s video first and then
    # cannot add the 700 s one; the closest set under the limit is the 700 s video alone.
    filler = [c(f"z{i}", 1100, 0.01, chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    result = solve([*filler, c("six", 600, 0.9, "a"), c("seven", 700, 0.2, "b")], spec(1000))
    assert not result.feasible
    assert ids(result.items) == ["seven"]
    assert result.shortfall_s == 950 - 700


def test_greedy_rescues_a_set_the_unit_rounding_hides_from_the_dp() -> None:
    # 525 s rounds up to 53 units, so two of them (106 units) exceed the window top (105) and
    # the DP cannot represent the pair. Greedy, in exact seconds, finds it: 1050 s, in range.
    filler = [c(f"z{i}", 1100, 0.01, chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    result = solve([*filler, c("r1", 525, 0.5, "a"), c("r2", 525, 0.5, "b")], spec(1000))
    assert result.feasible
    assert sorted(ids(result.items)) == ["r1", "r2"]
    assert result.total_s == 1050


def test_a_set_at_exactly_the_window_floor_is_feasible() -> None:
    # Window 950..1050. The most relevant set lasts exactly 950 s; a less relevant one lasts
    # 1000 s. The floor is inside the window, so relevance decides.
    filler = [c(f"z{i}", 1200, 0.01, chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    floor = [c("f1", 450, 0.5, "a"), c("f2", 500, 0.5, "b")]  # 950 s, relevance 1.0
    other = [c("o1", 500, 0.3, "c"), c("o2", 500, 0.3, "d")]  # 1000 s, relevance 0.6
    result = solve([*filler, *floor, *other], spec(1000))
    assert result.feasible
    assert sorted(ids(result.items)) == ["f1", "f2"]
    assert result.total_s == 950


def test_equal_relevance_prefers_the_total_closest_to_the_target() -> None:
    # Window 950..1050, target 1000. 960 s, 980 s and 1000 s pairs all have relevance 0.8.
    filler = [c(f"z{i}", 1200, 0.01, chr(ord("f") + i)) for i in range(GREEDY_THRESHOLD)]
    pool = [c("a1", 480, 0.4, "a"), c("a2", 480, 0.4, "b")]
    pool += [c("b1", 500, 0.4, "c"), c("b2", 500, 0.4, "d")]
    result = solve([*filler, *pool], spec(1000))
    assert result.feasible
    assert result.total_s == 1000
    assert sorted(ids(result.items)) == ["b1", "b2"]
