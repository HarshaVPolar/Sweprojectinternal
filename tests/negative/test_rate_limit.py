from datetime import UTC, datetime

import pytest

from ytmcp.errors import ErrorCode, RateLimited
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.rate_limiter import RateLimiter

pytestmark = pytest.mark.negative


def test_error_shape() -> None:
    clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    limiter = RateLimiter(clock=clock, per_minute=30)

    for _ in range(30):
        limiter.acquire()

    with pytest.raises(RateLimited) as exc_info:
        limiter.acquire()

    err = exc_info.value
    assert err.code == ErrorCode.RATE_LIMITED
    assert err.retryable is True
    assert err.to_dict()["code"] == "RATE_LIMITED"
    assert "30 calls per minute" in str(err)


def test_recovers() -> None:
    clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    limiter = RateLimiter(clock=clock, per_minute=30)

    for _ in range(30):
        limiter.acquire()

    with pytest.raises(RateLimited):
        limiter.acquire()

    clock.advance(2)
    limiter.acquire()
