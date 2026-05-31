"""
Concept Mapper Agent: Extracts key concepts and relationships from document content.

Uses the AI provider abstraction layer (ADR-010) for inference.
"""

import json
import uuid
from typing import Any, Dict
from shared.ai.base import get_ai_provider
from .base import BaseAgent


class ConceptMapperAgent(BaseAgent):
    name = "concept_mapper"
    description = "Extracts key concepts and their relationships from the document"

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

        prompt = f"""You are an expert educational content analyst. Your task is to extract key concepts and their relationships from the following document for a {target_audience} audience.

DOCUMENT:
{combined_text}

Identify:
1. Main concepts (3-5 key ideas)
2. Relationships between concepts (prerequisite, application, example, etc.)
3. Important keywords and terminology

Respond in JSON format:
{{
  "main_concepts": [
    {{"id": "concept_1", "name": "Concept Name", "description": "Brief description"}}
  ],
  "relationships": [
    {{"from": "concept_1", "to": "concept_2", "type": "prerequisite"}}
  ],
  "keywords": ["keyword1", "keyword2"]
}}"""

        provider = get_ai_provider()
        response = await provider.chat([{"role": "user", "content": prompt}])

        try:
            result = json.loads(response)
        except json.JSONDecodeError:
            # Don't manufacture fake concept data — surface the failure so the
            # caller can mark this turn as errored rather than storing junk.
            raise RuntimeError(
                f"ConceptMapperAgent: LLM did not return valid JSON. "
                f"Raw response (first 200 chars): {response[:200]!r}"
            )

        concepts = result.get("main_concepts", [])
        relationships = result.get("relationships", [])

        return {
            "concepts": result,
            "graph": {
                "nodes": concepts,
                "edges": relationships,
            },
            "confidence": 0.85,
            "chunks_processed": len(chunk_texts),
            "tokens_used": len(combined_text) // 4,
        }

    async def validate_input(
        self,
        document_id: uuid.UUID,
        chunk_ids: list[uuid.UUID],
        chunk_texts: list[str],
    ) -> bool:
        return len(chunk_texts) > 0 and any(len(t.strip()) > 10 for t in chunk_texts)
