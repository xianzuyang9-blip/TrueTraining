from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import insert

# FIX(P2-A): import the module, not the name directly.
# `from shared.db.session import _session_factory` binds None at import
# time because init_db() has not run yet. Reassigning the module-level
# variable later does not update this local binding. Importing the module
# and dereferencing at call time always sees the live value.
import shared.db.session as _db_session_module

from shared.events.bus import EventBus
from ..models.notification import Notification

logger = logging.getLogger(__name__)

_STREAM_SUBSCRIPTIONS = {
    "tt:governance": {
        "governance.audit.recorded",
        "governance.policy.violation_flagged",
    },
    "tt:notification": {
        "notification.queued",
    },
}

_GROUP = "notification-consumer"

_EVENT_TITLES: Dict[str, str] = {
    "governance.audit.recorded": "Audit Event Recorded",
    "governance.policy.violation_flagged": "Policy Violation Flagged",
    "notification.queued": "Notification Queued",
}


def _extract_user_id(event_type: str, payload: Dict[str, Any]) -> Optional[uuid.UUID]:
    for key in ("user_id", "uploaded_by", "learner_id", "invited_by", "changed_by", "recipient_id"):
        val = payload.get(key)
        if val is not None:
            try:
                return uuid.UUID(str(val))
            except (ValueError, AttributeError):
                continue
    return None


def _build_body(event_type: str, payload: Dict[str, Any]) -> str:
    if event_type == "governance.audit.recorded":
        return f"Audit event recorded by {payload.get('producer_service', 'unknown')} service."
    if event_type == "governance.policy.violation_flagged":
        return f"Policy violation: {payload.get('rule', 'unknown rule')} — severity {payload.get('severity', 'medium')}."
    return json.dumps(payload, default=str)


async def _consume_stream(bus: EventBus, stream: str, allowed_types: set[str]) -> None:
    consumer_name = f"notification-{stream.replace(':', '-')}"

    # FIX(P2-A): dereference at call time so we see the live value
    # assigned by init_db() during lifespan startup, not the None that
    # was bound at module import time.
    session_factory = _db_session_module._session_factory
    if session_factory is None:
        logger.error("DB session factory not initialised — notification consumer cannot start for stream %s", stream)
        return

    try:
        async for msg_id, data in bus.subscribe(stream, _GROUP, consumer_name):
            event_type = data.get("event_type", "")

            # Skip events we don't handle — ack immediately so they don't
            # accumulate as pending messages in the consumer group.
            if event_type not in allowed_types:
                await bus.ack(stream, _GROUP, msg_id)
                continue

            # Validate tenant_id — required for every DB write.
            try:
                tenant_id = uuid.UUID(data["tenant_id"])
            except (KeyError, ValueError):
                logger.warning("Skipping event with invalid/missing tenant_id: %s", data)
                await bus.ack(stream, _GROUP, msg_id)
                continue

            # Parse payload — tolerate malformed JSON gracefully.
            try:
                payload_str = data.get("payload", "{}")
                payload: Dict[str, Any] = json.loads(payload_str) if isinstance(payload_str, str) else payload_str
            except json.JSONDecodeError:
                payload = {}

            # Require a resolvable user_id in the payload.
            user_id = _extract_user_id(event_type, payload)
            if user_id is None:
                logger.warning("Skipping %s — no user_id in payload", event_type)
                await bus.ack(stream, _GROUP, msg_id)
                continue

            title = _EVENT_TITLES.get(event_type, event_type)
            body = _build_body(event_type, payload)

            # FIX(P2-A): this block is now INSIDE the async for loop.
            # Previously it was outside — variables were unbound,
            # nothing ever persisted, and bus.ack was never called.
            try:
                async with session_factory() as session:
                    stmt = insert(Notification).values(
                        tenant_id=tenant_id,
                        user_id=user_id,
                        notification_type=event_type,
                        title=title,
                        body=body,
                        metadata=payload if payload else None,
                        read=False,
                    )
                    await session.execute(stmt)
                    await session.commit()
                # Ack only after a clean commit — if the insert fails
                # the message stays pending and Redis redelivers it.
                await bus.ack(stream, _GROUP, msg_id)
                logger.debug("Persisted and acked notification: type=%s tenant=%s user=%s", event_type, tenant_id, user_id)
            except Exception:
                logger.exception(
                    "Failed to insert notification for event_type=%s tenant=%s — NOT acking, message will be redelivered",
                    event_type,
                    tenant_id,
                )
                # Deliberately do NOT ack — Redis will redeliver to this
                # consumer group once the pending entry times out.

    except asyncio.CancelledError:
        logger.info("Notification consumer for stream %s cancelled", stream)
        raise
    except Exception:
        logger.exception("Notification consumer for stream %s crashed", stream)


class NotificationConsumer:
    def __init__(self, bus: EventBus):
        self._bus = bus
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        for stream, allowed_types in _STREAM_SUBSCRIPTIONS.items():
            task = asyncio.create_task(_consume_stream(self._bus, stream, allowed_types))
            self._tasks.append(task)
        logger.info("NotificationConsumer started — subscribed to %d streams", len(_STREAM_SUBSCRIPTIONS))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
        logger.info("NotificationConsumer stopped")
