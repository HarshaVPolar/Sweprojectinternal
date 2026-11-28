import random
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ytmcp.domain.constraint_solver import solve
from ytmcp.models import Candidate, SolveResult, SolveSpec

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


def spec(
    target: int = 7200,
    tol: int = 5,
    max_item: int = 1200,
    cap: int = 3,
    unit: int = 10,
    top_n: int = 60,
) -> SolveSpec:
    return SolveSpec(
        target_s=target,
        tolerance_pct=tol,
        max_item_s=max_item,
        per_channel_cap=cap,
        dp_unit_s=unit,
        dp_top_n=top_n,
    )


def ids(result: SolveResult) -> list[str]:
    return [item.video_id for item in result.items]


# Test 1: empty
def test_empty() -> None:
    res = solve([], spec())
    assert res.items == []
    assert res.total_s == 0
    assert res.feasible is False
    assert res.shortfall_s == 6840
    assert res.message == "no video found under 20 min"


# Test 2: nothing_usable
def test_nothing_usable() -> None:
    candidates = [
        c("v0000000001", 1300, 0.5),
        c("v0000000002", 1500, 0.6),
        c("v0000000003", 7000, 0.7),
        c("v0000000004", 0, 0.8),
    ]
    res = solve(candidates, spec(max_item=1200))
    assert res.items == []
    assert res.total_s == 0
    assert res.feasible is False
    assert res.shortfall_s == 6840
    assert res.message == "no video found under 20 min"


# Test 3: single_equal_to_max
def test_single_equal_to_max() -> None:
    cand = c("v0000000001", 1200, 0.9)
    res = solve([cand], spec(target=1200, tol=0, max_item=1200))
    assert res.feasible is True
    assert res.total_s == 1200
    assert res.shortfall_s == 0
    assert res.message == "target met: total 20m"
    assert len(res.items) == 1
    assert res.items[0].video_id == "v0000000001"


# Test 4: exact_target_dp
def test_exact_target_dp() -> None:
    candidates = [c(f"v{i:010d}", 600, 0.5, channel_id=f"UC{chr(97 + i) * 22}") for i in range(12)]
    res = solve(candidates, spec(target=7200, tol=5, max_item=1200))
    assert len(res.items) == 12
    assert res.total_s == 7200
    assert res.feasible is True
    assert res.message == "target met: total 2h00m"


# Test 5: window_edges
def test_window_edges() -> None:
    sp = spec(target=1000, tol=5, max_item=2000)
    fillers = [c(f"f{i:010d}", 2000, 0.1, channel_id=f"UC{chr(97 + i) * 22}") for i in range(9)]
    target_vid = "t0000000000"

    # Case A: X = 1050
    cand_a = c(target_vid, 1050, 1.0, channel_id="UCz" + "z" * 21)
    res_a = solve(fillers + [cand_a], sp)
    assert res_a.feasible is True
    assert ids(res_a) == [target_vid]
    assert res_a.total_s == 1050
    assert res_a.message == "target met: total 17m"

    # Case B: X = 950
    cand_b = c(target_vid, 950, 1.0, channel_id="UCz" + "z" * 21)
    res_b = solve(fillers + [cand_b], sp)
    assert res_b.feasible is True
    assert ids(res_b) == [target_vid]
    assert res_b.total_s == 950
    assert res_b.message == "target met: total 15m"

    # Case C: X = 1051
    cand_c = c(target_vid, 1051, 1.0, channel_id="UCz" + "z" * 21)
    res_c = solve(fillers + [cand_c], sp)
    assert res_c.feasible is False
    assert res_c.items == []
    assert res_c.total_s == 0
    assert res_c.shortfall_s == 950
    assert res_c.message == "no video found under 33 min"

    # Case D: X = 949
    cand_d = c(target_vid, 949, 1.0, channel_id="UCz" + "z" * 21)
    res_d = solve(fillers + [cand_d], sp)
    assert res_d.feasible is False
    assert ids(res_d) == [target_vid]
    assert res_d.total_s == 949
    assert res_d.shortfall_s == 1
    assert res_d.message == "only 15m found under 33 min"


