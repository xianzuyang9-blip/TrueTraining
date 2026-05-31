"""
Ingestion Service Routes - API Endpoints for document management.
"""
import logging
import os
import uuid
from pathlib import Path
from typing import List, Optional

import aiofiles
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, insert, func as sa_func
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id, get_user_id
from shared.middleware.correlation import get_correlation_id
from shared.events.bus import get_event_bus
from shared.events.schema import BaseEvent, EventType
from shared.middleware.deduplication import get_deduplicator
from ..celery_worker import process_document_task
from ..models.document import Document
from ..models.chunk import DocumentChunk
from ..models.embedding import DocumentEmbedding
from ..processors.document_processor import ChunkResult, DocumentProcessor

logger = logging.getLogger(__name__)

_EMBEDDING_MODEL = os.getenv("DEFAULT_EMBEDDING_MODEL", "nomic-embed-text")
_EMBEDDING_PROVIDER = os.getenv("AI_PROVIDER", "ollama")

# Allowed MIME types — validated against actual file bytes, not just the
# client-supplied Content-Type header (see _verify_content_type below).
ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "text/plain",
    "text/markdown",
    "text/csv",
}

# Canonical file extension for each allowed MIME type. The extension written to
# disk is derived from this map — never from the attacker-controlled filename.
_MIME_TO_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/msword": ".doc",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
}

# Magic-byte signatures for binary formats we accept.
# Text formats (plain, markdown, csv) are checked by absence of binary content.
_MAGIC_SIGNATURES: dict[bytes, str] = {
    b"%PDF": "application/pdf",
    # DOCX/DOC are both ZIP-based Office formats
    b"PK\x03\x04": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    b"\xd0\xcf\x11\xe0": "application/msword",
}

_TEXT_CONTENT_TYPES = {"text/plain", "text/markdown", "text/csv"}


def _verify_content_type(contents: bytes, claimed_type: str) -> str:
    """
    Verify the actual MIME type by inspecting file magic bytes, ignoring the
    client-supplied Content-Type header.

    Returns the verified MIME type string, or raises HTTP 415 if the bytes do
    not match any allowed format.
    """
    for magic, mime in _MAGIC_SIGNATURES.items():
        if contents.startswith(magic):
            if mime not in ALLOWED_CONTENT_TYPES:
                raise HTTPException(status_code=415, detail="Unsupported file type")
            return mime

    # For text formats, accept if no binary magic found and claimed type is text.
    if claimed_type in _TEXT_CONTENT_TYPES:
        # Heuristic: reject if more than 10% of the first 512 bytes are non-printable
        sample = contents[:512]
        non_printable = sum(1 for b in sample if b < 9 or (14 <= b <= 31) or b == 127)
        if non_printable / max(len(sample), 1) > 0.10:
            raise HTTPException(status_code=415, detail="File content does not match declared text type")
        return claimed_type

    raise HTTPException(status_code=415, detail=f"Unsupported file type")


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


async def _save_upload(
    verified_content_type: str,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    content: bytes,
) -> str:
    """
    Write uploaded bytes to disk.

    The file extension is derived from the *verified* MIME type, never from the
    client-supplied filename, to prevent extension-based attacks.
    """
    base_dir = Path("./data") / str(tenant_id)
    base_dir.mkdir(parents=True, exist_ok=True)
    suffix = _MIME_TO_EXT.get(verified_content_type, ".bin")
    dest_path = base_dir / f"{doc_id}{suffix}"
    async with aiofiles.open(dest_path, "wb") as out:
        await out.write(content)
    return str(dest_path)


