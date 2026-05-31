"""
Quiz Generator Agent: Generates assessment questions from document content.

Uses the AI provider abstraction layer (ADR-010) for inference.
"""

import json
import uuid
from typing import Any, Dict
from shared.ai.base import get_ai_provider
from .base import BaseAgent


class QuizGeneratorAgent(BaseAgent):
    name = "quiz_generator"
    description = "Generates assessment questions from the document content"

    async def run(
        self,
        document_id: uuid.UUID,
        chunk_ids: list[uuid.UUID],
        chunk_texts: list[str],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        target_audience = context.get("target_audience", "general")
        # chunk_texts is already pre-sliced by the orchestrator to max_chunks.
        combined_text = "\n\n".join(chunk_texts)

        prompt = f"""You are an expert educational assessment designer. Your task is to generate quiz questions from the following document for a {target_audience} audience.

DOCUMENT:
{combined_text}

Generate 3-5 multiple-choice questions that:
1. Test understanding of key concepts
2. Include plausible distractors
3. Cover different difficulty levels (beginner, intermediate, advanced)
4. Provide clear explanations for correct answers

Respond in JSON format:
{{
  "questions": [
    {{
      "id": "q1",
      "type": "mcq",
      "question": "Your question here?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct_answer": "Option B",
      "explanation": "Why option B is correct",
      "difficulty": "beginner",
      "points": 10
    }}
  ]
}}"""

        provider = get_ai_provider()
        response = await provider.chat([{"role": "user", "content": prompt}])

        try:
            result = json.loads(response)
        except json.JSONDecodeError:
            # Raise so the orchestrator marks this turn as 'failed' rather than
            # storing a synthetic placeholder question that a learner might see.
            raise RuntimeError(
                f"QuizGeneratorAgent: LLM did not return valid JSON. "
                f"Raw response (first 200 chars): {response[:200]!r}"
            )

        questions = result.get("questions", [])
        if not questions:
            raise RuntimeError(
                "QuizGeneratorAgent: LLM returned valid JSON but no questions array."
            )

        return {
            "questions": questions,
            "total_questions": len(questions),
            "total_points": sum(q.get("points", 10) for q in questions),
            "difficulty_distribution": {
                "beginner": sum(1 for q in questions if q.get("difficulty") == "beginner"),
                "intermediate": sum(1 for q in questions if q.get("difficulty") == "intermediate"),
                "advanced": sum(1 for q in questions if q.get("difficulty") == "advanced"),
            },
            "chunks_processed": len(chunk_texts),
            "tokens_used": len(combined_text) // 4,
        }

    async def validate_input(
        self,
        document_id: uuid.UUID,
        chunk_ids: list[uuid.UUID],
        chunk_texts: list[str],
    ) -> bool:
        if len(chunk_texts) == 0:
            return False
        total_chars = sum(len(t) for t in chunk_texts)
        return total_chars > 100
