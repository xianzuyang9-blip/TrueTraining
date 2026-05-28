"""
shared/events/bus.py

Redis Streams event bus — ADR-006.

Usage — publishing:
    bus = get_event_bus()
    await bus.publish(DocumentUploadedEvent(...))

Usage — consuming:
    async for msg_id, data in bus.subscribe("tt:ingestion", group, consumer):
        await handle(data)
        await bus.ack("tt:ingestion", group, msg_id)
"""

from __future__ import annotations

import logging
from typing import AsyncIterator, Optional, Tuple

try:
    import redis.asyncio as aioredis
    from redis.asyncio import Redis as AioRedis
except ImportError:
    class _DummyResponseError(Exception):
        pass
    class _DummyRedisModule:
        ResponseError = _DummyResponseError
        AioRedis = None
        @staticmethod
        def from_url(*args, **kwargs):
            raise RuntimeError("Redis unavailable in test environment")
    aioredis = _DummyRedisModule()  # type: ignore
    AioRedis = None  # type: ignore

from .schema import BaseEvent

logger = logging.getLogger(__name__)
_STREAM_PREFIX = "tt"
_STREAM_MAXLEN = 10_000


def _stream_for(event_type: str) -> str:
    return f"{_STREAM_PREFIX}:{event_type.split('.')[0]}"


class EventBus:
    def __init__(self, redis_url: str):
        self._redis_url = redis_url
        self._client: Optional[AioRedis] = None  # type: ignore[type-arg]

    async def connect(self):
        self._client = aioredis.from_url(self._redis_url, encoding="utf-8", decode_responses=True)
        logger.info("EventBus connected to Redis")

    async def disconnect(self):
        if self._client:
            await self._client.aclose()
            logger.info("EventBus disconnected")

    async def publish(self, event: BaseEvent) -> str:
        """Publish an event. Raises RuntimeError on write failure."""
        if not self._client:
            raise RuntimeError("EventBus not connected. Call connect() first.")
        stream = _stream_for(event.event_type)
        data = event.to_stream_dict()
        try:
            entry_id = await self._client.xadd(stream, data, maxlen=_STREAM_MAXLEN, approximate=True)
        except Exception as exc:
            logger.error("EventBus publish failed | stream=%s event_type=%s error=%s", stream, event.event_type, exc, exc_info=True)
            raise RuntimeError(f"Failed to publish '{event.event_type}' to '{stream}': {exc}") from exc
        logger.debug("Published %s → %s[%s]", event.event_type, stream, entry_id)
        return entry_id

    async def subscribe(self, stream_name: str, group: str, consumer: str, start_id: str = "$", block_ms: int = 2000) -> AsyncIterator[Tuple[str, dict[str, str]]]:
        if not self._client:
            raise RuntimeError("EventBus not connected.")
        try:
            await self._client.xgroup_create(stream_name, group, id=start_id, mkstream=True)
        except aioredis.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise
        while True:
            try:
                messages = await self._client.xreadgroup(groupname=group, consumername=consumer, streams={stream_name: ">"}, count=10, block=block_ms)
            except aioredis.ConnectionError:
                logger.warning("Redis connection lost in subscribe — reconnecting in 2s")
                import asyncio
                await asyncio.sleep(2)
                try:
                    self._client = aioredis.from_url(self._redis_url, encoding="utf-8", decode_responses=True)
                except Exception:
                    logger.exception("Redis reconnection failed")
                    await asyncio.sleep(5)
                continue
            if not messages:
                continue
            for _stream, entries in messages:
                for msg_id, data in entries:
                    yield msg_id, data

    async def ack(self, stream: str, group: str, msg_id: str) -> None:
        if not self._client:
            raise RuntimeError("EventBus not connected.")
        await self._client.xack(stream, group, msg_id)


_bus: Optional[EventBus] = None

def init_event_bus(redis_url: str) -> EventBus:
    global _bus
    _bus = EventBus(redis_url)
    return _bus

def get_event_bus() -> EventBus:
    if _bus is None:
        raise RuntimeError("Event bus not initialized. Call init_event_bus() at startup.")
    return _bus
