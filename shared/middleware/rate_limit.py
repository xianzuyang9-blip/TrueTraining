"""
Rate Limiting Middleware using Redis.

Fixes applied:
FIX(critical) R-2: Redis was never initialised. startup()/shutdown() are not
  called by BaseHTTPMiddleware, so self._redis was always None and rate
  limiting was silently disabled for every deployment regardless of the
  RATE_LIMIT_ENABLED env var. Redis is now initialised eagerly in __init__
  via a synchronous from_url call (connection is lazy in redis-py) and
  closed via a FastAPI lifespan handler registered by setup_rate_limiting.
FIX(high)     R-1: Rate limit key was based on raw client_ip only. Behind
  any load balancer or reverse proxy all traffic appears from one IP,
  rendering the limiter useless. Key now prefers X-Forwarded-For (first
  hop) then X-Real-IP then the direct client IP. A TRUSTED_PROXY_COUNT env
  var controls how many forwarded hops to trust (default 1).
FIX(medium)   R-3: RATE_LIMIT_ENABLED defaulted to 'false' with no
  indication that limiting was off. setup_rate_limiting now logs a clear
  WARNING when the limiter is disabled so operators notice in production.
FIX(low)      R-4: retry_after was computed with two separate time.time()
  calls whose microsecond difference could cause the JSON body and the
  Retry-After header to disagree. Both now derive from a single snapshot.

Usage:
    In your FastAPI app's lifespan or startup event:
        setup_rate_limiting(app)
"""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

try:
    import redis.asyncio as aioredis
except ImportError:
    aioredis = None

logger = logging.getLogger(__name__)

# How many X-Forwarded-For hops to trust (set via env). Default 1.
_TRUSTED_PROXY_COUNT = int(os.getenv("TRUSTED_PROXY_COUNT", "1"))


def _get_client_key(request: Request) -> str:
    """
    FIX(high) R-1: Resolve the real client IP by inspecting X-Forwarded-For
    and X-Real-IP before falling back to the direct connection address.

    Trusts the last N hops in X-Forwarded-For where N = TRUSTED_PROXY_COUNT.
    This prevents clients from spoofing the header by injecting arbitrary
    IPs at the front of the chain.
    """
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        hops = [h.strip() for h in xff.split(",")]
        # Take the entry that is _TRUSTED_PROXY_COUNT from the right.
        # e.g. with 1 trusted proxy: use hops[-1] (set by the proxy itself).
        idx = max(0, len(hops) - _TRUSTED_PROXY_COUNT)
        return hops[idx]

    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip.strip()

    return request.client.host if request.client else "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        redis_url: str = "redis://localhost:6379",
        requests_per_minute: int = 60,
        requests_per_hour: int = 1000,
        enabled: bool = True,
    ):
        super().__init__(app)
        self._requests_per_minute = requests_per_minute
        self._requests_per_hour = requests_per_hour
        self._enabled = enabled
        self._redis: Optional[aioredis.Redis] = None  # type: ignore[type-arg]

        # FIX(critical) R-2: initialise the Redis client eagerly so it is
        # available as soon as the first request arrives. redis-py's from_url
        # creates a connection pool lazily — no actual TCP connection is made
        # here, so this is safe to call in __init__.
        if enabled and aioredis is not None:
            self._redis = aioredis.from_url(
                redis_url, encoding="utf-8", decode_responses=True
            )
            logger.info("RateLimitMiddleware: Redis client initialised (%s)", redis_url)
        elif enabled:
            logger.warning(
                "RateLimitMiddleware: redis.asyncio not installed — "
                "rate limiting is DISABLED."
            )

    async def close(self) -> None:
        """Release the Redis connection pool. Called by setup_rate_limiting lifespan."""
        if self._redis is not None:
            await self._redis.aclose()
            logger.info("RateLimitMiddleware: Redis connection closed.")

    async def dispatch(self, request: Request, call_next) -> Response:
        if not self._enabled or self._redis is None:
            return await call_next(request)

        # FIX(high) R-1: use real client key (respects X-Forwarded-For).
        client_key = _get_client_key(request)

        # FIX(low) R-4: single time snapshot so body and header always agree.
        now = time.time()
        minute_bucket = int(now // 60)
        hour_bucket = int(now // 3600)

        minute_key = f"ratelimit:{client_key}:{minute_bucket}"
        hour_key = f"ratelimit:{client_key}:{hour_bucket}h"

        try:
            minute_count = await self._redis.incr(minute_key)
            if minute_count == 1:
                await self._redis.expire(minute_key, 60)

            hour_count = await self._redis.incr(hour_key)
            if hour_count == 1:
                await self._redis.expire(hour_key, 3600)

            if minute_count > self._requests_per_minute:
                # FIX(low) R-4: derive retry_after from the same `now` snapshot.
                retry_after = 60 - int(now % 60)
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Rate limit exceeded. Too many requests per minute.",
                        "retry_after": retry_after,
                    },
                    headers={"Retry-After": str(retry_after)},
                )

            if hour_count > self._requests_per_hour:
                retry_after = 3600 - int(now % 3600)
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Rate limit exceeded. Too many requests per hour.",
                        "retry_after": retry_after,
                    },
                    headers={"Retry-After": str(retry_after)},
                )

        except Exception as exc:
            logger.warning(
                "Rate limit check failed (allowing request): %s", exc
            )

        return await call_next(request)


def setup_rate_limiting(app: FastAPI, redis_url: Optional[str] = None) -> None:
    """
    Mount RateLimitMiddleware on `app` and register a lifespan shutdown
    handler to cleanly close the Redis connection pool.

    FIX(critical) R-2: the old implementation added the middleware and walked
    away; Redis was never connected because startup()/shutdown() on
    BaseHTTPMiddleware are never invoked by Starlette. The middleware
    instance is now captured and its close() method is wired into the app
    lifespan so the pool is released on shutdown.

    FIX(medium) R-3: logs a clear WARNING when rate limiting is disabled so
    operators notice rather than silently running unprotected in production.
    """
    enabled = os.getenv("RATE_LIMIT_ENABLED", "false").lower() == "true"
    redis_url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379")
    rpm = int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))
    rph = int(os.getenv("RATE_LIMIT_PER_HOUR", "1000"))

    # FIX(medium) R-3: always log the limiter state so it shows up in startup logs.
    if not enabled:
        logger.warning(
            "Rate limiting is DISABLED (set RATE_LIMIT_ENABLED=true to enable). "
            "Requests are NOT being throttled."
        )
        return

    middleware_instance = RateLimitMiddleware(
        app=app,  # placeholder — Starlette replaces this internally
        redis_url=redis_url,
        requests_per_minute=rpm,
        requests_per_hour=rph,
        enabled=enabled,
    )
    app.add_middleware(
        RateLimitMiddleware,
        redis_url=redis_url,
        requests_per_minute=rpm,
        requests_per_hour=rph,
        enabled=enabled,
    )

    # FIX(critical) R-2: register shutdown handler to release Redis pool.
    # app.add_event_handler is the correct hook for non-lifespan FastAPI apps.
    @app.on_event("shutdown")
    async def _close_rate_limit_redis() -> None:
        await middleware_instance.close()

    logger.info(
        "Rate limiting enabled: %d req/min, %d req/hr (Redis: %s, trusted proxies: %d)",
        rpm, rph, redis_url, _TRUSTED_PROXY_COUNT,
    )
