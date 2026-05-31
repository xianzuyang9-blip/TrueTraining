"""
ADR-003 / ADR-010: AI Provider Abstraction Layer — base interface.

All LLM adapters implement this three-method contract:
  complete() → single completion string
  embed()    → embedding vector
  stream()   → async iterator of completion tokens
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import AsyncIterator


class BaseProvider(ABC):

    @abstractmethod
    async def complete(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        **kwargs,
    ) -> str:
        """Return a single completion string."""
        ...

    @abstractmethod
    async def embed(
        self,
        text: str,
        *,
        model: str,
        **kwargs,
    ) -> list[float]:
        """Return an embedding vector."""
        ...

    @abstractmethod
    async def stream(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        **kwargs,
    ) -> AsyncIterator[str]:
        """Yield completion tokens as they arrive."""
        ...
