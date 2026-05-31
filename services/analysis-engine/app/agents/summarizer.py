"""
Summarizer Agent: Generates a concise summary of a document using an LLM.

Uses the AI provider abstraction layer (ADR-010) for inference.
"""

import json
import uuid
from typing import Any, Dict
from shared.ai.base import get_ai_provider
from .base import BaseAgent


class SummarizerAgent(BaseAgent):
    name = "summarizer"
    description = "Generates a concise summary of the document content"

    async def run(
        self,
        document_id: uuid.UUID,
        chunk_ids: list[uuid.UUID],
        chunk_texts: list[str],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        target_audience = context.get("target_audience", "general")
        # chunk_texts is already pre-sliced by the orchestrator to max_chunks;
        # we use all provided chunks rather than silently re-truncating here.
        combined_text = "\n\n".join(chunk_texts)

        prompt = f"""You are an expert educational content analyst. Your task is to summarize the following document for a {target_audience} audience.

DOCUMENT:
{combined_text}

Provide a concise summary (200-300 words) that captures:
1. The main topic and purpose
2. Key concepts covered
3. Important takeaways

Respond in JSON format:
{{
  "summary": "your summary here",
  "key_topics": ["topic1", "topic2", "topic3"],
  "confidence": 0.95
}}"""

        provider = get_ai_provider()
        response = await provider.chat([{"role": "user", "content": prompt}])

        try:
            result = json.loads(response)
        except json.JSONDecodeError:
            result = {
                "summary": response,
                "key_topics": ["analysis pending"],
                "confidence": 0.5,
            }

        return {
            "summary": result.get("summary", response),
            "word_count": len(result.get("summary", "").split()),
            "key_topics": result.get("key_topics", []),
            "confidence": result.get("confidence", 0.5),
            "chunks_processed": len(chunk_texts),
            "model_used": provider.name,
        }

    async def validate_input(
        self,
        document_id: uuid.UUID,
        chunk_ids: list[uuid.UUID],
        chunk_texts: list[str],
    ) -> bool:
        return len(chunk_texts) > 0 and any(len(t.strip()) > 10 for t in chunk_texts)
