import dataclasses
import random

import pytest

from ytmcp.domain.constraint_solver import (
    GREEDY_THRESHOLD,
    Knapsack,
    format_hm,
    knapsack,
    prepare_candidates,
    reconstruct,
    to_units,
    window_seconds,
)
from ytmcp.models import Candidate

pytestmark = pytest.mark.unit

DEFAULT_CHANNEL_ID: str = "UC" + "a" * 22


def c(
    video_id: str,
    duration_s: int,
    relevance: float,
    channel_id: str = DEFAULT_CHANNEL_ID,
) -> Candidate:
    return Candidate(
        video_id=video_id,
        channel_id=channel_id,
        duration_s=duration_s,
        relevance=relevance,
    )


# Test Group 1: window_cases
@pytest.mark.parametrize(
    ("target_s", "tolerance_pct", "expected"),
    [
        (7200, 5, (6840, 7560)),
        (300, 5, (285, 315)),
        (3600, 0, (3600, 3600)),
        (1001, 5, (951, 1051)),
        (7200, 50, (3600, 10800)),
        (1, 0, (1, 1)),
    ],
)
def test_window_cases(target_s: int, tolerance_pct: int, expected: tuple[int, int]) -> None:
    assert window_seconds(target_s, tolerance_pct) == expected


# Test Group 2: window_invalid
@pytest.mark.parametrize(
    ("target_s", "tolerance_pct"),
    [
        (0, 5),
        (-5, 5),
        (3600, -1),
        (3600, 101),
        (True, 5),
        (False, 5),
        (3600.0, 5),
        (3600, True),
        (3600, False),
        (3600, 5.0),
    ],
)
def test_window_invalid(target_s: object, tolerance_pct: object) -> None:
    with pytest.raises(ValueError):
        window_seconds(target_s, tolerance_pct)  # type: ignore[arg-type]


# Test Group 3: format_hm_cases
@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (5880, "1h38m"),
        (3600, "1h00m"),
        (2280, "38m"),
        (59, "0m"),
        (0, "0m"),
        (7260, "2h01m"),
        (86399, "23h59m"),
        (90000, "25h00m"),
        (60, "1m"),
        (3659, "1h00m"),
    ],
)
def test_format_hm_cases(seconds: int, expected: str) -> None:
    assert format_hm(seconds) == expected


@pytest.mark.parametrize("invalid_seconds", [-1, -100, True, False, 12.5, "60"])
def test_format_hm_invalid(invalid_seconds: object) -> None:
    with pytest.raises(ValueError):
        format_hm(invalid_seconds)  # type: ignore[arg-type]


# Test Group 4: to_units_cases
@pytest.mark.parametrize(
    ("duration_s", "unit_s", "expected"),
    [
        (600, 10, 60),
        (604, 10, 60),
        (605, 10, 61),
        (5, 10, 1),
        (4, 10, 1),
        (0, 10, 1),
        (1, 1, 1),
        (95, 10, 10),
        (3600, 60, 60),
    ],
)
def test_to_units_cases(duration_s: int, unit_s: int, expected: int) -> None:
    assert to_units(duration_s, unit_s) == expected


@pytest.mark.parametrize(
    ("duration_s", "unit_s"),
    [
        (600, 0),
        (600, -1),
        (-1, 10),
        (True, 10),
        (False, 10),
        (600.0, 10),
        (600, True),
        (600, False),
        (600, 10.0),
    ],
)
def test_to_units_invalid(duration_s: object, unit_s: object) -> None:
    with pytest.raises(ValueError):
        to_units(duration_s, unit_s)  # type: ignore[arg-type]


# Test Group 5: prepare_filters_and_counts
def test_prepare_filters_and_counts() -> None:
    vid_a = "vid_item_0a"
    vid_zero = "vid_item_00"
    vid_long = "vid_item_lg"
    vid_b = "vid_item_0b"
    vid_c = "vid_item_0c"

    candidates = [
        c(vid_a, 600, 0.5),
        c(vid_zero, 0, 0.9),
        c(vid_long, 1300, 0.9),
        c(vid_b, 1200, 0.5),
        c(vid_c, 60, 0.7),
    ]

    kept, usable_count = prepare_candidates(candidates, max_item_s=1200, top_n=10)
    assert [x.video_id for x in kept] == [vid_c, vid_a, vid_b]
    assert usable_count == 3


