import uuid
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.chunk import DocumentChunk
from app.models.embedding import DocumentEmbedding
from shared.ai.base import EmbeddingResult
from shared.db.session import get_db


async def update_document_status(
    db: AsyncSession,
    doc_uuid: uuid.UUID,
    status: str,
    error_message: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    stmt = (
        update(Document)
        .where(Document.id == doc_uuid)
        .values(
            status=status,
            error_message=error_message,
            updated_at=datetime.now(timezone.utc),
        )
    )
    await db.execute(stmt)
    await db.commit()


async def save_document_chunks(
    db: AsyncSession,
    doc_uuid: uuid.UUID,
    tenant_uuid: uuid.UUID,
    chunks: List[Dict[str, Any]],
) -> List[uuid.UUID]:
    chunk_ids = []
    for i, chunk_data in enumerate(chunks):
        chunk = DocumentChunk(
            document_id=doc_uuid,
            tenant_id=tenant_uuid,
            content=chunk_data["content"],
            chunk_index=i,
            token_count=chunk_data.get("token_count"),
            chunk_metadata=chunk_data.get("metadata"),
        )
        db.add(chunk)
        await db.flush()
        chunk_ids.append(chunk.id)

    await db.commit()
    return chunk_ids


async def save_document_embeddings(
    db: AsyncSession,
    doc_uuid: uuid.UUID,
    tenant_uuid: uuid.UUID,
    chunk_ids: List[uuid.UUID],
    embeddings: List[EmbeddingResult],
) -> None:
    for chunk_id, emb in zip(chunk_ids, embeddings):
        embedding = DocumentEmbedding(
            chunk_id=chunk_id,
            document_id=doc_uuid,
            tenant_id=tenant_uuid,
            embedding=emb.embedding,
            model=emb.model,
            provider=emb.provider,
        )
        db.add(embedding)

    await db.commit()


async def get_document_by_id(
    db: AsyncSession,
    doc_uuid: uuid.UUID,
    tenant_uuid: uuid.UUID,
) -> Optional[Document]:
    stmt = select(Document).where(
        Document.id == doc_uuid,
        Document.tenant_id == tenant_uuid
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()
