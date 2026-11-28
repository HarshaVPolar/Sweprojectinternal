from collections.abc import Sequence
from dataclasses import dataclass

from ytmcp.models import Candidate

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
