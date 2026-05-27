"""Celery worker for the ingestion service.

This worker processes uploaded documents: extracts raw text, chunks it, creates
dummy embeddings (or real embeddings later), and updates the document status.

The worker is started separately from the FastAPI app, e.g.:
celery -A services.ingestion-service.app.celery_worker.celery_app worker --loglevel=info
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from typing import Any

logger = logging.getLogger(__name__)

try:
    from celery import Celery
    _celery_available = True
except ImportError:
    _celery_available = False
    class Celery:
        def __init__(self, *args, **kwargs):
            self.conf = {}
        def task(self, *args, **kwargs):
            def decorator(func):
                return func
            return decorator

from sqlalchemy import insert, update

from .models.document import Document
from .models.chunk import DocumentChunk
from .models.embedding import DocumentEmbedding
from shared.db.session import init_db, get_db


DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        logger.warning("init_db called inside a running event loop — skipping; set DATABASE_URL before worker start")
    else:
        init_db(DATABASE_URL)


celery_app = Celery(
    "ingestion_worker",
    broker=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
    backend=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)


async def _process_document_in_db(
    doc_uuid: uuid.UUID,
    tenant_uuid: uuid.UUID,
    file_path: str,
    content_type: str,
) -> None:
    from .routes.documents import _extract_text, _chunk_text, _get_embedding, _publish_event_safely
    from shared.events.schema import BaseEvent, EventType

    _embedding_model = os.getenv("DEFAULT_EMBEDDING_MODEL", "nomic-embed-text")
    _embedding_provider = os.getenv("AI_PROVIDER", "ollama")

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

            await _publish_event_safely(BaseEvent(
                event_type=EventType.DOCUMENT_EMBEDDED,
                tenant_id=tenant_uuid,
                producer_service="ingestion-service",
                payload={"document_id": str(doc_uuid), "chunk_count": chunk_count, "model": _embedding_model, "provider": _embedding_provider},
            ))
        except Exception as exc:
            logger.error("Document processing failed for %s: %s", doc_uuid, exc, exc_info=True)
            await db.execute(
                update(Document).where(Document.id == doc_uuid).values(status="error", error_message=str(exc))
            )
            await db.commit()

            try:
                from .routes.documents import _publish_event_safely
                from shared.events.schema import BaseEvent, EventType
                await _publish_event_safely(BaseEvent(
                    event_type=EventType.DOCUMENT_FAILED,
                    tenant_id=tenant_uuid,
                    producer_service="ingestion-service",
                    payload={"document_id": str(doc_uuid), "error": str(exc)},
                ))
            except Exception:
                logger.error("Failed to publish DOCUMENT_FAILED event", exc_info=True)


@celery_app.task(name="ingestion.process_document")
def process_document_task(
    doc_id: str,
    tenant_id: str,
    file_path: str,
    content_type: str,
) -> Any:
    """Celery wrapper that runs the async processing logic."""
    doc_uuid = uuid.UUID(doc_id)
    tenant_uuid = uuid.UUID(tenant_id)
    asyncio.run(_process_document_in_db(doc_uuid, tenant_uuid, file_path, content_type))


__all__ = ["celery_app", "process_document_task"]
