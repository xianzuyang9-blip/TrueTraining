"""
Quiz Generator Agent: Generates assessment questions from document content.

This agent creates multiple-choice, short-answer, and scenario-based questions.
"""

import uuid
from typing import Any, Dict
from .base import BaseAgent

class QuizGeneratorAgent(BaseAgent):
    name = "quiz_generator"
    description = "Generates assessment questions from the document content"
    
    async def run(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID], chunk_texts: list[str], context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Generate assessment questions using LLM.
        
        Args:
            document_id: The UUID of the document being analyzed.
            chunk_ids: List of UUIDs of chunks to process.
            chunk_texts: List of actual chunk text content.
            context: Additional context including target_audience.
        """
        from shared.ai.base import get_ai_provider
        
        target_audience = context.get("target_audience", "general")
        combined_text = "\n\n".join(chunk_texts[:5])
        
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
        
        import json
        try:
            result = json.loads(response)
        except:
            result = {
                "questions": [{
                    "id": "q1",
                    "type": "mcq",
                    "question": "Analysis pending - unable to generate questions",
                    "options": ["Option A", "Option B", "Option C", "Option D"],
                    "correct_answer": "Option B",
                    "explanation": response[:200],
                    "difficulty": "beginner",
                    "points": 10,
                }]
            }
        
        questions = result.get("questions", [])
        
        return {
            "questions": questions,
            "total_questions": len(questions),
            "total_points": sum(q.get("points", 10) for q in questions),
            "difficulty_distribution": {
                "beginner": sum(1 for q in questions if q.get("difficulty") == "beginner"),
                "intermediate": sum(1 for q in questions if q.get("difficulty") == "intermediate"),
                "advanced": sum(1 for q in questions if q.get("difficulty") == "advanced"),
            },
            "tokens_used": len(combined_text) // 4,
        }
    
    async def validate_input(self, document_id: uuid.UUID, chunk_ids: list[uuid.UUID], chunk_texts: list[str]) -> bool:
        """Basic validation: document must have sufficient content for quiz generation."""
        if len(chunk_texts) == 0:
            return False
        total_chars = sum(len(t) for t in chunk_texts)
        return total_chars > 100