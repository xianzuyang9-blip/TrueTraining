import os
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, insert, update, delete
from sqlalchemy.ext.asyncio import AsyncSession

from shared.middleware.tenant import get_tenant_id
from ..celery_worker import process_document_task
from ..models.document import Document
from ..models.chunk import DocumentChunk
from ..models.embedding import DocumentEmbedding

async def get_tenant_db(tenant_id: uuid.UUID = Depends(get_tenant_id)) -> AsyncSession:
    """Get database session scoped to tenant."""
    async for session in get_db(tenant_id):
        yield session

router = APIRouter()

# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------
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
    storage_path: str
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

# ---------------------------------------------------------------------------
# Helpers – minimal implementations
# ---------------------------------------------------------------------------
def _save_upload(file: UploadFile, tenant_id: uuid.UUID, doc_id: uuid.UUID) -> str:
    """Save uploaded file to a tenant‑scoped directory and return absolute path.
    For now we keep files on the local filesystem under ./data/<tenant>/<doc_id>.
    """
    base_dir = Path("./data") / str(tenant_id)
    base_dir.mkdir(parents=True, exist_ok=True)
    dest_path = base_dir / f"{doc_id}{Path(file.filename).suffix}"
    # Write synchronously – acceptable for small test files
    with dest_path.open("wb") as out:
        content = file.file.read()
        out.write(content)
    return str(dest_path)

def _dummy_embedding(dim: int = 1536) -> List[float]:
    """Return a zero‑vector of the required dimension.
    This placeholder lets us populate the embeddings table without calling an external provider.
    """
    return [0.0] * dim

def _chunk_text(content: str, max_chars: int = 750) -> List[str]:
    """Very naive chunker – split on double newlines and then enforce max length.
    Real implementation would use tokenizers and overlap.
    """
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
    chunks: List[str] = []
    for para in paragraphs:
        if len(para) <= max_chars:
            chunks.append(para)
        else:
            # split long paragraph into fixed‑size pieces
            for i in range(0, len(para), max_chars):
                chunks.append(para[i : i + max_chars])
    return chunks

def _extract_text(file_path: str, content_type: str) -> str:
    """Extract raw text from supported file types.
    Supports PDF (pdfminer), DOCX (python‑docx), and plain text.
    Returns an empty string on failure.
    """
    try:
        if content_type == "application/pdf":
            from pdfminer.high_level import extract_text
            return extract_text(file_path)
        elif content_type in {"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/msword"}:
            import docx
            doc = docx.Document(file_path)
            return "\n".join(p.text for p in doc.paragraphs)
        else:
            # treat as plain text
            return Path(file_path).read_text(errors="ignore")
    except Exception as exc:
        # In production we would log this error
        return ""

# ---------------------------------------------------------------------------
# Background processing task
# ---------------------------------------------------------------------------
async def _process_document(
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID,
    file_path: str,
    content_type: str,
) -> None:
    """Extract text, chunk, embed and update DB rows.
    This runs synchronously as part of the upload request; any errors are caught
    and stored on the corresponding Document row.
    """
    # Open a fresh DB session scoped to the tenant
    async for db in get_db(tenant_id):
        try:
            raw_text = _extract_text(file_path, content_type)
            if not raw_text:
                raise RuntimeError("Failed to extract text from uploaded file")
            # Chunk the text
            chunks = _chunk_text(raw_text)
            # Insert chunks and dummy embeddings
            for idx, chunk_text in enumerate(chunks):
                chunk_stmt = insert(DocumentChunk).values(
                    id=uuid.uuid4(),
                    document_id=doc_id,
                    tenant_id=tenant_id,
                    chunk_index=idx,
                    content=chunk_text,
                    token_count=len(chunk_text.split()),
                ).returning(DocumentChunk.id)
                result = await db.execute(chunk_stmt)
                chunk_id = result.scalar_one()
                # Dummy embedding
                embed_stmt = insert(DocumentEmbedding).values(
                    id=uuid.uuid4(),
                    chunk_id=chunk_id,
                    document_id=doc_id,
                    tenant_id=tenant_id,
                    embedding=_dummy_embedding(),
                    model="dummy",
                    provider="local",
                )
                await db.execute(embed_stmt)
            # Mark document as processed
            await db.execute(
                update(Document)
                .where(Document.id == doc_id)
                .values(status="processed")
            )
        except Exception as exc:
            await db.execute(
                update(Document)
                .where(Document.id == doc_id)
                .values(status="error", error_message=str(exc))
            )
        finally:
            await db.commit()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.post("/documents", response_model=DocumentCreateResponse, tags=["documents"])
async def upload_document(
    file: UploadFile = File(...),
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
) -> DocumentCreateResponse:
    # Basic validation – limit size to 20 MiB for demo purposes
    max_bytes = 20 * 1024 * 1024
    contents = await file.read()
    if len(contents) > max_bytes:
        raise HTTPException(status_code=413, detail="File too large")
    # Reset file pointer for later save
    file.file.seek(0)
    doc_id = uuid.uuid4()
    storage_path = _save_upload(file, tenant_id, doc_id)
    stmt = insert(Document).values(
        id=doc_id,
        tenant_id=tenant_id,
        filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        size_bytes=len(contents),
        storage_path=storage_path,
        status="uploaded",
    )
    await db.execute(stmt)
    # Enqueue background processing via Celery – the task will
    # extract text, chunk, embed and update the document status.
    if hasattr(process_document_task, "delay"):
        process_document_task.delay(str(doc_id), str(tenant_id), storage_path, file.content_type)
    else:
        # Fallback for environments without Celery – run synchronously
        process_document_task(str(doc_id), str(tenant_id), storage_path, file.content_type)
    await db.commit()
    return DocumentCreateResponse(id=doc_id, status="uploaded", filename=file.filename)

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
    stmt = (
        select(DocumentChunk)
        .where(DocumentChunk.document_id == doc_id)
        .order_by(DocumentChunk.chunk_index)
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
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
    return FileResponse(path=doc.storage_path, filename=doc.filename, media_type=doc.content_type)

@router.get("/documents/{doc_id}/search", tags=["documents"])
async def search_chunks(
    doc_id: uuid.UUID,
    q: str,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
    limit: int = Query(10, ge=1, le=100),
) -> List[ChunkOut]:
    """Very naive similarity search – in production we would embed the query and use
    pgvector `<->` distance. For this stub we just return the first *limit* chunks.
    """
    stmt = (
        select(DocumentChunk)
        .where(DocumentChunk.document_id == doc_id)
        .order_by(DocumentChunk.chunk_index)
        .limit(limit)
    )
    result = await db.execute(stmt)
    return result.scalars().all()
