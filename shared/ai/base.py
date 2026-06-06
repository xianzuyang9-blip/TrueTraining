from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import List, Optional

from pydantic import BaseModel, Field


class EmbeddingResult(BaseModel):
    embedding: List[float] = Field(..., description="Dense embedding vector")
    model: str = Field(..., description="Model name used for embedding")
    provider: str = Field(..., description="Provider name (e.g. 'openai')")
    token_count: Optional[int] = Field(None, description="Token count for the input text")


class AIProvider(ABC):
    name: str

    @property
    @abstractmethod
    def model_name(self) -> str:
        ...

    @abstractmethod
    async def embed(self, texts: List[str]) -> List[EmbeddingResult]:
        ...

    @abstractmethod
    async def embed_single(self, text: str) -> EmbeddingResult:
        ...

    @abstractmethod
    async def complete(self, prompt: str, **kwargs) -> str:
        """Text completion for non-chat models"""
        ...

    @abstractmethod
    async def chat(self, messages: List[dict], **kwargs) -> str:
        """Chat completion for conversational models"""


_provider_instance: Optional[AIProvider] = None


def get_ai_provider() -> AIProvider:
    """Return the singleton AI provider configured by AI_PROVIDER env var.

    Supported values (case-insensitive):
      ollama     — local Ollama instance (default; matches .env.example)
                   Requires: OLLAMA_BASE_URL, AI_MODEL
      openai     — OpenAI API
                   Requires: OPENAI_API_KEY
                   Optional: OPENAI_CHAT_MODEL, OPENAI_EMBEDDING_MODEL
      anthropic  — Anthropic Claude API
                   Requires: ANTHROPIC_API_KEY
                   Optional: ANTHROPIC_MODEL

    FIX(P4-A): previously raised ValueError for 'ollama' even though the
    .env.example default is AI_PROVIDER=ollama. Every developer running
    the stack with defaults hit this on the first LLM call.
    """
    global _provider_instance
    if _provider_instance is not None:
        return _provider_instance

    provider_name = os.getenv("AI_PROVIDER", "ollama").lower()

    if provider_name == "ollama":
        from .ollama import OllamaProvider
        _provider_instance = OllamaProvider()
    elif provider_name == "openai":
        from .openai import OpenAIProvider
        _provider_instance = OpenAIProvider()
    elif provider_name == "anthropic":
        from .anthropic import AnthropicProvider
        _provider_instance = AnthropicProvider()
    else:
        raise ValueError(
            f"Unknown AI_PROVIDER: {provider_name!r}. "
            "Supported values: 'ollama' (default), 'openai', 'anthropic'"
        )

    return _provider_instance


def reset_ai_provider() -> None:
    """Reset the singleton — used in tests to swap providers between test cases."""
    global _provider_instance
    _provider_instance = None
