from collections.abc import Sequence
from dataclasses import dataclass

from ytmcp.models import Candidate, SolveResult, SolveSpec

GREEDY_THRESHOLD: int = 10


def _is_exact_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def window_seconds(target_s: int, tolerance_pct: int) -> tuple[int, int]:
    if not _is_exact_int(target_s) or target_s < 1:
        raise ValueError(f"target_s must be an integer >= 1, got {target_s!r}")
    if not _is_exact_int(tolerance_pct) or not (0 <= tolerance_pct <= 100):
        raise ValueError(
            f"tolerance_pct must be an integer between 0 and 100, got {tolerance_pct!r}"
        )
    lo = -((-target_s * (100 - tolerance_pct)) // 100)
    hi = (target_s * (100 + tolerance_pct)) // 100
    return lo, hi


def format_hm(seconds: int) -> str:
    if not _is_exact_int(seconds) or seconds < 0:
        raise ValueError(f"seconds must be a non-negative integer, got {seconds!r}")
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    if hours >= 1:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}m"


def to_units(duration_s: int, unit_s: int) -> int:
    if not _is_exact_int(duration_s) or duration_s < 0:
        raise ValueError(f"duration_s must be a non-negative integer, got {duration_s!r}")
    if not _is_exact_int(unit_s) or unit_s < 1:
        raise ValueError(f"unit_s must be an integer >= 1, got {unit_s!r}")
    return max(1, (2 * duration_s + unit_s) // (2 * unit_s))


def prepare_candidates(
    cands: Sequence[Candidate],
    max_item_s: int,
    top_n: int,
) -> tuple[list[Candidate], int]:
    if not _is_exact_int(max_item_s) or max_item_s < 1:
        raise ValueError(f"max_item_s must be an integer >= 1, got {max_item_s!r}")
    if not _is_exact_int(top_n) or top_n < 1:
        raise ValueError(f"top_n must be an integer >= 1, got {top_n!r}")

    filtered = [c for c in cands if 0 < c.duration_s <= max_item_s]

    best_by_id: dict[str, Candidate] = {}
    for c in filtered:
        existing = best_by_id.get(c.video_id)
        if existing is None:
            best_by_id[c.video_id] = c
        else:
            c_key = (-c.relevance, c.duration_s, c.channel_id)
            existing_key = (
                -existing.relevance,
                existing.duration_s,
                existing.channel_id,
            )
            if c_key < existing_key:
                best_by_id[c.video_id] = c

    usable_count = len(best_by_id)
    deduped = list(best_by_id.values())
    deduped.sort(key=lambda c: (-c.relevance, c.video_id))
    return deduped[:top_n], usable_count


@dataclass(frozen=True)
class Knapsack:
    values: list[float | None]
    take: list[bytearray]
    units: list[int]
    max_units: int


def knapsack(
    items: Sequence[Candidate],
    unit_s: int,
    max_units: int,
) -> Knapsack:
    if not _is_exact_int(unit_s) or unit_s < 1:
        raise ValueError(f"unit_s must be an integer >= 1, got {unit_s!r}")
    if not _is_exact_int(max_units) or max_units < 0:
        raise ValueError(f"max_units must be a non-negative integer, got {max_units!r}")

    units = [to_units(item.duration_s, unit_s) for item in items]
    values: list[float | None] = [0.0] + [None] * max_units
    take = [bytearray(max_units + 1) for _ in items]

    for i, item in enumerate(items):
        u = units[i]
        if u > max_units:
            continue
        for s in range(max_units, u - 1, -1):
            previous = values[s - u]
            if previous is not None:
                candidate_val = previous + item.relevance
                current_val = values[s]
                if current_val is None or candidate_val > current_val:
                    values[s] = candidate_val
                    take[i][s] = 1

    return Knapsack(values=values, take=take, units=units, max_units=max_units)


def reconstruct(table: Knapsack, s: int) -> list[int]:
    if not _is_exact_int(s) or s < 0 or s > table.max_units:
        raise ValueError(f"s must be between 0 and {table.max_units}, got {s!r}")
    if table.values[s] is None:
        raise ValueError(f"Capacity {s} is unreachable")

    selected: list[int] = []
    rem = s
    for i in range(len(table.take) - 1, -1, -1):
        if table.take[i][rem] == 1:
            selected.append(i)
            rem -= table.units[i]

    if rem != 0:
        raise ValueError(f"Reconstruction failed: remaining capacity is {rem}")

    selected.reverse()
    return selected


def greedy_select(
    pool: Sequence[Candidate],
    hi: int,
    cap: int,
) -> list[Candidate]:
    selected: list[Candidate] = []
    ch_counts: dict[str, int] = {}
    total = 0
    for cand in pool:
        if total + cand.duration_s <= hi and ch_counts.get(cand.channel_id, 0) < cap:
            selected.append(cand)
            ch_counts[cand.channel_id] = ch_counts.get(cand.channel_id, 0) + 1
            total += cand.duration_s
    return selected


def enforce_cap(
    chosen: Sequence[Candidate],
    pool: Sequence[Candidate],
    hi: int,
    cap: int,
) -> list[Candidate]:
    ch_counts: dict[str, int] = {}
    for c in chosen:
        ch_counts[c.channel_id] = ch_counts.get(c.channel_id, 0) + 1

    if not any(count > cap for count in ch_counts.values()):
        return list(chosen)

    dropped_ids: set[str] = set()
    for ch, count in ch_counts.items():
        if count > cap:
            ch_cands = [c for c in chosen if c.channel_id == ch]
            ch_cands.sort(key=lambda c: (-c.relevance, c.video_id))
            for c in ch_cands[cap:]:
                dropped_ids.add(c.video_id)

    retained = [c for c in chosen if c.video_id not in dropped_ids]
    total = sum(c.duration_s for c in retained)
    retained_counts: dict[str, int] = {}
    for c in retained:
        retained_counts[c.channel_id] = retained_counts.get(c.channel_id, 0) + 1
    selected_ids = {c.video_id for c in retained}

    result = list(retained)
    for cand in pool:
        if cand.video_id in selected_ids:
            continue
        if total + cand.duration_s <= hi and retained_counts.get(cand.channel_id, 0) < cap:
            result.append(cand)
            selected_ids.add(cand.video_id)
            retained_counts[cand.channel_id] = retained_counts.get(cand.channel_id, 0) + 1
            total += cand.duration_s

    return result


def _evaluate_dp_set(
    indices: list[int],
    pool: Sequence[Candidate],
    hi: int,
    cap: int,
) -> tuple[list[Candidate], int]:
    raw = [pool[i] for i in indices]
    repaired = enforce_cap(raw, pool, hi, cap)
    actual_total = sum(c.duration_s for c in repaired)
    return repaired, actual_total


def _find_best_feasible_dp(
    table: Knapsack,
    pool: Sequence[Candidate],
    ulo: int,
    uhi: int,
    lo: int,
    hi: int,
    target_s: int,
    cap: int,
) -> list[Candidate] | None:
    feasible_candidates: list[tuple[tuple[float, int, tuple[str, ...]], list[Candidate]]] = []
    for s in range(ulo, uhi + 1):
        if table.values[s] is not None:
            indices = reconstruct(table, s)
            repaired, actual_total = _evaluate_dp_set(indices, pool, hi, cap)
            if lo <= actual_total <= hi:
                key = (
                    -round(sum(c.relevance for c in repaired), 9),
                    abs(actual_total - target_s),
                    tuple(sorted(c.video_id for c in repaired)),
                )
                feasible_candidates.append((key, repaired))

    if not feasible_candidates:
        return None
    feasible_candidates.sort(key=lambda x: x[0])
    return feasible_candidates[0][1]


def _find_closest_shortfall(
    table: Knapsack,
    pool: Sequence[Candidate],
    uhi: int,
    hi: int,
    cap: int,
) -> list[Candidate]:
    candidates: list[tuple[tuple[int, float, tuple[str, ...]], list[Candidate]]] = []
    for s in range(1, uhi + 1):
        if table.values[s] is not None:
            indices = reconstruct(table, s)
            repaired, actual_total = _evaluate_dp_set(indices, pool, hi, cap)
            if repaired and actual_total <= hi:
                key = (
                    -actual_total,
                    -round(sum(c.relevance for c in repaired), 9),
                    tuple(sorted(c.video_id for c in repaired)),
                )
                candidates.append((key, repaired))

    greedy_cand = greedy_select(pool, hi, cap)
    greedy_total = sum(c.duration_s for c in greedy_cand)
    if greedy_cand and greedy_total <= hi:
        key = (
            -greedy_total,
            -round(sum(c.relevance for c in greedy_cand), 9),
            tuple(sorted(c.video_id for c in greedy_cand)),
        )
        candidates.append((key, greedy_cand))

    if not candidates:
        return []
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def solve(
    cands: Sequence[Candidate],
    spec: SolveSpec,
) -> SolveResult:
    lo, hi = window_seconds(spec.target_s, spec.tolerance_pct)
    pool, usable = prepare_candidates(cands, spec.max_item_s, spec.dp_top_n)
    n_min = spec.max_item_s // 60

    if usable == 0:
        return SolveResult(
            items=[],
            total_s=0,
            feasible=False,
            shortfall_s=lo,
            message=f"no video found under {n_min} min",
        )

    if usable < GREEDY_THRESHOLD:
        selected = greedy_select(pool, hi, spec.per_channel_cap)
    else:
        unit = spec.dp_unit_s
        uhi = hi // unit
        ulo = -(-lo // unit)
        table = knapsack(pool, unit, uhi)
        feasible = _find_best_feasible_dp(
            table, pool, ulo, uhi, lo, hi, spec.target_s, spec.per_channel_cap
        )
        if feasible is not None:
            selected = feasible
        else:
            selected = _find_closest_shortfall(table, pool, uhi, hi, spec.per_channel_cap)

    items = sorted(selected, key=lambda c: (-c.relevance, c.video_id))
    total = sum(item.duration_s for item in items)
    is_feasible = (len(items) > 0) and (lo <= total <= hi)
    shortfall = 0 if is_feasible else max(0, lo - total)

    if is_feasible:
        message = f"target met: total {format_hm(total)}"
    elif len(items) == 0:
        message = f"no video found under {n_min} min"
    else:
        message = f"only {format_hm(total)} found under {n_min} min"

    return SolveResult(
        items=items,
        total_s=total,
        feasible=is_feasible,
        shortfall_s=shortfall,
        message=message,
    )
