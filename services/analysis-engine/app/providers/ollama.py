"""
ADR-010: Ollama adapter — Phase 1 default AI provider.

Uses the Ollama REST API (http://ollama:11434) for local/self-hosted
inference. No API keys required. Supports complete, embed, and
stream via Ollama's /api/generate, /api/embeddings, and /api/generate
(streaming) endpoints.
"""

from __future__ import annotations

import json
import logging
from typing import AsyncIterator

import httpx

from .base import BaseProvider

logger = logging.getLogger(__name__)


class OllamaProvider(BaseProvider):

    def __init__(self, base_url: str = "http://ollama:11434", timeout: float = 120.0):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=5),
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def complete(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        **kwargs,
    ) -> str:
        client = self._get_client()
        try:
            resp = await client.post(
                "/api/generate",
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": temperature,
                        "num_predict": max_tokens,
                    },
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("response", "")
        except httpx.HTTPError as exc:
            logger.error("Ollama complete failed: %s", exc)
            raise

    async def embed(
        self,
        text: str,
        *,
        model: str,
        **kwargs,
    ) -> list[float]:
        client = self._get_client()
        try:
            resp = await client.post(
                "/api/embeddings",
                json={"model": model, "prompt": text},
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("embedding", [])
        except httpx.HTTPError as exc:
            logger.error("Ollama embed failed: %s", exc)
            raise

    async def stream(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        **kwargs,
    ) -> AsyncIterator[str]:
        client = self._get_client()
        try:
            async with client.stream(
                "POST",
                "/api/generate",
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": True,
                    "options": {
                        "temperature": temperature,
                        "num_predict": max_tokens,
                    },
                },
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    token = chunk.get("response", "")
                    if token:
                        yield token
        except httpx.HTTPError as exc:
            logger.error("Ollama stream failed: %s", exc)
            raise