# Test 6: cap_repair_dp
def test_cap_repair_dp() -> None:
    sp = spec(target=3600, tol=5, max_item=1200, cap=3)
    ch_common = "UC" + "x" * 22
    a_relevances = [0.9, 0.8, 0.7, 0.6, 0.5]
    a_cands = [
        c(f"a000000000{i + 1}", 600, a_relevances[i], channel_id=ch_common) for i in range(5)
    ]
    o_cands = [
        c(f"o000000000{i + 1}", 600, 0.3, channel_id=f"UC{chr(97 + i) * 22}") for i in range(7)
    ]

    res = solve(a_cands + o_cands, sp)
    assert ids(res) == [
        "a0000000001",
        "a0000000002",
        "a0000000003",
        "o0000000001",
        "o0000000002",
        "o0000000003",
    ]
    assert res.total_s == 3600
    assert res.feasible is True
    assert res.message == "target met: total 1h00m"


# Test 7: cap_infeasible
def test_cap_infeasible() -> None:
    ch = "UC" + "k" * 22
    cands = [c(f"v000000000{i}", 600, 1.0 - 0.05 * i, channel_id=ch) for i in range(10)]
    res = solve(cands, spec(target=3600, tol=5, cap=3))
    assert ids(res) == ["v0000000000", "v0000000001", "v0000000002"]
    assert res.total_s == 1800
    assert res.feasible is False
    assert res.shortfall_s == 1620
    assert res.message == "only 30m found under 20 min"


# Test 8: shortfall_example
def test_shortfall_example() -> None:
    sp = spec(target=7200, tol=5, max_item=1200, cap=3)
    cands = [c(f"s000000000{i}", 600, 0.5, channel_id=f"UC{chr(97 + i) * 22}") for i in range(9)]
    cands.append(c("s0000000009", 480, 0.5, channel_id="UC" + "z" * 22))

    res = solve(cands, sp)
    assert len(res.items) == 10
    assert res.total_s == 5880
    assert res.feasible is False
    assert res.shortfall_s == 960
    assert res.message == "only 1h38m found under 20 min"


# Test 9: greedy_path
def test_greedy_path() -> None:
    relevances = [0.9, 0.8, 0.7, 0.6, 0.5]
    cands = [
        c(f"g000000000{i}", 1200, relevances[i], channel_id=f"UC{chr(97 + i) * 22}")
        for i in range(5)
    ]
    res = solve(cands, spec(target=3600, tol=5))
    assert ids(res) == ["g0000000000", "g0000000001", "g0000000002"]
    assert res.total_s == 3600
    assert res.message == "target met: total 1h00m"


# Test 10: greedy_vs_dp_threshold
def test_greedy_vs_dp_threshold() -> None:
    sp = spec(target=3400, tol=0, max_item=2000, cap=3)
    cand_a = c("a0000000000", 2000, 0.9, channel_id="UC" + "a" * 22)
    cand_b = c("b0000000000", 1700, 0.8, channel_id="UC" + "b" * 22)
    cand_c = c("c0000000000", 1700, 0.7, channel_id="UC" + "c" * 22)

    base = [cand_a, cand_b, cand_c]

    # Case 1: k = 6 (9 usable -> greedy)
    fillers_6 = [
        c(f"f000000000{i}", 2000, 0.1, channel_id=f"UC{chr(100 + i) * 22}") for i in range(6)
    ]
    res_1 = solve(base + fillers_6, sp)
    assert ids(res_1) == ["a0000000000"]
    assert res_1.total_s == 2000
    assert res_1.feasible is False
    assert res_1.shortfall_s == 1400
    assert res_1.message == "only 33m found under 33 min"

    # Case 2: k = 7 (10 usable -> DP)
    fillers_7 = [
        c(f"f000000000{i}", 2000, 0.1, channel_id=f"UC{chr(100 + i) * 22}") for i in range(7)
    ]
    res_2 = solve(base + fillers_7, sp)
    assert ids(res_2) == ["b0000000000", "c0000000000"]
    assert res_2.total_s == 3400
    assert res_2.feasible is True
    assert res_2.message == "target met: total 56m"


# Test 11: duplicates
def test_duplicates() -> None:
    dup_id = "d0000000000"
    cand_low = c(dup_id, 600, 0.4)
    cand_high = c(dup_id, 600, 0.9)
    other = c("o0000000000", 600, 0.5, channel_id="UC" + "b" * 22)

    res = solve([cand_low, cand_high, other], spec(target=1200, tol=5))
    assert ids(res).count(dup_id) == 1
    item = next(it for it in res.items if it.video_id == dup_id)
    assert item.relevance == 0.9
    assert len(set(ids(res))) == len(ids(res))


