"""
shared/events/bus.py

Redis Streams event bus.
ADR-006: event-driven inter-service communication.

Phase 1: Redis Streams. The interface is stable — swapping to
NATS or RabbitMQ in Phase 2 requires only a new implementation
of EventBus, not changes in any service.

Usage — publishing:
    bus = get_event_bus()
    await bus.publish(DocumentUploadedEvent(
        tenant_id=tenant_id,
        producer_service="ingestion-service",
        payload=DocumentUploadedEvent.Payload(...)
    ))

Usage — consuming (in a background task):
    async for event in bus.subscribe("ingestion.document.*"):
        await handle(event)
"""

from __future__ import annotations

import json
import logging
from typing import AsyncIterator, Optional

import redis.asyncio as aioredis

from .schema import BaseEvent, EventType

logger = logging.getLogger(__name__)

# Stream name convention: tt:{event_category}
# e.g. tt:ingestion, tt:ese, tt:governance
_STREAM_PREFIX = "tt"
_STREAM_MAXLEN = 10_000  # trim streams to avoid unbounded growth


def _stream_for(event_type: str) -> str:
    """Derive stream name from event type (first segment after prefix)."""
    # "ingestion.document.uploaded" → "tt:ingestion"
    category = event_type.split(".")[0]
    return f"{_STREAM_PREFIX}:{category}"


class EventBus:
    def __init__(self, redis_url: str):
        self._redis_url = redis_url
        self._client: Optional[aioredis.Redis] = None

    async def connect(self):
        self._client = aioredis.from_url(
            self._redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
        logger.info("EventBus connected to Redis")

    async def disconnect(self):
        if self._client:
            await self._client.aclose()
            logger.info("EventBus disconnected")

    async def publish(self, event: BaseEvent) -> str:
        """
        Publish an event to its stream.
        Returns the Redis stream entry ID.
        Fire-and-forget: does not raise on governance audit failure.
        """
        if not self._client:
            raise RuntimeError("EventBus not connected. Call connect() first.")

        stream = _stream_for(event.event_type)
        data = event.to_stream_dict()

        entry_id = await self._client.xadd(
            stream,
            data,
            maxlen=_STREAM_MAXLEN,
            approximate=True,
        )
        logger.debug("Published %s → %s[%s]", event.event_type, stream, entry_id)
        return entry_id

    async def subscribe(
        self,
        stream_name: str,
        group: str,
        consumer: str,
        start_id: str = "$",
        block_ms: int = 2000,
    ) -> AsyncIterator[dict]:
        """
        Consume events from a stream as a consumer group member.
        Yields raw message dicts. Caller is responsible for ACK.

        Usage:
            async for msg_id, data in bus.subscribe("tt:ingestion", ...):
                await handle(data)
                await bus.ack("tt:ingestion", group, msg_id)
        """
        if not self._client:
            raise RuntimeError("EventBus not connected.")

        # Ensure group exists
        try:
            await self._client.xgroup_create(
                stream_name, group, id=start_id, mkstream=True
            )
        except aioredis.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

        while True:
            messages = await self._client.xreadgroup(
                groupname=group,
                consumername=consumer,
                streams={stream_name: ">"},
                count=10,
                block=block_ms,
            )
            if not messages:
                continue
            for _stream, entries in messages:
                for msg_id, data in entries:
                    yield msg_id, data

    async def ack(self, stream: str, group: str, msg_id: str):
        """Acknowledge a processed message."""
        await self._client.xack(stream, group, msg_id)


# Module-level singleton — initialized at service startup
_bus: Optional[EventBus] = None


def init_event_bus(redis_url: str) -> EventBus:
    global _bus
    _bus = EventBus(redis_url)
    return _bus


def get_event_bus() -> EventBus:
    if _bus is None:
        raise RuntimeError("Event bus not initialized. Call init_event_bus() at startup.")
    return _bus
