"""Celery worker for the ingestion service.

This worker processes uploaded documents: extracts raw text, chunks it, creates
dummy embeddings (or real embeddings later), and updates the document status.

The worker is started separately from the FastAPI app, e.g.:
    celery -A services.ingestion-service.app.celery_worker.celery_app worker --loglevel=info
"""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import Any

# Attempt to import Celery. If unavailable (e.g., in the lightweight test
# environment), fall back to a dummy implementation that simply returns the
# wrapped function unchanged. This allows the module to be imported without
# pulling in external dependencies.
try:
    from celery import Celery
    _celery_available = True
except ImportError:  # pragma: no cover – exercised in CI without Celery installed
    _celery_available = False
    class Celery:  # type: ignore
        def __init__(self, *args, **kwargs):
            self.conf = {}
        def task(self, *args, **kwargs):
            def decorator(func):
                return func
            return decorator

from sqlalchemy import insert, update

# Import models and helpers from the same package as the API routes
from .models.document import Document
from .models.chunk import DocumentChunk
from .models.embedding import DocumentEmbedding


from shared.db.session import init_db, get_db

# ------------------------------------------------------------
# Initialise DB – same env var as the FastAPI service uses
# ------------------------------------------------------------
DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL:
    init_db(DATABASE_URL)
# If DATABASE_URL is not set (e.g., during unit tests), we skip DB initialization.


# ------------------------------------------------------------
# Celery app configuration – Redis broker / backend
# ------------------------------------------------------------
celery_app = Celery(
    "ingestion_worker",
    broker=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
    backend=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
)

# Optional Celery config (you can tune as needed)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)

# ------------------------------------------------------------
# Celery task – entry point for background processing
# ------------------------------------------------------------
@celery_app.task(name="ingestion.process_document")
def process_document_task(
    doc_id: str,
    tenant_id: str,
    file_path: str,
    content_type: str,
) -> Any:
    """Celery wrapper that runs the async processing logic.

    Parameters are passed as strings because Celery serialises arguments to JSON.
    They are converted back to ``uuid.UUID`` inside the task.
    """
    doc_uuid = uuid.UUID(doc_id)
    tenant_uuid = uuid.UUID(tenant_id)

    async def _run():
        from .routes.documents import _extract_text, _chunk_text, _dummy_embedding
        async for db in get_db(tenant_uuid):
            try:
                raw_text = _extract_text(file_path, content_type)
                if not raw_text:
                    raise RuntimeError("Failed to extract text from uploaded file")
                chunks = _chunk_text(raw_text)
                for idx, chunk_text in enumerate(chunks):
                    chunk_stmt = insert(DocumentChunk).values(
                        id=uuid.uuid4(),
                        document_id=doc_uuid,
                        tenant_id=tenant_uuid,
                        chunk_index=idx,
                        content=chunk_text,
                        token_count=len(chunk_text.split()),
                    ).returning(DocumentChunk.id)
                    result = await db.execute(chunk_stmt)
                    chunk_id = result.scalar_one()
                    embed_stmt = insert(DocumentEmbedding).values(
                        id=uuid.uuid4(),
                        chunk_id=chunk_id,
                        document_id=doc_uuid,
                        tenant_id=tenant_uuid,
                        embedding=_dummy_embedding(),
                        model="dummy",
                        provider="local",
                    )
                    await db.execute(embed_stmt)
                await db.execute(
                    update(Document)
                    .where(Document.id == doc_uuid)
                    .values(status="processed")
                )
            except Exception as exc:
                await db.execute(
                    update(Document)
                    .where(Document.id == doc_uuid)
                    .values(status="error", error_message=str(exc))
                )
            finally:
                await db.commit()

    # Run the async function in a fresh event loop
    asyncio.run(_run())

# Export the Celery app for ``celery -A ...`` discovery
__all__ = ["celery_app", "process_document_task"]