# Test Group 6: prepare_top_n
def test_prepare_top_n() -> None:
    vids = [f"vid_top_n{i:02d}" for i in range(7)]
    relevances = [0.1, 0.3, 0.5, 0.7, 0.2, 0.9, 0.4]
    candidates = [c(vids[i], 300, relevances[i]) for i in range(7)]

    kept, usable_count = prepare_candidates(candidates, max_item_s=1000, top_n=3)
    assert len(kept) == 3
    assert usable_count == 7
    # 0.9 (vids[5]), 0.7 (vids[3]), 0.5 (vids[2])
    assert [x.video_id for x in kept] == [vids[5], vids[3], vids[2]]

    kept_all, count_all = prepare_candidates(candidates, max_item_s=1000, top_n=15)
    assert len(kept_all) == 7
    assert count_all == 7


# Test Group 7: prepare_duplicates
def test_prepare_duplicates() -> None:
    vid_x = "vid_item_0x"
    ch_a = "UC" + "a" * 22
    ch_b = "UC" + "b" * 22

    # Higher relevance wins
    c1 = c(vid_x, 300, 0.4, channel_id=ch_a)
    c2 = c(vid_x, 300, 0.8, channel_id=ch_a)
    kept, count = prepare_candidates([c1, c2], max_item_s=1000, top_n=10)
    assert kept == [c2]
    assert count == 1

    # Equal relevance: shorter duration wins
    c3 = c(vid_x, 300, 0.8, channel_id=ch_a)
    c4 = c(vid_x, 200, 0.8, channel_id=ch_a)
    kept2, count2 = prepare_candidates([c3, c4], max_item_s=1000, top_n=10)
    assert kept2 == [c4]
    assert count2 == 1

    # Equal relevance and duration: smaller channel_id wins
    c5 = c(vid_x, 200, 0.8, channel_id=ch_b)
    c6 = c(vid_x, 200, 0.8, channel_id=ch_a)
    kept3, count3 = prepare_candidates([c5, c6], max_item_s=1000, top_n=10)
    assert kept3 == [c6]
    assert count3 == 1


# Test Group 8: prepare_order_independent
def test_prepare_order_independent() -> None:
    ch_a = "UC" + "a" * 22
    ch_b = "UC" + "b" * 22
    candidates: list[Candidate] = [
        c("vid_item_01", 300, 0.5, ch_a),
        c("vid_item_01", 200, 0.5, ch_a),  # duplicate tie
        c("vid_item_02", 400, 0.8, ch_a),
        c("vid_item_03", 500, 0.2, ch_a),
        c("vid_item_04", 600, 0.7, ch_a),
        c("vid_item_05", 100, 0.9, ch_a),
        c("vid_item_06", 200, 0.7, ch_a),  # ties relevance with 04
        c("vid_item_07", 700, 0.1, ch_a),
        c("vid_item_08", 800, 0.6, ch_a),
        c("vid_item_09", 150, 0.3, ch_a),
        c("vid_item_10", 250, 0.8, ch_b),  # ties relevance with 02
        c("vid_item_10", 250, 0.8, ch_a),  # duplicate tie channel
    ]

    expected_kept, expected_count = prepare_candidates(candidates, max_item_s=1000, top_n=6)
    original_copy = list(candidates)

    rng = random.Random(1)
    for _ in range(20):
        shuffled = list(candidates)
        rng.shuffle(shuffled)
        kept, count = prepare_candidates(shuffled, max_item_s=1000, top_n=6)
        assert kept == expected_kept
        assert count == expected_count

    assert candidates == original_copy
    assert prepare_candidates([], max_item_s=1000, top_n=6) == ([], 0)

    for invalid in [0, -1, True, False, 1.5, "10"]:
        with pytest.raises(ValueError):
            prepare_candidates(candidates, max_item_s=invalid, top_n=10)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            prepare_candidates(candidates, max_item_s=1000, top_n=invalid)  # type: ignore[arg-type]


