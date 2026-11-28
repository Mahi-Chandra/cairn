"""In-memory thread-safe per-key sliding-window rate limiter."""

import threading
import time
import uuid
from collections import deque

from app.config import get_settings
from app.errors import RateLimitedError

WINDOW_SECONDS = 60.0


class SlidingWindowRateLimiter:
    """Thread-safe 60-second sliding-window request limiter keyed by API key ID."""

    def __init__(self, window_seconds: float = WINDOW_SECONDS) -> None:
        """Initialize the sliding-window state and synchronization lock."""
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[uuid.UUID, deque[float]] = {}

    def check_and_record(
        self,
        key_id: uuid.UUID,
        *,
        limit: int,
        now: float | None = None,
    ) -> None:
        """Record one request for key_id or raise RateLimitedError if limit is reached."""
        if limit <= 0:
            return

        current_time = now if now is not None else time.monotonic()
        cutoff = current_time - self._window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key_id, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                raise RateLimitedError("Rate limit exceeded.")
            bucket.append(current_time)

    def reset(self) -> None:
        """Clear all recorded per-key request timestamps."""
        with self._lock:
            self._buckets.clear()


_rate_limiter = SlidingWindowRateLimiter()


def check_key_rate_limit(
    key_id: uuid.UUID,
    *,
    limit: int | None = None,
    now: float | None = None,
) -> None:
    """Check and record one request against the configured per-key per-minute limit."""
    resolved_limit = limit if limit is not None else get_settings().RATE_LIMIT_REQUESTS_PER_MINUTE
    _rate_limiter.check_and_record(key_id, limit=resolved_limit, now=now)


def reset_rate_limiter() -> None:
    """Reset the module-level sliding-window rate limiter (used in shutdown and tests)."""
    _rate_limiter.reset()
