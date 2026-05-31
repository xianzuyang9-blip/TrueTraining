from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import insert

from shared.db.session import _session_factory
from shared.events.bus import EventBus
from ..models.audit_event import AuditEvent

logger = logging.getLogger(__name__)

_STREAM_SUBSCRIPTIONS = {
    "tt:ingestion": {
        "ingestion.document.uploaded",
        "ingestion.document.embedded",
        "ingestion.document.failed",
    },
    "tt:analysis": {
        "analysis.completed",
        "analysis.failed",
    },
    "tt:workspace": {
        "workspace.tenant.created",
        "workspace.user.invited",
        "workspace.user.role_changed",
    },
    "tt:presence": {
        "presence.session.verified",
        "presence.session.interrupted",
    },
}

_GROUP = "governance-audit-consumer"


def _extract_user_id(event_type: str, payload: Dict[str, Any]) -> Optional[uuid.UUID]:
    for key in ("uploaded_by", "user_id", "learner_id", "invited_by", "changed_by"):
        val = payload.get(key)
        if val is not None:
            try:
                return uuid.UUID(str(val))
            except (ValueError, AttributeError):
                continue
    return None


def _extract_resource(event_type: str, payload: Dict[str, Any]):
    resource_type: Optional[str] = None
    resource_id: Optional[uuid.UUID] = None

    parts = event_type.split(".")
    if len(parts) >= 2:
        resource_type = parts[1]

    for key in ("document_id", "analysis_id", "tenant_id", "session_id", "evidence_package_id"):
        val = payload.get(key)
        if val is not None:
            try:
                resource_id = uuid.UUID(str(val))
                break
            except (ValueError, AttributeError):
                continue

    return resource_type, resource_id


def _extract_ai_info(payload: Dict[str, Any]):
    model = payload.get("model")
    provider = payload.get("provider")
    return model, provider


async def _consume_stream(bus: EventBus, stream: str, allowed_types: set[str]) -> None:
    consumer_name = f"governance-audit-{stream.replace(':', '-')}"
    if _session_factory is None:
        logger.error("DB session factory not initialised — audit consumer cannot start")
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
            resource_type, resource_id = _extract_resource(event_type, payload)
            ai_model, ai_provider = _extract_ai_info(payload)

        try:
            async with _session_factory() as session:
                stmt = insert(AuditEvent).values(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    event_type=event_type,
                    producer_service=data.get("producer_service", "unknown"),
                    resource_type=resource_type,
                    resource_id=resource_id,
                    ai_model=ai_model,
                    ai_provider=ai_provider,
                    flags=[],
                    schema_version=data.get("schema_version", "1.0"),
                )
                await session.execute(stmt)
                await session.commit()
                await bus.ack(stream, _GROUP, msg_id)
        except Exception:
            logger.exception("Failed to insert audit event for %s — NOT acking, message will be redelivered", event_type)
    except asyncio.CancelledError:
        logger.info("Audit consumer for stream %s cancelled", stream)
        raise
    except Exception:
        logger.exception("Audit consumer for stream %s crashed", stream)


class AuditConsumer:
    def __init__(self, bus: EventBus):
        self._bus = bus
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        for stream, allowed_types in _STREAM_SUBSCRIPTIONS.items():
            task = asyncio.create_task(_consume_stream(self._bus, stream, allowed_types))
            self._tasks.append(task)
        logger.info("AuditConsumer started — subscribed to %d streams", len(_STREAM_SUBSCRIPTIONS))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
        logger.info("AuditConsumer stopped")
