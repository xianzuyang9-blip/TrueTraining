"""
Ollama AI Provider — local inference via Ollama's native API.

Ollama exposes two relevant endpoints:
  POST /api/chat       — chat-style completion (messages format)
  POST /api/embeddings — text embeddings

We call the native API directly rather than the OpenAI-compat shim
(/v1/chat/completions) because the native API is more stable across
Ollama versions and doesn't require a dummy API key.

Usage (via get_ai_provider()):
  AI_PROVIDER=ollama
  OLLAMA_BASE_URL=http://ollama:11434   # default; matches docker-compose
  AI_MODEL=llama3.2                    # or any pulled model name
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional

import httpx

from .base import AIProvider, EmbeddingResult

logger = logging.getLogger(__name__)

_DEFAULT_CHAT_MODEL = "llama3.2"
_DEFAULT_EMBED_MODEL = "nomic-embed-text"


class OllamaProvider(AIProvider):
    """AI provider backed by a local Ollama instance."""

    name: str = "ollama"

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        embed_model: Optional[str] = None,
        timeout: float = 120.0,
    ) -> None:
        self._base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")).rstrip("/")
        self._chat_model = model or os.getenv("AI_MODEL", _DEFAULT_CHAT_MODEL)
        self._embed_model = embed_model or os.getenv("DEFAULT_EMBEDDING_MODEL", _DEFAULT_EMBED_MODEL)
        self._timeout = timeout

    @property
    def model_name(self) -> str:
        return self._chat_model

    # ------------------------------------------------------------------
    # Embeddings
    # ------------------------------------------------------------------

    async def embed(self, texts: List[str]) -> List[EmbeddingResult]:
        if not texts:
            return []

        results: List[EmbeddingResult] = []
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for text in texts:
                resp = await client.post(
                    f"{self._base_url}/api/embeddings",
                    json={"model": self._embed_model, "prompt": text},
                )
                resp.raise_for_status()
                data = resp.json()
                results.append(
                    EmbeddingResult(
                        embedding=data["embedding"],
                        model=self._embed_model,
                        provider=self.name,
                        token_count=None,  # Ollama /api/embeddings does not return token counts
                    )
                )
        return results

    async def embed_single(self, text: str) -> EmbeddingResult:
        results = await self.embed([text])
        return results[0]

    # ------------------------------------------------------------------
    # Text + Chat completion
    # ------------------------------------------------------------------

    async def complete(self, prompt: str, **kwargs) -> str:
        """Single-turn completion — wraps prompt as a user message."""
        return await self.chat([{"role": "user", "content": prompt}], **kwargs)

    async def chat(self, messages: List[dict], **kwargs) -> str:
        """
        Chat completion via POST /api/chat.

        Ollama returns a streaming or non-streaming response depending on
        the `stream` field. We request stream=False for simplicity.
        """
        payload = {
            "model": self._chat_model,
            "messages": messages,
            "stream": False,
            **kwargs,
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/api/chat",
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        # Ollama non-streaming response: {"message": {"role": "assistant", "content": "..."}}
        return data["message"]["content"]
