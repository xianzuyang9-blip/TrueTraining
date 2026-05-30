from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, Field

from shared.ai.base import get_ai_provider, EmbeddingResult

logger = logging.getLogger(__name__)


class ChunkMetadata(BaseModel):
    source_type: str = Field(..., description="MIME type of the source document")
    char_offset: int = Field(..., ge=0, description="Start character offset in the original text")
    char_end: int = Field(..., ge=0, description="End character offset in the original text")
    paragraph_index: int = Field(..., ge=0, description="Index of the source paragraph")
    overlap_chars: int = Field(0, ge=0, description="Number of overlap chars with the previous chunk")


class ChunkResult(BaseModel):
    content: str = Field(..., min_length=1, description="Chunk text content")
    token_count: Optional[int] = Field(None, description="Estimated token count")
    metadata: ChunkMetadata


class ProcessedDocument(BaseModel):
    chunks: List[ChunkResult]
    embeddings: List[EmbeddingResult]
    total_chars: int = Field(..., ge=0)


class DocumentProcessor:
    def __init__(
        self,
        max_chunk_chars: int = 750,
        overlap_chars: int = 50,
    ) -> None:
        self._max_chunk_chars = max_chunk_chars
        self._overlap_chars = overlap_chars

    def extract_text(self, file_path: str, content_type: str) -> str:
        try:
            if content_type == "application/pdf":
                from pdfminer.high_level import extract_text as pdf_extract_text
                return pdf_extract_text(file_path)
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
            logger.error(
                "extract_text failed for %s (content_type=%s): %s",
                file_path, content_type, exc, exc_info=True,
            )
            return ""

    def chunk_text(self, content: str, content_type: str = "text/plain") -> List[ChunkResult]:
        paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
        results: List[ChunkResult] = []
        char_cursor = 0
        para_cursor = 0
        overlap_buffer = ""

        for para_idx, para in enumerate(paragraphs):
            para_cursor = char_cursor
            if len(para) <= self._max_chunk_chars:
                text = overlap_buffer + para if overlap_buffer else para
                overlap_buffer = ""
                char_end = char_cursor + len(para)
                results.append(ChunkResult(
                    content=text,
                    metadata=ChunkMetadata(
                        source_type=content_type,
                        char_offset=char_cursor,
                        char_end=char_end,
                        paragraph_index=para_idx,
                        overlap_chars=0,
                    ),
                ))
                char_cursor = char_end
            else:
                if overlap_buffer:
                    results.append(self._make_overlap_chunk(
                        overlap_buffer, content_type, char_cursor, para_idx,
                    ))
                    overlap_buffer = ""
                for i in range(0, len(para), self._max_chunk_chars - self._overlap_chars):
                    chunk_text = para[i : i + self._max_chunk_chars]
                    offset = char_cursor + i
                    results.append(ChunkResult(
                        content=chunk_text,
                        metadata=ChunkMetadata(
                            source_type=content_type,
                            char_offset=offset,
                            char_end=offset + len(chunk_text),
                            paragraph_index=para_idx,
                            overlap_chars=self._overlap_chars if i > 0 else 0,
                        ),
                    ))
                char_cursor += len(para)

            para_cursor += len(para)

        if overlap_buffer:
            results.append(self._make_overlap_chunk(
                overlap_buffer, content_type, char_cursor, len(paragraphs) - 1,
            ))

        return results

    async def create_embeddings(self, chunks: List[ChunkResult]) -> List[EmbeddingResult]:
        texts = [c.content for c in chunks]
        if not texts:
            return []

        try:
            provider = get_ai_provider()
            batch_size = 64
            all_results: List[EmbeddingResult] = []
            for i in range(0, len(texts), batch_size):
                batch = texts[i : i + batch_size]
                results = await provider.embed(batch)
                all_results.extend(results)
            return all_results
        except Exception as exc:
            logger.error("Embedding generation failed: %s", exc, exc_info=True)
            dim = 1536
            logger.warning("Falling back to zero-vector embeddings (dim=%d)", dim)
            return [
                EmbeddingResult(
                    embedding=[0.0] * dim,
                    model="fallback",
                    provider="none",
                    token_count=None,
                )
                for _ in chunks
            ]

    async def process(self, file_path: str, content_type: str) -> ProcessedDocument:
        text = self.extract_text(file_path, content_type)
        if not text or len(text.strip()) < 50:
            raise ValueError("Insufficient extractable content (fewer than 50 chars)")

        chunks = self.chunk_text(text, content_type)
        embeddings = await self.create_embeddings(chunks)

        return ProcessedDocument(
            chunks=chunks,
            embeddings=embeddings,
            total_chars=len(text),
        )

    def _make_overlap_chunk(
        self,
        text: str,
        content_type: str,
        offset: int,
        para_idx: int,
    ) -> ChunkResult:
        return ChunkResult(
            content=text,
            metadata=ChunkMetadata(
                source_type=content_type,
                char_offset=offset,
                char_end=offset + len(text),
                paragraph_index=para_idx,
                overlap_chars=0,
            ),
        )
