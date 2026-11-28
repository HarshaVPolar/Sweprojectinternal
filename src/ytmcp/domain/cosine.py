import math
from collections.abc import Mapping


def cosine(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    if not a or not b:
        return 0.0

    smaller, larger = (a, b) if len(a) <= len(b) else (b, a)
    dot = sum(val * larger.get(key, 0.0) for key, val in smaller.items())
    return min(1.0, dot)


def jaccard(a: set[str], b: set[str]) -> float | None:
    if not a and not b:
        return None
    return len(a & b) / len(a | b)


def proximity(x: float, y: float, factor: float) -> float | None:
    if factor <= 1.0:
        raise ValueError(f"factor must be greater than 1, got {factor}")
    if x <= 0.0 or y <= 0.0:
        return None
    ratio = math.log(max(x, y) / min(x, y)) / math.log(factor)
    return 1.0 - min(1.0, ratio)