async def _check_duplicate_upload(
    tenant_id: uuid.UUID,
    filename: str,
    file_size: int,
    *,
    fail_open: bool = True,
) -> bool:
    """
    Check if this exact file was recently uploaded.

    fail_open=True (default): if Redis is unavailable, allow the upload to
    proceed rather than blocking all uploads on a cache outage.
    """
    try:
        dedup = get_deduplicator()
        request_data = {
            "tenant_id": str(tenant_id),
            "filename": filename,
            "size": file_size,
        }
        return await dedup.check_and_mark(f"document_upload:{tenant_id}", request_data)
    except Exception as e:
        if fail_open:
            logger.warning(
                "Deduplication check failed (Redis unavailable?) — failing open: %s", e
            )
            return False
        raise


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
    claimed_type = file.content_type or "application/octet-stream"

    # Reject immediately if the claimed type isn't on the allowlist — this is a
    # fast pre-check before reading the full file body.
    if claimed_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail=f"Unsupported content type: {claimed_type}")

    max_bytes = 20 * 1024 * 1024
    contents = await file.read()
    if len(contents) > max_bytes:
        raise HTTPException(status_code=413, detail="File too large")

    # Verify the actual bytes match an allowed format — the client-supplied
    # Content-Type header is not trusted for security decisions.
    verified_type = _verify_content_type(contents, claimed_type)

    is_duplicate = await _check_duplicate_upload(
        tenant_id, file.filename or "unknown", len(contents)
    )
    if is_duplicate:
        logger.warning("Duplicate upload detected: %s (tenant: %s)", file.filename, tenant_id)
        raise HTTPException(status_code=409, detail="This file was recently uploaded")

    doc_id = uuid.uuid4()
    storage_path = await _save_upload(verified_type, tenant_id, doc_id, contents)
    await db.execute(insert(Document).values(
        id=doc_id,
        tenant_id=tenant_id,
        filename=file.filename or "upload",
        content_type=verified_type,
        size_bytes=len(contents),
        storage_path=storage_path,
        status="uploaded",
        uploaded_by=user_id,
    ))
    await db.commit()
    await _publish_event_safely(BaseEvent(
        event_type=EventType.DOCUMENT_UPLOADED,
        tenant_id=tenant_id,
        producer_service="ingestion-service",
        correlation_id=correlation_id,
        payload={
            "document_id": str(doc_id),
            "filename": file.filename,
            "content_type": verified_type,
            "size_bytes": len(contents),
            "uploaded_by": str(user_id),
        },
    ))
    if hasattr(process_document_task, "delay"):
        process_document_task.delay(str(doc_id), str(tenant_id), storage_path, verified_type)
    else:
        process_document_task(str(doc_id), str(tenant_id), storage_path, verified_type)
    return DocumentCreateResponse(id=doc_id, status="uploaded", filename=file.filename or "upload")


@router.get("/documents/{doc_id}", response_model=DocumentOut, tags=["documents"])
async def get_document(
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
) -> DocumentOut:
    result = await db.execute(
        select(Document).where(Document.id == doc_id, Document.tenant_id == tenant_id)
    )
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
    # Verify the document belongs to this tenant before exposing its chunks.
    doc_result = await db.execute(
        select(Document.id).where(Document.id == doc_id, Document.tenant_id == tenant_id)
    )
    if doc_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Document not found")

    result = await db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == doc_id)
        .order_by(DocumentChunk.chunk_index)
        .limit(limit).offset(offset)
    )
    return result.scalars().all()


@router.get("/documents/{doc_id}/chunks/paginated", tags=["documents"])
async def list_chunks_paginated(
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    """Paginated list of chunks with total count."""
    # Verify the document belongs to this tenant.
    doc_result = await db.execute(
        select(Document.id).where(Document.id == doc_id, Document.tenant_id == tenant_id)
    )
    if doc_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Document not found")

    offset = (page - 1) * page_size
    chunks_result = await db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == doc_id)
        .order_by(DocumentChunk.chunk_index)
        .limit(page_size).offset(offset)
    )
    chunks = chunks_result.scalars().all()

    total_result = await db.execute(
        select(sa_func.count(DocumentChunk.id))
        .where(DocumentChunk.document_id == doc_id)
    )
    total = total_result.scalar()

    return {
        "items": chunks,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
    }


@router.get("/documents/{doc_id}/download", tags=["documents"])
async def download_document(
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
) -> FileResponse:
    result = await db.execute(
        select(Document).where(Document.id == doc_id, Document.tenant_id == tenant_id)
    )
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
    q: str = Query(..., min_length=1, max_length=200),
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
    limit: int = Query(10, ge=1, le=100),
) -> List[ChunkOut]:
    # Verify the document belongs to this tenant.
    doc_result = await db.execute(
        select(Document.id).where(Document.id == doc_id, Document.tenant_id == tenant_id)
    )
    if doc_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Document not found")

    stmt = (
        select(DocumentChunk)
        .where(DocumentChunk.document_id == doc_id)
        .where(DocumentChunk.content.ilike(f"%{q}%"))
        .order_by(DocumentChunk.chunk_index)
        .limit(limit)
    )
    result = await db.execute(stmt)
    return result.scalars().all()
