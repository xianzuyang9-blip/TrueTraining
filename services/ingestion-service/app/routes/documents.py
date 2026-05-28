"""
Ingestion Service Routes - API Endpoints for document management.
"""

import logging
import os
import uuid
from pathlib import Path
from typing import AsyncGenerator, List, Optional

import aiofiles
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, insert, update, func as sa_func
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id, get_user_id
from shared.middleware.correlation import get_correlation_id
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType
from ..celery_worker import process_document_task
from ..models.document import Document
from ..models.chunk import DocumentChunk
from ..models.embedding import DocumentEmbedding

logger = logging.getLogger(__name__)

_EMBEDDING_MODEL = os.getenv("DEFAULT_EMBEDDING_MODEL", "nomic-embed-text")
_EMBEDDING_PROVIDER = os.getenv("AI_PROVIDER", "ollama")

ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "text/plain",
    "text/markdown",
    "text/csv",
}


router = APIRouter()

class DocumentCreateResponse(BaseModel):
    id: uuid.UUID
    status: str
    filename: str
    model_config = ConfigDict(from_attributes=True)

class DocumentOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    status: str
    error_message: Optional[str] = None
    uploaded_by: Optional[uuid.UUID] = None
    created_at: str
    updated_at: str
    model_config = ConfigDict(from_attributes=True)

class ChunkOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    content: str
    token_count: Optional[int] = None
    model_config = ConfigDict(from_attributes=True)

async def _save_upload(file: UploadFile, tenant_id: uuid.UUID, doc_id: uuid.UUID, content: bytes) -> str:
    """Save uploaded file to a tenant-scoped directory and return absolute path."""
    base_dir = Path("./data") / str(tenant_id)
    base_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file.filename or "upload").suffix
    dest_path = base_dir / f"{doc_id}{suffix}"
    async with aiofiles.open(dest_path, "wb") as out:
        await out.write(content)
    return str(dest_path)

async def _get_embedding(text: str) -> List[float]:
    try:
        from shared.embedding import get_embedder
        embedder = get_embedder()
        return await embedder.embed(text, model=_EMBEDDING_MODEL)
    except Exception as exc:
        logger.warning("Embedding call failed, falling back to zero vector: %s", exc)
        return [0.0] * 1536

def _chunk_text(content: str, max_chars: int = 750) -> List[str]:
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
    chunks: List[str] = []
    for para in paragraphs:
        if len(para) <= max_chars:
            chunks.append(para)
        else:
            for i in range(0, len(para), max_chars):
                chunks.append(para[i : i + max_chars])
    return chunks

def _extract_text(file_path: str, content_type: str) -> str:
    try:
        if content_type == "application/pdf":
            from pdfminer.high_level import extract_text
            return extract_text(file_path)
        elif content_type in {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/msword",
        }:
            import docx
            doc = docx.Document(file_path)
            return "\n".join(p.text for p in doc.paragraphs)
        else:
            return Path(file_path).read_text(errors="ignore")
    except Exception as exc:
        logger.error("_extract_text failed for %s (content_type=%s): %s", file_path, content_type, exc, exc_info=True)
        return ""

async def _publish_event_safely(event: BaseEvent) -> None:
    try:
        bus = get_event_bus()
        await bus.publish(event)
    except Exception as exc:
        logger.error("Failed to publish event %s: %s", event.event_type, exc, exc_info=True)


@router.post("/documents", response_model=DocumentCreateResponse, tags=["documents"])
async def upload_document(
    file: UploadFile = File(...),
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
    correlation_id: uuid.UUID | None = Depends(get_correlation_id),
    db: AsyncSession = Depends(get_tenant_db),
) -> DocumentCreateResponse:
    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail=f"Unsupported content type: {content_type}")

    max_bytes = 20 * 1024 * 1024
    contents = await file.read()
    if len(contents) > max_bytes:
        raise HTTPException(status_code=413, detail="File too large")

    doc_id = uuid.uuid4()
    storage_path = await _save_upload(file, tenant_id, doc_id, contents)

    await db.execute(insert(Document).values(
        id=doc_id, tenant_id=tenant_id, filename=file.filename or "upload",
        content_type=content_type, size_bytes=len(contents),
        storage_path=storage_path, status="uploaded", uploaded_by=user_id,
    ))
    await db.commit()

    await _publish_event_safely(BaseEvent(
        event_type=EventType.DOCUMENT_UPLOADED,
        tenant_id=tenant_id,
        producer_service="ingestion-service",
        correlation_id=correlation_id,
        payload={"document_id": str(doc_id), "filename": file.filename, "content_type": content_type, "size_bytes": len(contents), "uploaded_by": str(user_id)},
    ))

    if hasattr(process_document_task, "delay"):
        process_document_task.delay(str(doc_id), str(tenant_id), storage_path, content_type)
    else:
        process_document_task(str(doc_id), str(tenant_id), storage_path, content_type)

    return DocumentCreateResponse(id=doc_id, status="uploaded", filename=file.filename or "upload")


@router.get("/documents/{doc_id}", response_model=DocumentOut, tags=["documents"])
async def get_document(
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
) -> DocumentOut:
    result = await db.execute(select(Document).where(Document.id == doc_id))
    doc = result.scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/documents/{doc_id}/chunks", response_model=List[ChunkOut], tags=["documents"])
async def list_chunks(
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> List[ChunkOut]:
    result = await db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == doc_id)
        .order_by(DocumentChunk.chunk_index)
        .limit(limit).offset(offset)
    )
    return result.scalars().all()


@router.get("/documents/{doc_id}/download", tags=["documents"])
async def download_document(
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
) -> FileResponse:
    result = await db.execute(select(Document).where(Document.id == doc_id))
    doc = result.scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    storage_path = Path(doc.storage_path).resolve()
    tenant_dir = Path("./data").joinpath(str(tenant_id)).resolve()
    if not str(storage_path).startswith(str(tenant_dir)):
        raise HTTPException(status_code=403, detail="Access denied")
    if not storage_path.exists():
        raise HTTPException(status_code=404, detail="File not found on disk")
    return FileResponse(path=str(storage_path), filename=doc.filename, media_type=doc.content_type)


@router.get("/documents/{doc_id}/search", tags=["documents"])
async def search_chunks(
    doc_id: uuid.UUID,
    q: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
    limit: int = Query(10, ge=1, le=100),
) -> List[ChunkOut]:
    stmt = select(DocumentChunk).where(DocumentChunk.document_id == doc_id)
    if q:
        stmt = stmt.where(DocumentChunk.content.ilike(f"%{q}%"))
    stmt = stmt.order_by(DocumentChunk.chunk_index).limit(limit)
    result = await db.execute(stmt)
    return result.scalars().all()
