"""
Request deduplication using Redis.

Prevents duplicate processing of the same request within a time window.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Dict, Optional

try:
    import redis.asyncio as aioredis
except ImportError:
    aioredis = None  # type: ignore

logger = logging.getLogger(__name__)

_DEFAULT_TTL = 3600  # 1 hour


class RequestDeduplicator:
    def __init__(self, redis_url: str, ttl: int = _DEFAULT_TTL):
        self._redis_url = redis_url
        self._ttl = ttl
        self._redis: Optional[aioredis.Redis] = None  # type: ignore

    async def connect(self) -> None:
        if aioredis:
            self._redis = aioredis.from_url(self._redis_url, encoding="utf-8", decode_responses=True)

    async def disconnect(self) -> None:
        if self._redis:
            await self._redis.aclose()

    def _generate_key(self, identifier: str, request_data: Dict[str, Any]) -> str:
        """Generate a unique key for the request."""
        data_str = json.dumps(request_data, sort_keys=True)
        hash_input = f"{identifier}:{data_str}"
        request_hash = hashlib.sha256(hash_input.encode()).hexdigest()[:16]
        return f"dedup:{identifier}:{request_hash}"

    async def is_duplicate(self, identifier: str, request_data: Dict[str, Any]) -> bool:
        """Check if this request is a duplicate."""
        if not self._redis:
            return False

        key = self._generate_key(identifier, request_data)
        exists = await self._redis.exists(key)
        return bool(exists)

    async def mark_as_processed(self, identifier: str, request_data: Dict[str, Any]) -> None:
        """Mark a request as processed."""
        if not self._redis:
            return

        key = self._generate_key(identifier, request_data)
        await self._redis.setex(key, self._ttl, "1")
        logger.debug("Marked request as processed: %s", key)

    async def check_and_mark(self, identifier: str, request_data: Dict[str, Any]) -> bool:
        """Atomically check and mark request. Returns True if duplicate."""
        if not self._redis:
            return False

        key = self._generate_key(identifier, request_data)
        
        try:
            result = await self._redis.set(key, "1", nx=True, ex=self._ttl)
            return not bool(result)
        except Exception as e:
            logger.error("Failed to check/mark request: %s", e)
            return False


_deduplicator: Optional[RequestDeduplicator] = None


def init_deduplicator(redis_url: str, ttl: int = _DEFAULT_TTL) -> RequestDeduplicator:
    global _deduplicator
    _deduplicator = RequestDeduplicator(redis_url, ttl)
    return _deduplicator


def get_deduplicator() -> RequestDeduplicator:
    if _deduplicator is None:
        raise RuntimeError("Deduplicator not initialized. Call init_deduplicator() first.")
    return _deduplicator