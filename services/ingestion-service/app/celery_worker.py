import asyncio
import os
import uuid
from typing import Optional

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
import logging
from sqlalchemy import insert, update

from shared.db.session import get_db
from shared.events.schema import BaseEvent, EventType
from app.db.helpers import update_document_status
from app.models.document import Document
from app.models.chunk import DocumentChunk
from app.models.embedding import DocumentEmbedding
from app.processors.document_processor import DocumentProcessor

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

    logger.info("Starting processing for document %s (tenant: %s)", doc_id, tenant_id)

    try:
        asyncio.run(_process_document_in_db(
            doc_uuid=doc_uuid,
            tenant_uuid=tenant_uuid,
            file_path=file_path,
            content_type=content_type,
            request_id=request_id,
        ))
    except Exception:
        logger.error("Task failed for document %s", doc_id, exc_info=True)
        raise  # re-raise so Celery records the failure and triggers autoretry


async def _process_document_in_db(
    doc_uuid: uuid.UUID,
    tenant_uuid: uuid.UUID,
    file_path: str,
    content_type: str,
    request_id: Optional[str] = None,
):
    from shared.events.bus import init_event_bus

    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379")
    bus = init_event_bus(redis_url)
    await bus.connect()

    _embedding_model = os.getenv("DEFAULT_EMBEDDING_MODEL", "nomic-embed-text")
    _embedding_provider = os.getenv("AI_PROVIDER", "ollama")

    processor = DocumentProcessor()

    try:
        async for db in get_db(tenant_uuid):
            try:
                # Extract text and chunk via DocumentProcessor — the authoritative
                # implementation. Previously this imported non-existent helpers
                # (_extract_text, _chunk_text, _get_embedding) from routes/documents.py.
                raw_text = processor.extract_text(file_path, content_type)
                if not raw_text or len(raw_text.strip()) < 50:
                    raise RuntimeError(
                        "Failed to extract sufficient text from uploaded file "
                        f"(got {len(raw_text.strip() if raw_text else '')} chars)"
                    )

                chunks = processor.chunk_text(raw_text, content_type)

                # create_embeddings raises on complete failure; individual batch
                # failures fall back to zero vectors inside the method but we
                # detect that below and mark the document as errored rather than
                # storing corrupt embeddings.
                embeddings = await processor.create_embeddings(chunks)

                # Detect zero-vector fallback — storing all-zero embeddings would
                # silently corrupt vector search results (every doc matches equally).
                if embeddings and all(
                    all(v == 0.0 for v in e.embedding) for e in embeddings
                ):
                    raise RuntimeError(
                        "Embedding generation produced only zero vectors — "
                        "check AI provider connectivity before reprocessing."
                    )

                chunk_count = 0
                for idx, (chunk, embedding) in enumerate(zip(chunks, embeddings)):
                    chunk_stmt = insert(DocumentChunk).values(
                        id=uuid.uuid4(),
                        document_id=doc_uuid,
                        tenant_id=tenant_uuid,
                        chunk_index=idx,
                        content=chunk.content,
                        token_count=chunk.token_count or len(chunk.content.split()),
                    ).returning(DocumentChunk.id)
                    result = await db.execute(chunk_stmt)
                    chunk_id = result.scalar_one()
                    await db.execute(insert(DocumentEmbedding).values(
                        id=uuid.uuid4(),
                        chunk_id=chunk_id,
                        document_id=doc_uuid,
                        tenant_id=tenant_uuid,
                        embedding=embedding.embedding,
                        model=embedding.model or _embedding_model,
                        provider=embedding.provider or _embedding_provider,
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
                    payload={
                        "document_id": str(doc_uuid),
                        "chunk_count": chunk_count,
                        "model": _embedding_model,
                        "provider": _embedding_provider,
                    },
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
