import asyncio
import os
import uuid
from typing import Optional

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
import logging

from shared.db.session import get_db
from shared.events.schema import BaseEvent, EventType
from app.db.helpers import update_document_status
from app.models.document import Document
from app.models.chunk import DocumentChunk
from app.models.embedding import DocumentEmbedding

logger = logging.getLogger(__name__)

celery_app = Celery(
    "ingestion-worker",
    broker=os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"),
    backend=os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1"),
)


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
    from .routes.documents import _extract_text, _chunk_text, _get_embedding
    from shared.events.bus import init_event_bus
    from sqlalchemy import update
    import os

    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379")
    bus = init_event_bus(redis_url)
    await bus.connect()

    _embedding_model = os.getenv("DEFAULT_EMBEDDING_MODEL", "nomic-embed-text")
    _embedding_provider = os.getenv("AI_PROVIDER", "ollama")

    try:
        async for db in get_db(tenant_uuid):
            try:
                raw_text = _extract_text(file_path, content_type)
                if not raw_text:
                    raise RuntimeError("Failed to extract text from uploaded file")
                chunks = _chunk_text(raw_text)
                chunk_count = 0
                for idx, chunk_text in enumerate(chunks):
                    chunk_stmt = insert(DocumentChunk).values(
                        id=uuid.uuid4(), document_id=doc_uuid, tenant_id=tenant_uuid,
                        chunk_index=idx, content=chunk_text, token_count=len(chunk_text.split()),
                    ).returning(DocumentChunk.id)
                    result = await db.execute(chunk_stmt)
                    chunk_id = result.scalar_one()
                    embedding = await _get_embedding(chunk_text)
                    await db.execute(insert(DocumentEmbedding).values(
                        id=uuid.uuid4(), chunk_id=chunk_id, document_id=doc_uuid,
                        tenant_id=tenant_uuid, embedding=embedding,
                        model=_embedding_model, provider=_embedding_provider,
                    ))
                    chunk_count += 1
                await db.execute(
                    update(Document).where(Document.id == doc_uuid).values(status="processed")
                )
                await db.commit()

                await bus.publish(BaseEvent(
                    event_type=EventType.DOCUMENT_PROCESSED,
                    tenant_id=tenant_uuid,
                    producer_service="ingestion-service",
                    payload={"document_id": str(doc_uuid), "chunk_count": chunk_count, "model": _embedding_model, "provider": _embedding_provider},
                ))
            except Exception as e:
                await update_document_status(db, doc_uuid, "error", error_message=str(e))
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
