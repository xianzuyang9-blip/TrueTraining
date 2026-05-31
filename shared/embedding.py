"""
shared/embedding.py

Shared embedding abstraction for Phase 1.
Uses Ollama /api/embeddings endpoint by default.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


class Embedder:
    async def embed(self, text: str, *, model: str = "nomic-embed-text") -> list[float]:
        base_url = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f"{base_url}/api/embeddings",
                    json={"model": model, "prompt": text},
                )
                resp.raise_for_status()
                data = resp.json()
                return data.get("embedding", [])
        except httpx.HTTPError as exc:
            logger.warning("Ollama embedding failed, returning zero vector: %s", exc)
            return [0.0] * 1536


_instance: Optional[Embedder] = None


def get_embedder() -> Embedder:
    global _instance
    if _instance is None:
        _instance = Embedder()
    return _instance
