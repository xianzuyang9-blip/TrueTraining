"""
Rate Limiting Middleware using Redis.

Usage:
    app.add_middleware(RateLimitMiddleware, redis_url="redis://localhost:6379")
"""

from __future__ import annotations

import logging
import time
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


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: FastAPI,
        redis_url: str = "redis://localhost:6379",
        requests_per_minute: int = 60,
        requests_per_hour: int = 1000,
        enabled: bool = True,
    ):
        super().__init__(app)
        self._redis_url = redis_url
        self._requests_per_minute = requests_per_minute
        self._requests_per_hour = requests_per_hour
        self._enabled = enabled
        self._redis: Optional[aioredis.Redis] = None

    async def startup(self) -> None:
        if self._enabled and aioredis:
            self._redis = aioredis.from_url(self._redis_url, encoding="utf-8", decode_responses=True)

    async def shutdown(self) -> None:
        if self._redis:
            await self._redis.aclose()

    async def dispatch(self, request: Request, call_next) -> Response:
        if not self._enabled or not self._redis:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        minute_key = f"ratelimit:{client_ip}:{int(time.time() // 60)}"
        hour_key = f"ratelimit:{client_ip}:{int(time.time() // 3600)}h"

        try:
            minute_count = await self._redis.incr(minute_key)
            if minute_count == 1:
                await self._redis.expire(minute_key, 60)

            hour_count = await self._redis.incr(hour_key)
            if hour_count == 1:
                await self._redis.expire(hour_key, 3600)

            if minute_count > self._requests_per_minute:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Rate limit exceeded. Too many requests per minute.",
                        "retry_after": 60 - int(time.time() % 60),
                    },
                    headers={"Retry-After": str(60 - int(time.time() % 60))},
                )

            if hour_count > self._requests_per_hour:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Rate limit exceeded. Too many requests per hour.",
                        "retry_after": 3600 - int(time.time() % 3600),
                    },
                    headers={"Retry-After": str(3600 - int(time.time() % 3600))},
                )

        except Exception as e:
            logger.warning("Rate limit check failed, allowing request: %s", e)

        response = await call_next(request)
        return response


def setup_rate_limiting(app: FastAPI, redis_url: Optional[str] = None) -> None:
    import os

    enabled = os.getenv("RATE_LIMIT_ENABLED", "false").lower() == "true"
    redis_url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379")
    rpm = int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))
    rph = int(os.getenv("RATE_LIMIT_PER_HOUR", "1000"))

    if enabled:
        app.add_middleware(
            RateLimitMiddleware,
            redis_url=redis_url,
            requests_per_minute=rpm,
            requests_per_hour=rph,
            enabled=enabled,
        )
