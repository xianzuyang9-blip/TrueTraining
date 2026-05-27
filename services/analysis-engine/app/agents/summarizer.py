"""
Summarizer Agent: Generates a concise summary of a document.

Uses the AI provider abstraction layer (ADR-010) for inference.
"""

import os
import uuid
from typing import Any, Dict
from .base import BaseAgent
from ..providers.factory import get_provider


class SummarizerAgent(BaseAgent):
    name = "summarizer"
    description = "Generates a concise summary of the document content"

    async def run(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID], context: Dict[str, Any]) -> Dict[str, Any]:
        provider = get_provider()
        model = os.getenv("AI_MODEL", "llama3.2")
        prompt = f"Summarize the following document content concisely, extracting key topics and main points. Document ID: {document_id}"
        output = await provider.complete(prompt, model=model)
        return {
            "summary": output,
            "word_count": len(output.split()),
            "key_topics": [],
            "confidence": 1.0,
            "model_used": model,
            "provider": os.getenv("AI_PROVIDER", "ollama"),
        }

    async def validate_input(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID]) -> bool:
        return len(chunk_ids) > 0
