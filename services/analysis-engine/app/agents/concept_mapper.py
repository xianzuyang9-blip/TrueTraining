"""
Concept Mapper Agent: Extracts key concepts and relationships from document content.

Uses the AI provider abstraction layer (ADR-010) for inference.
"""

import os
import uuid
from typing import Any, Dict
from .base import BaseAgent
from ..providers.factory import get_provider


class ConceptMapperAgent(BaseAgent):
    name = "concept_mapper"
    description = "Extracts key concepts and their relationships from the document"

    async def run(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID], context: Dict[str, Any]) -> Dict[str, Any]:
        provider = get_provider()
        model = os.getenv("AI_MODEL", "llama3.2")
        prompt = (
            f"Analyze the document content and extract key concepts and their relationships. "
            f"Return a structured list of main concepts with descriptions and how they relate to each other. "
            f"Document ID: {document_id}"
        )
        output = await provider.complete(prompt, model=model)
        return {
            "concepts": output,
            "graph": {"nodes": [], "edges": []},
            "confidence": 1.0,
            "tokens_used": len(output.split()),
            "model_used": model,
            "provider": os.getenv("AI_PROVIDER", "ollama"),
        }

    async def validate_input(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID]) -> bool:
        return len(chunk_ids) > 0
