from __future__ import annotations

import logging
import os
from typing import List, Optional

import httpx

from .base import AIProvider, EmbeddingResult

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = "text-embedding-3-small"
_DEFAULT_DIMENSIONS = 1536
_API_BASE = "https://api.openai.com/v1"


class OpenAIProvider(AIProvider):
    name: str = "openai"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        dimensions: int = _DEFAULT_DIMENSIONS,
        api_base: str = _API_BASE,
        chat_model: Optional[str] = None,
    ) -> None:
        self._api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self._model = model or os.getenv("OPENAI_EMBEDDING_MODEL", _DEFAULT_MODEL)
        self._dimensions = dimensions
        self._api_base = api_base.rstrip("/")
        self._chat_model = chat_model or os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")

    @property
    def model_name(self) -> str:
        return self._chat_model

    async def embed(self, texts: List[str]) -> List[EmbeddingResult]:
        if not texts:
            return []

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict = {
            "model": self._model,
            "input": texts,
            "encoding_format": "float",
        }
        if "text-embedding-3" in self._model:
            payload["dimensions"] = self._dimensions

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{self._api_base}/embeddings",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        results: List[EmbeddingResult] = []
        for item in data["data"]:
            usage = data.get("usage", {})
            results.append(
                EmbeddingResult(
                    embedding=item["embedding"],
                    model=data.get("model", self._model),
                    provider=self.name,
                    token_count=usage.get("total_tokens"),
                )
            )
        return results

    async def embed_single(self, text: str) -> EmbeddingResult:
        results = await self.embed([text])
        return results[0]

    async def complete(self, prompt: str, **kwargs) -> str:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._chat_model,
            "messages": [{"role": "user", "content": prompt}],
            **kwargs
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self._api_base}/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"]

    async def chat(self, messages: List[dict], **kwargs) -> str:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._chat_model,
            "messages": messages,
            **kwargs
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self._api_base}/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"]
