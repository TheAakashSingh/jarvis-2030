"""Small in-process sliding-window rate limiter.

State is per process. That is adequate for the single-node local deployment and
is documented as a limitation in docs/SECURITY.md; a shared store would be needed
before running several API replicas.
"""
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

MAX_TRACKED_KEYS = 10_000


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    retry_after_seconds: int
    # True only for the first rejection in a window, so callers can audit once.
    first_rejection: bool


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if limit < 1 or window_seconds <= 0:
            raise ValueError("limit and window_seconds must be positive")
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._events: dict[str, deque[float]] = {}
        self._last_rejection: dict[str, float] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        events = self._events.setdefault(key, deque())
        while events and now - events[0] >= self.window_seconds:
            events.popleft()
        return events

    def _retry_after(self, events: deque[float], now: float) -> int:
        if not events:
            return 1
        return max(1, int(events[0] + self.window_seconds - now) + 1)

    def _evict_if_needed(self, now: float) -> None:
        if len(self._events) < MAX_TRACKED_KEYS:
            return
        for key in list(self._events):
            events = self._prune(key, now)
            if not events:
                del self._events[key]
                self._last_rejection.pop(key, None)
        if len(self._events) >= MAX_TRACKED_KEYS:
            # Still saturated by live keys: drop the oldest-inserted half.
            for key in list(self._events)[: MAX_TRACKED_KEYS // 2]:
                del self._events[key]
                self._last_rejection.pop(key, None)

    def _rejection(self, key: str, events: deque[float], now: float) -> RateDecision:
        last = self._last_rejection.get(key)
        first = last is None or now - last >= self.window_seconds
        if first:
            self._last_rejection[key] = now
        return RateDecision(False, self._retry_after(events, now), first)

    def peek(self, key: str) -> RateDecision:
        """Report whether `key` is over the limit without counting a hit.

        A blocked answer still reports ``first_rejection`` once per window so the
        caller can audit the start of a lockout.
        """
        with self._lock:
            now = self._clock()
            events = self._prune(key, now)
            if len(events) >= self.limit:
                return self._rejection(key, events, now)
            return RateDecision(True, 0, False)

    def hit(self, key: str) -> RateDecision:
        with self._lock:
            now = self._clock()
            self._evict_if_needed(now)
            events = self._prune(key, now)
            if len(events) >= self.limit:
                return self._rejection(key, events, now)
            events.append(now)
            return RateDecision(True, 0, False)
