from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import insert

from shared.db.session import _session_factory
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
    if _session_factory is None:
        logger.error("DB session factory not initialised — notification consumer cannot start")
        return

    try:
        async for msg_id, data in bus.subscribe(stream, _GROUP, consumer_name):
            event_type = data.get("event_type", "")
            if event_type not in allowed_types:
                await bus.ack(stream, _GROUP, msg_id)
                continue

            try:
                tenant_id = uuid.UUID(data["tenant_id"])
            except (KeyError, ValueError):
                logger.warning("Skipping event with invalid/missing tenant_id: %s", data)
                await bus.ack(stream, _GROUP, msg_id)
                continue

            try:
                payload_str = data.get("payload", "{}")
                if isinstance(payload_str, str):
                    payload = json.loads(payload_str)
                else:
                    payload = payload_str
            except json.JSONDecodeError:
                payload = {}

            user_id = _extract_user_id(event_type, payload)
            if user_id is None:
                logger.warning("Skipping %s — no user_id in payload", event_type)
                await bus.ack(stream, _GROUP, msg_id)
                continue

            title = _EVENT_TITLES.get(event_type, event_type)
            body = _build_body(event_type, payload)

            try:
                async with _session_factory() as session:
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
            except Exception:
                logger.exception("Failed to insert notification for %s", event_type)

            await bus.ack(stream, _GROUP, msg_id)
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
