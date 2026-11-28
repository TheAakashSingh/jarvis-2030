import pytest

from jarvis_core import ratelimit
from jarvis_core.ratelimit import SlidingWindowLimiter


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_limiter_allows_up_to_limit_then_rejects_with_retry_after():
    clock = Clock()
    limiter = SlidingWindowLimiter(2, 10, clock)
    assert limiter.hit("a").allowed
    clock.now += 1
    assert limiter.hit("a").allowed
    rejected = limiter.hit("a")
    assert not rejected.allowed
    assert rejected.first_rejection
    assert 1 <= rejected.retry_after_seconds <= 10
    again = limiter.hit("a")
    assert not again.allowed
    assert not again.first_rejection


def test_limiter_window_slides_and_keys_are_independent():
    clock = Clock()
    limiter = SlidingWindowLimiter(1, 10, clock)
    assert limiter.hit("a").allowed
    assert limiter.hit("b").allowed
    assert not limiter.hit("a").allowed
    clock.now += 10
    assert limiter.hit("a").allowed
    # A new lockout after recovery is reported as a first rejection again.
    assert limiter.hit("a").first_rejection


def test_peek_does_not_consume_budget():
    limiter = SlidingWindowLimiter(1, 10, Clock())
    assert limiter.peek("a").allowed
    assert limiter.peek("a").allowed
    assert limiter.hit("a").allowed
    assert not limiter.peek("a").allowed


def test_invalid_configuration_is_rejected():
    with pytest.raises(ValueError):
        SlidingWindowLimiter(0, 10)
    with pytest.raises(ValueError):
        SlidingWindowLimiter(1, 0)


def test_tracked_keys_are_bounded(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_TRACKED_KEYS", 10)
    clock = Clock()
    limiter = SlidingWindowLimiter(5, 100, clock)
    for index in range(50):
        assert limiter.hit(f"client-{index}").allowed
    assert len(limiter._events) <= 10
    # Expired keys are reclaimed rather than evicting live ones.
    clock.now += 1000
    limiter.hit("fresh")
    assert len(limiter._events) <= 2
