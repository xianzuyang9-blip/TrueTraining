import asyncio
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
import logging

from shared.db.session import get_db
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType
from app.processors.document_processor import DocumentProcessor
from app.db.helpers import (
    update_document_status,
    save_document_chunks,
    save_document_embeddings,
)

logger = logging.getLogger(__name__)

celery_app = Celery(
    "ingestion-worker",
    broker=os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"),
    backend=os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1"),
)

_processor = DocumentProcessor()


@celery_app.task(
    name="ingestion.process_document",
    autoretry_for=(Exception, SoftTimeLimitExceeded),
    retry_kwargs={"max_retries": 3, "countdown": 60},
    retry_backoff=True,
    acks_late=True,
)
def process_document_task(
    doc_id: str,
    tenant_id: str,
    file_path: str,
    content_type: str,
    request_id: Optional[str] = None,
):
    doc_uuid = uuid.UUID(doc_id)
    tenant_uuid = uuid.UUID(tenant_id)

    logger.info(f"Starting processing for document {doc_id} (tenant: {tenant_id})")

    try:
        asyncio.run(_process_document_in_db(
            doc_uuid=doc_uuid,
            tenant_uuid=tenant_uuid,
            file_path=file_path,
            content_type=content_type,
            request_id=request_id,
        ))
    except Exception as e:
        logger.error(f"Task failed for document {doc_id}", exc_info=True)


async def _process_document_in_db(
    doc_uuid: uuid.UUID,
    tenant_uuid: uuid.UUID,
    file_path: str,
    content_type: str,
    request_id: Optional[str] = None,
):
    from shared.events.bus import init_event_bus
    import os
    
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379")
    bus = init_event_bus(redis_url)
    await bus.connect()
    
    try:
        async for db in get_db(tenant_uuid):
        try:
            await update_document_status(db, doc_uuid, "processing")

            processed = await _processor.process(file_path, content_type)

            chunk_dicts = [
                {
                    "content": c.content,
                    "token_count": c.token_count,
                    "metadata": c.metadata.model_dump(),
                }
                for c in processed.chunks
            ]

            async with db.begin():
                chunk_ids = await save_document_chunks(
                    db, doc_uuid, tenant_uuid, chunk_dicts,
                )
                await save_document_embeddings(
                    db,
                    doc_uuid=doc_uuid,
                    tenant_uuid=tenant_uuid,
                    chunk_ids=chunk_ids,
                    embeddings=processed.embeddings,
                )

            await update_document_status(db, doc_uuid, "processed", metadata={
                "chunk_count": len(processed.chunks),
                "total_chars": processed.total_chars,
                "processed_at": datetime.now(timezone.utc).isoformat(),
            })

            bus = get_event_bus()
            await bus.publish(BaseEvent(
                event_type=EventType.DOCUMENT_PROCESSED,
                tenant_id=tenant_uuid,
                producer_service="ingestion-service",
                payload={
                    "document_id": str(doc_uuid),
                    "tenant_id": str(tenant_uuid),
                    "chunk_count": len(processed.chunks),
                    "request_id": request_id,
                },
            ))

        except Exception as e:
            await update_document_status(
                db, doc_uuid, "error", error_message=str(e)
            )
            bus = get_event_bus()
            await bus.publish(BaseEvent(
                event_type=EventType.DOCUMENT_PROCESSING_FAILED,
                tenant_id=tenant_uuid,
                producer_service="ingestion-service",
                payload={
                    "document_id": str(doc_uuid),
                    "tenant_id": str(tenant_uuid),
                    "error": str(e),
                    "request_id": request_id,
                },
            ))
            raise
    finally:
        await bus.disconnect()
