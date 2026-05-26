"""Smoke test for the async token bucket."""

from __future__ import annotations

import time

from copilot.utils.rate_limit import AsyncTokenBucket


async def test_bucket_blocks_until_refill():
    bucket = AsyncTokenBucket(rate=20.0, capacity=2)
    # Drain the burst.
    await bucket.acquire()
    await bucket.acquire()
    started = time.monotonic()
    await bucket.acquire()
    elapsed = time.monotonic() - started
    # Need ~1/20s = 50ms to refill 1 token.
    assert elapsed >= 0.04
