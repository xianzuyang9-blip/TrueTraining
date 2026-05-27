"""
Quiz Generator Agent: Generates assessment questions from document content.

Uses the AI provider abstraction layer (ADR-010) for inference.
"""

import os
import uuid
from typing import Any, Dict
from .base import BaseAgent
from ..providers.factory import get_provider


class QuizGeneratorAgent(BaseAgent):
    name = "quiz_generator"
    description = "Generates assessment questions from the document content"

    async def run(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID], context: Dict[str, Any]) -> Dict[str, Any]:
        provider = get_provider()
        model = os.getenv("AI_MODEL", "llama3.2")
        target_audience = context.get("target_audience", "general")
        prompt = (
            f"Generate assessment questions from the document content. "
            f"Include multiple-choice questions with varying difficulty. "
            f"Target audience: {target_audience}. "
            f"Document ID: {document_id}"
        )
        output = await provider.complete(prompt, model=model)
        return {
            "questions": output,
            "total_questions": 0,
            "total_points": 0,
            "difficulty_distribution": {},
            "tokens_used": len(output.split()),
            "model_used": model,
            "provider": os.getenv("AI_PROVIDER", "ollama"),
        }

    async def validate_input(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID]) -> bool:
        return len(chunk_ids) > 0
