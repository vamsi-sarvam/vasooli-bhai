"""Async token-bucket rate limiter."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass


@dataclass
class AsyncTokenBucket:
    """Simple async token bucket.

    `rate` tokens per second, up to `capacity` burst. `acquire()` blocks
    until a token is available.
    """

    rate: float
    capacity: int

    def __post_init__(self) -> None:
        self._tokens: float = float(self.capacity)
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: float = 1.0) -> None:
        if self.rate <= 0:
            return
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self._last
                self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
                self._last = now
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return
                wait_s = (tokens - self._tokens) / self.rate
                await asyncio.sleep(wait_s)
