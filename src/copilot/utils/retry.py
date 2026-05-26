"""Shared tenacity retry policies."""

from __future__ import annotations

from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

import httpx

HTTP_RETRYABLE = (httpx.TransportError, httpx.RemoteProtocolError, httpx.ReadTimeout)


def http_retrying(*, attempts: int = 3, base: float = 0.5, cap: float = 4.0) -> AsyncRetrying:
    """A standard policy for outbound HTTP calls."""
    return AsyncRetrying(
        stop=stop_after_attempt(attempts),
        wait=wait_exponential(multiplier=base, min=base, max=cap),
        retry=retry_if_exception_type(HTTP_RETRYABLE),
        reraise=True,
    )