# Test Group 9: knapsack_example
def test_knapsack_example() -> None:
    i0 = c("video_item0", 20, 1.0)
    i1 = c("video_item1", 30, 1.5)
    i2 = c("video_item2", 40, 2.0)

    table = knapsack([i0, i1, i2], unit_s=10, max_units=7)

    assert table.values == [0.0, None, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]
    assert table.units == [2, 3, 4]

    assert reconstruct(table, 7) == [1, 2]
    assert reconstruct(table, 6) == [0, 2]
    assert reconstruct(table, 5) == [0, 1]
    assert reconstruct(table, 4) == [2]
    assert reconstruct(table, 0) == []

    for invalid_s in [1, 8, -1]:
        with pytest.raises(ValueError):
            reconstruct(table, invalid_s)


# Test Group 10: knapsack_ties
def test_knapsack_ties() -> None:
    item_a = c("video_itemA", 20, 1.0)
    item_b = c("video_itemB", 20, 1.0)

    table = knapsack([item_a, item_b], unit_s=10, max_units=4)

    assert reconstruct(table, 2) == [0]
    assert table.values[4] == 2.0
    assert reconstruct(table, 4) == [0, 1]


# Test Group 11: knapsack_skips_large_items
def test_knapsack_skips_large_items() -> None:
    large = c("video_large", 2000, 1.0)  # 200 units with unit_s=10
    small = c("video_small", 100, 0.5)  # 10 units with unit_s=10

    table = knapsack([large, small], unit_s=10, max_units=100)

    assert all(x == 0 for x in table.take[0])
    assert table.units == [200, 10]
    assert table.take[1][10] == 1
    assert table.values[10] == 0.5


# Test Group 12: knapsack_matches_brute_force
def test_knapsack_matches_brute_force() -> None:
    rng = random.Random(7)
    relevance_choices = [0.1, 0.25, 0.5, 0.75, 1.0]

    for trial in range(60):
        items: list[Candidate] = []
        for i in range(8):
            u = rng.randint(1, 6)
            rel = rng.choice(relevance_choices)
            items.append(c(f"vid_t{trial:03d}_{i:02d}", u * 10, rel))

        unit_s = 10
        max_units = 20
        table = knapsack(items, unit_s=unit_s, max_units=max_units)

        # Brute-force independent subset enumeration
        best_relevance: dict[int, float] = {0: 0.0}
        n = len(items)
        for mask in range(1, 1 << n):
            total_u = sum(table.units[bit] for bit in range(n) if (mask & (1 << bit)))
            if total_u <= max_units:
                total_rel = sum(items[bit].relevance for bit in range(n) if (mask & (1 << bit)))
                if total_u not in best_relevance or total_rel > best_relevance[total_u]:
                    best_relevance[total_u] = total_rel

        for s in range(max_units + 1):
            if s in best_relevance:
                assert table.values[s] is not None
                assert table.values[s] == pytest.approx(best_relevance[s], abs=1e-9)
                rec = reconstruct(table, s)
                assert sum(table.units[idx] for idx in rec) == s
                assert sum(items[idx].relevance for idx in rec) == pytest.approx(
                    table.values[s], abs=1e-9
                )
            else:
                assert table.values[s] is None


# Test Group 13: knapsack_validation
def test_knapsack_validation() -> None:
    for invalid in [-1, True, False, 1.5, "10"]:
        with pytest.raises(ValueError):
            knapsack([], unit_s=10, max_units=invalid)  # type: ignore[arg-type]

    for invalid in [0, -1, True, False, 1.5, "10"]:
        with pytest.raises(ValueError):
            knapsack([], unit_s=invalid, max_units=5)  # type: ignore[arg-type]

    table = knapsack([], unit_s=10, max_units=5)
    assert table.values == [0.0, None, None, None, None, None]
    assert len(table.values) == 6
    assert reconstruct(table, 0) == []

    for invalid_s in [True, False, 1.5, -1, 6, 2]:
        with pytest.raises(ValueError):
            reconstruct(table, invalid_s)  # type: ignore[arg-type]


# Test Group 14: immutability
def test_immutability() -> None:
    table = knapsack([], unit_s=10, max_units=5)
    assert dataclasses.is_dataclass(Knapsack)
    with pytest.raises(dataclasses.FrozenInstanceError):
        table.max_units = 10  # type: ignore[misc]

    assert GREEDY_THRESHOLD == 10
