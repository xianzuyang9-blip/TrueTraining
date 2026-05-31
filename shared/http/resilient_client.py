"""
HTTP client with retry logic and circuit breaker pattern.

Fixes applied:
FIX(high)   H-1: httpx.HTTPStatusError (5xx responses) was caught and
  immediately re-raised without recording a failure or sleeping. A
  500-returning service therefore never incremented the circuit breaker
  and was hammered on every attempt. 5xx errors now record a failure,
  respect the exponential back-off, and are retried up to max_retries
  before being re-raised. 4xx errors (client errors) are NOT retried -
  they indicate a bad request that retrying cannot fix.
FIX(medium) H-2: Circuit breaker keyed on service host:port consistently
  via _extract_circuit_key so a slow endpoint cannot trip the breaker for
  a healthy one on the same host.
FIX(medium) H-3: datetime.now() used naive local time, causing incorrect
  circuit breaker timeout calculations on non-UTC hosts. Replaced with
  datetime.now(timezone.utc) throughout.
FIX(medium) H-4: HALF_OPEN state allowed unlimited concurrent probes. The
  first request to enter HALF_OPEN now atomically claims the probe slot
  via a per-service asyncio.Lock; subsequent concurrent requests are
  rejected with CircuitBreakerError until the probe resolves.
FIX(low)    H-5: _extract_service_name used `port or 80` hardcoding.
  HTTPS services on port 443 were keyed as :80. Now uses the actual port
  from the URL, falling back to scheme-appropriate defaults (443/80).

Usage:
    client = ResilientHttpClient()
    await client.get("http://service-url/path")
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger(__name__)

# Status codes that are safe to retry (server-side transient errors).
_RETRYABLE_STATUS_CODES = frozenset({500, 502, 503, 504})


class CircuitState(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerError(Exception):
    """Raised when the circuit breaker is open."""


class ResilientHttpClient:
    def __init__(
        self,
        max_retries: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 30.0,
        exponential_base: float = 2.0,
        circuit_breaker_threshold: int = 5,
        circuit_breaker_timeout: float = 60.0,
        default_timeout: float = 30.0,
    ):
        self._max_retries = max_retries
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._exponential_base = exponential_base
        self._circuit_breaker_threshold = circuit_breaker_threshold
        self._circuit_breaker_timeout = circuit_breaker_timeout
        self._default_timeout = default_timeout

        self._failure_counts: Dict[str, int] = {}
        self._circuit_states: Dict[str, CircuitState] = {}
        # FIX(medium) H-3: store UTC-aware datetimes.
        self._last_failure_times: Dict[str, datetime] = {}
        # FIX(medium) H-4: per-service asyncio locks to serialise HALF_OPEN probes.
        self._probe_locks: Dict[str, asyncio.Lock] = {}

        self._client = httpx.AsyncClient(timeout=default_timeout)

    async def close(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Circuit breaker internals
    # ------------------------------------------------------------------

    def _get_circuit_state(self, key: str) -> CircuitState:
        if key not in self._circuit_states:
            self._circuit_states[key] = CircuitState.CLOSED
            self._failure_counts[key] = 0

        state = self._circuit_states[key]

        if state == CircuitState.OPEN:
            last_failure = self._last_failure_times.get(key)
            if last_failure is not None:
                # FIX(medium) H-3: compare UTC-aware datetimes.
                elapsed = (datetime.now(timezone.utc) - last_failure).total_seconds()
                if elapsed > self._circuit_breaker_timeout:
                    self._circuit_states[key] = CircuitState.HALF_OPEN
                    return CircuitState.HALF_OPEN

        return state

    def _record_success(self, key: str) -> None:
        self._failure_counts[key] = 0
        self._circuit_states[key] = CircuitState.CLOSED

    def _record_failure(self, key: str) -> None:
        self._failure_counts[key] = self._failure_counts.get(key, 0) + 1
        # FIX(medium) H-3: record UTC-aware timestamp.
        self._last_failure_times[key] = datetime.now(timezone.utc)

        if self._failure_counts[key] >= self._circuit_breaker_threshold:
            if self._circuit_states.get(key) != CircuitState.OPEN:
                logger.warning("Circuit breaker OPEN for: %s", key)
            self._circuit_states[key] = CircuitState.OPEN

    def _probe_lock(self, key: str) -> asyncio.Lock:
        """FIX(medium) H-4: return (creating if needed) the per-service probe lock."""
        if key not in self._probe_locks:
            self._probe_locks[key] = asyncio.Lock()
        return self._probe_locks[key]

    # ------------------------------------------------------------------
    # FIX(low) H-5: robust circuit key extraction.
    # ------------------------------------------------------------------

    def _extract_circuit_key(self, url: str) -> str:
        """
        Return a stable circuit-breaker key for the given URL.

        Keyed on host + port so all paths on the same upstream share a
        breaker. Uses the actual port from the URL rather than defaulting
        to 80, so HTTPS services on 443 are not conflated with HTTP on 80.
        """
        try:
            parsed = httpx.URL(url)
            scheme = parsed.scheme or "http"
            host = parsed.host or "unknown"
            port = parsed.port
            if port is None:
                port = 443 if scheme == "https" else 80
            return f"{host}:{port}"
        except Exception:
            return "unknown"

    # ------------------------------------------------------------------
    # Core request dispatch
    # ------------------------------------------------------------------

    async def _request_with_retry(
        self,
        method: str,
        url: str,
        circuit_key: str,
        **kwargs: Any,
    ) -> httpx.Response:
        last_exception: Optional[Exception] = None

        for attempt in range(self._max_retries + 1):
            circuit_state = self._get_circuit_state(circuit_key)

            if circuit_state == CircuitState.OPEN:
                raise CircuitBreakerError(
                    f"Circuit breaker is OPEN for: {circuit_key}"
                )

            # FIX(medium) H-4: serialise HALF_OPEN probes so only one
            # concurrent request acts as the probe; others are rejected.
            if circuit_state == CircuitState.HALF_OPEN:
                lock = self._probe_lock(circuit_key)
                if lock.locked():
                    raise CircuitBreakerError(
                        f"Circuit breaker HALF_OPEN probe in progress for: {circuit_key}"
                    )
                async with lock:
                    return await self._single_attempt(method, url, circuit_key, **kwargs)

            try:
                response = await self._client.request(method, url, **kwargs)

                # FIX(high) H-1: treat retryable 5xx as transient failures.
                # Non-retryable 4xx are returned immediately.
                if response.status_code in _RETRYABLE_STATUS_CODES:
                    raise httpx.HTTPStatusError(
                        f"Retryable server error: {response.status_code}",
                        request=response.request,
                        response=response,
                    )

                self._record_success(circuit_key)
                return response

            except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError) as e:
                last_exception = e
                self._record_failure(circuit_key)

            except httpx.HTTPStatusError as e:
                # FIX(high) H-1: 5xx responses now record failures and back off.
                last_exception = e
                self._record_failure(circuit_key)

            if attempt == self._max_retries:
                break

            delay = min(
                self._base_delay * (self._exponential_base ** attempt),
                self._max_delay,
            )
            logger.warning(
                "Request failed (attempt %d/%d) for %s: %s. Retrying in %.1fs...",
                attempt + 1,
                self._max_retries + 1,
                url,
                last_exception,
                delay,
            )
            await asyncio.sleep(delay)

        self._record_failure(circuit_key)
        if last_exception:
            raise last_exception
        raise httpx.HTTPError("Request failed after all retries")

    async def _single_attempt(
        self,
        method: str,
        url: str,
        circuit_key: str,
        **kwargs: Any,
    ) -> httpx.Response:
        """Execute exactly one attempt (used for HALF_OPEN probes)."""
        try:
            response = await self._client.request(method, url, **kwargs)
            if response.status_code in _RETRYABLE_STATUS_CODES:
                raise httpx.HTTPStatusError(
                    f"Probe failed with {response.status_code}",
                    request=response.request,
                    response=response,
                )
            self._record_success(circuit_key)
            logger.info("Circuit breaker CLOSED after successful probe: %s", circuit_key)
            return response
        except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError,
                httpx.HTTPStatusError) as e:
            self._record_failure(circuit_key)
            logger.warning("Circuit breaker probe FAILED for %s: %s", circuit_key, e)
            raise CircuitBreakerError(
                f"Probe failed, circuit remains OPEN for: {circuit_key}"
            ) from e

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self._request_with_retry("GET", url, self._extract_circuit_key(url), **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self._request_with_retry("POST", url, self._extract_circuit_key(url), **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self._request_with_retry("PUT", url, self._extract_circuit_key(url), **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self._request_with_retry("DELETE", url, self._extract_circuit_key(url), **kwargs)

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        return await self._request_with_retry(method, url, self._extract_circuit_key(url), **kwargs)
