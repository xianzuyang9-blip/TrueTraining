from __future__ import annotations

import logging
import os
from typing import List, Optional

import httpx

from .base import AIProvider, EmbeddingResult

logger = logging.getLogger(__name__)

_DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
_DEFAULT_CHAT_MODEL = "claude-3-5-sonnet-20241022"
_DEFAULT_DIMENSIONS = 1536
_OPENAI_API_BASE = "https://api.openai.com/v1"
_ANTHROPIC_API_BASE = "https://api.anthropic.com/v1"


class AnthropicProvider(AIProvider):
    name: str = "anthropic"

    def __init__(
        self,
        api_key: Optional[str] = None,
        chat_model: Optional[str] = None,
        api_base: str = _ANTHROPIC_API_BASE,
    ) -> None:
        self._api_key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
        self._chat_model = chat_model or os.getenv("ANTHROPIC_CHAT_MODEL", _DEFAULT_CHAT_MODEL)
        self._api_base = api_base.rstrip("/")
        self._embedding_api_key = os.getenv("OPENAI_API_KEY", "")
        self._embedding_model = os.getenv("OPENAI_EMBEDDING_MODEL", _DEFAULT_EMBEDDING_MODEL)
        self._dimensions = _DEFAULT_DIMENSIONS

    @property
    def model_name(self) -> str:
        return self._chat_model

    async def embed(self, texts: List[str]) -> List[EmbeddingResult]:
        if not texts:
            return []

        headers = {
            "Authorization": f"Bearer {self._embedding_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._embedding_model,
            "input": texts,
            "encoding_format": "float",
            "dimensions": self._dimensions,
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{_OPENAI_API_BASE}/embeddings",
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
                    model=data.get("model", self._embedding_model),
                    provider="openai",
                    token_count=usage.get("total_tokens"),
                )
            )
        return results

    async def embed_single(self, text: str) -> EmbeddingResult:
        results = await self.embed([text])
        return results[0]

    async def complete(self, prompt: str, **kwargs) -> str:
        messages = [{"role": "user", "content": prompt}]
        return await self.chat(messages, **kwargs)

    async def chat(self, messages: List[dict], **kwargs) -> str:
        headers = {
            "x-api-key": self._api_key,
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        
        system_message = ""
        filtered_messages = []
        for msg in messages:
            if msg["role"] == "system":
                system_message = msg["content"]
            else:
                filtered_messages.append(msg)

        payload = {
            "model": self._chat_model,
            "max_tokens": kwargs.get("max_tokens", 4096),
            "messages": filtered_messages,
        }
        if system_message:
            payload["system"] = system_message

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self._api_base}/messages",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        
        return data["content"][0]["text"]
