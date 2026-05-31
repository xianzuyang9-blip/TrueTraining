"""
HTTP client with retry logic and circuit breaker pattern.

Usage:
    client = ResilientHttpClient()
    await client.get("http://service-url/path")
"""

from __future__ import annotations

import asyncio
import logging
from enum import Enum
from typing import Any, Dict, Optional
from datetime import datetime, timedelta

import httpx

logger = logging.getLogger(__name__)


class CircuitState(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerError(Exception):
    """Raised when circuit breaker is open."""
    pass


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
        self._last_failure_times: Dict[str, datetime] = {}
        
        self._client = httpx.AsyncClient(timeout=default_timeout)

    async def close(self) -> None:
        await self._client.aclose()

    def _get_circuit_state(self, service_name: str) -> CircuitState:
        if service_name not in self._circuit_states:
            self._circuit_states[service_name] = CircuitState.CLOSED
            self._failure_counts[service_name] = 0
        
        state = self._circuit_states[service_name]
        
        if state == CircuitState.OPEN:
            last_failure = self._last_failure_times.get(service_name)
            if last_failure and datetime.now() - last_failure > timedelta(seconds=self._circuit_breaker_timeout):
                self._circuit_states[service_name] = CircuitState.HALF_OPEN
                return CircuitState.HALF_OPEN
        
        return state

    def _record_success(self, service_name: str) -> None:
        self._failure_counts[service_name] = 0
        self._circuit_states[service_name] = CircuitState.CLOSED

    def _record_failure(self, service_name: str) -> None:
        self._failure_counts[service_name] = self._failure_counts.get(service_name, 0) + 1
        self._last_failure_times[service_name] = datetime.now()
        
        if self._failure_counts[service_name] >= self._circuit_breaker_threshold:
            self._circuit_states[service_name] = CircuitState.OPEN
            logger.warning("Circuit breaker OPEN for service: %s", service_name)

    async def _request_with_retry(
        self,
        method: str,
        url: str,
        service_name: str,
        **kwargs: Any,
    ) -> httpx.Response:
        last_exception: Optional[Exception] = None
        
        for attempt in range(self._max_retries + 1):
            circuit_state = self._get_circuit_state(service_name)
            
            if circuit_state == CircuitState.OPEN:
                raise CircuitBreakerError(f"Circuit breaker is OPEN for service: {service_name}")
            
            try:
                response = await self._client.request(method, url, **kwargs)
                
                if response.status_code >= 500:
                    raise httpx.HTTPStatusError(f"Server error: {response.status_code}", request=response.request, response=response)
                
                self._record_success(service_name)
                return response
                
            except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError, CircuitBreakerError) as e:
                last_exception = e
                
                if attempt == self._max_retries:
                    break
                
                if isinstance(e, CircuitBreakerError):
                    raise
                
                self._record_failure(service_name)
                
                delay = min(
                    self._base_delay * (self._exponential_base ** attempt),
                    self._max_delay
                )
                
                logger.warning(
                    "Request failed (attempt %d/%d) for %s: %s. Retrying in %.1fs...",
                    attempt + 1,
                    self._max_retries + 1,
                    url,
                    e,
                    delay,
                )
                
                await asyncio.sleep(delay)
            
            except httpx.HTTPStatusError:
                self._record_failure(service_name)
                raise
        
        self._record_failure(service_name)
        if last_exception:
            raise last_exception
        raise httpx.HTTPError("Request failed after all retries")

    def _extract_service_name(self, url: str) -> str:
        try:
            parsed = httpx.URL(url)
            return f"{parsed.host}:{parsed.port or 80}"
        except httpx.InvalidURL:
            return "unknown"

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        service_name = self._extract_service_name(url)
        return await self._request_with_retry("GET", url, service_name, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        service_name = self._extract_service_name(url)
        return await self._request_with_retry("POST", url, service_name, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        service_name = self._extract_service_name(url)
        return await self._request_with_retry("PUT", url, service_name, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        service_name = self._extract_service_name(url)
        return await self._request_with_retry("DELETE", url, service_name, **kwargs)

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        service_name = self._extract_service_name(url)
        return await self._request_with_retry(method, url, service_name, **kwargs)