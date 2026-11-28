import threading
from datetime import UTC, datetime

import pytest

from ytmcp.errors import RateLimited
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.rate_limiter import RateLimiter

pytestmark = pytest.mark.unit


def make(per_minute: int = 30) -> tuple[RateLimiter, FakeClock]:
    clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    limiter = RateLimiter(clock=clock, per_minute=per_minute)
    return limiter, clock


def test_burst() -> None:
    limiter, _ = make(per_minute=30)
    for _ in range(30):
        limiter.acquire()

    with pytest.raises(RateLimited) as exc_info:
        limiter.acquire()
    assert "retry in 2 s" in str(exc_info.value)


def test_refill() -> None:
    limiter, clock = make(per_minute=30)
    for _ in range(30):
        limiter.acquire()

    with pytest.raises(RateLimited):
        limiter.acquire()

    clock.advance(2)
    limiter.acquire()

    with pytest.raises(RateLimited):
        limiter.acquire()

    # Fresh burst to test 1-second refill leaving half a token
    limiter2, clock2 = make(per_minute=30)
    for _ in range(30):
        limiter2.acquire()

    clock2.advance(1)
    with pytest.raises(RateLimited) as exc_info:
        limiter2.acquire()
    assert "retry in 1 s" in str(exc_info.value)


def test_full_refill_capped() -> None:
    limiter, clock = make(per_minute=30)
    for _ in range(30):
        limiter.acquire()

    clock.advance(600)
    for _ in range(30):
        limiter.acquire()

    with pytest.raises(RateLimited):
        limiter.acquire()


def test_clients_independent() -> None:
    limiter, _ = make(per_minute=30)
    for _ in range(30):
        limiter.acquire("a")

    with pytest.raises(RateLimited):
        limiter.acquire("a")

    for _ in range(30):
        limiter.acquire("b")

    with pytest.raises(RateLimited):
        limiter.acquire("b")

    for _ in range(30):
        limiter.acquire()

    with pytest.raises(RateLimited):
        limiter.acquire("default")


def test_invalid_per_minute() -> None:
    clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    with pytest.raises(ValueError):
        RateLimiter(clock=clock, per_minute=0)
    with pytest.raises(ValueError):
        RateLimiter(clock=clock, per_minute=-3)


def test_backwards_clock() -> None:
    limiter, clock = make(per_minute=30)
    for _ in range(30):
        limiter.acquire()

    with pytest.raises(RateLimited):
        limiter.acquire()

    clock.set(datetime(2026, 1, 15, 11, 0, tzinfo=UTC))
    with pytest.raises(RateLimited):
        limiter.acquire()

    # Moving forward back to original or advancing less than 2s still fails
    clock.advance(1)
    with pytest.raises(RateLimited):
        limiter.acquire()


def test_threads() -> None:
    limiter, _ = make(per_minute=30)
    barrier = threading.Barrier(5)
    successes = 0
    failures = 0
    lock = threading.Lock()

    def worker() -> None:
        nonlocal successes, failures
        barrier.wait()
        for _ in range(10):
            try:
                limiter.acquire()
                with lock:
                    successes += 1
            except RateLimited:
                with lock:
                    failures += 1

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert successes == 30
    assert failures == 20
