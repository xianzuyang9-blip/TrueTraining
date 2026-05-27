"""
ADR-010: Provider factory — resolves the correct adapter at startup.

Provider is selected via the AI_PROVIDER environment variable.
Default is 'ollama' (Phase 1).
"""

from __future__ import annotations

import os

from .base import BaseProvider


def get_provider() -> BaseProvider:
    name = os.getenv("AI_PROVIDER", "ollama")
    if name == "ollama":
        from .ollama import OllamaProvider
        return OllamaProvider(base_url=os.getenv("OLLAMA_BASE_URL", "http://ollama:11434"))
    if name == "openai":
        raise NotImplementedError("OpenAI provider is Phase 2. Set AI_PROVIDER=ollama.")
    if name == "anthropic":
        raise NotImplementedError("Anthropic provider is Phase 2. Set AI_PROVIDER=ollama.")
    raise ValueError(f"Unknown AI_PROVIDER: {name!r}")