# Test 12: order_independent
def test_order_independent() -> None:
    channels = [f"UC{chr(97 + i) * 22}" for i in range(5)]
    candidates = [
        c(f"v{i:010d}", 300 + (i * 60) % 900, 0.1 * (i % 6), channel_id=channels[i % 5])
        for i in range(15)
    ]
    sp = spec(target=3600, tol=5)
    expected = solve(candidates, sp)

    rng = random.Random(3)
    for _ in range(20):
        shuffled = list(candidates)
        rng.shuffle(shuffled)
        assert solve(shuffled, sp) == expected


# Test 13: input_untouched
def test_input_untouched() -> None:
    candidates = [
        c(f"u{i:010d}", 600, 0.5, channel_id=f"UC{chr(97 + i % 3) * 22}") for i in range(8)
    ]
    copy_candidates = list(candidates)
    sp = spec(target=3600, tol=5)
    solve(candidates, sp)

    assert candidates == copy_candidates
    for orig, copy in zip(candidates, copy_candidates, strict=True):
        assert orig.model_dump() == copy.model_dump()


# Test 14: constraints_property
VALID_VIDS = [f"h{i:010d}" for i in range(30)]
VALID_CHANNELS = [f"UC{chr(97 + i) * 22}" for i in range(6)]


@settings(max_examples=200, deadline=None)
@given(
    candidates=st.lists(
        st.builds(
            c,
            video_id=st.sampled_from(VALID_VIDS),
            duration_s=st.integers(min_value=0, max_value=3000),
            relevance=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
            channel_id=st.sampled_from(VALID_CHANNELS),
        ),
        min_size=0,
        max_size=25,
    ),
    target_s=st.integers(min_value=300, max_value=14400),
    tolerance_pct=st.integers(min_value=0, max_value=20),
    max_item_s=st.integers(min_value=60, max_value=3000),
    per_channel_cap=st.integers(min_value=1, max_value=5),
    dp_top_n=st.integers(min_value=5, max_value=60),
)
def test_constraints_property(
    candidates: list[Candidate],
    target_s: int,
    tolerance_pct: int,
    max_item_s: int,
    per_channel_cap: int,
    dp_top_n: int,
) -> None:
    sp = SolveSpec(
        target_s=target_s,
        tolerance_pct=tolerance_pct,
        max_item_s=max_item_s,
        per_channel_cap=per_channel_cap,
        dp_unit_s=10,
        dp_top_n=dp_top_n,
    )

    res = solve(candidates, sp)

    lo = -((-target_s * (100 - tolerance_pct)) // 100)
    hi = (target_s * (100 + tolerance_pct)) // 100

    # 1. No returned item exceeds max_item_s
    for item in res.items:
        assert item.duration_s <= max_item_s

    # 2. Returned video IDs are unique
    item_vids = [item.video_id for item in res.items]
    assert len(set(item_vids)) == len(item_vids)

    # 3. No channel exceeds per_channel_cap
    ch_counts: dict[str, int] = {}
    for item in res.items:
        ch_counts[item.channel_id] = ch_counts.get(item.channel_id, 0) + 1
        assert ch_counts[item.channel_id] <= per_channel_cap

    # 4. total_s equals sum of returned item durations
    assert res.total_s == sum(item.duration_s for item in res.items)

    # 5. total_s <= hi
    assert res.total_s <= hi

    # 6. feasible equals non-empty selection AND lo <= total_s <= hi
    expected_feasible = (len(res.items) > 0) and (lo <= res.total_s <= hi)
    assert res.feasible == expected_feasible

    # 7 & 8. shortfall_s
    if res.feasible:
        assert res.shortfall_s == 0
        assert res.message.startswith("target met")
    else:
        assert res.shortfall_s == max(0, lo - res.total_s)

    # 10. Items sorted by (-relevance, video_id)
    expected_order = sorted(res.items, key=lambda x: (-x.relevance, x.video_id))
    assert res.items == expected_order

    # 11. Idempotence
    assert solve(candidates, sp) == res


# Test 15: performance
def test_performance() -> None:
    rng = random.Random(5)
    channels = [f"UC{chr(97 + i) * 22}" for i in range(12)]
    candidates = [
        c(
            f"p{i:010d}",
            rng.randint(120, 1200),
            rng.random(),
            channel_id=rng.choice(channels),
        )
        for i in range(60)
    ]
    sp = spec(target=7200)

    start = time.perf_counter()
    res = solve(candidates, sp)
    duration = time.perf_counter() - start

    assert duration < 1.0
    assert res.total_s > 0
