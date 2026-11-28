import math
import threading
from dataclasses import dataclass
from datetime import datetime

from ytmcp.errors import RateLimited
from ytmcp.infra.clock import Clock


@dataclass
class _Bucket:
    tokens: float
    last: datetime


class RateLimiter:
    def __init__(self, clock: Clock, per_minute: int) -> None:
        if per_minute < 1:
            raise ValueError(f"per_minute must be at least 1, got {per_minute}")
        self._clock: Clock = clock
        self._per_minute: int = per_minute
        self._capacity: float = float(per_minute)
        self._rate: float = per_minute / 60.0
        self._buckets: dict[str, _Bucket] = {}
        self._lock: threading.Lock = threading.Lock()

    def acquire(self, client_id: str = "default") -> None:
        now = self._clock.now()
        with self._lock:
            if client_id not in self._buckets:
                self._buckets[client_id] = _Bucket(tokens=self._capacity, last=now)

            bucket = self._buckets[client_id]
            elapsed = max(0.0, (now - bucket.last).total_seconds())
            bucket.tokens = min(self._capacity, bucket.tokens + elapsed * self._rate)
            bucket.last = now

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return

            wait = math.ceil((1.0 - bucket.tokens) / self._rate)
            raise RateLimited(
                f"Rate limit of {self._per_minute} calls per minute reached; retry in {wait} s."
            )
