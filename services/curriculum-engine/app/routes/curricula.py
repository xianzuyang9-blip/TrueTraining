"""
Curriculum Engine Routes - API Endpoints for Curriculum Generation.

FIX(P4-B): _generate_curriculum_modules now calls the configured AI provider
(get_ai_provider().chat()) to produce modules grounded in the source document
analysis. Previously generated 3 identical hardcoded modules regardless of
content — every curriculum was the same boilerplate.

Request body extended with optional `analysis_summary` and `key_topics`
fields. If omitted, falls back to placeholder generation so existing
non-pipeline callers keep working.

Follows the SummarizerAgent pattern exactly:
  1. Build structured prompt with source content
  2. Call provider.chat()
  3. json.loads(response) with a safe fallback for malformed JSON
  4. Persist parsed modules to DB
"""

import json
import logging
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.ai.base import get_ai_provider
from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id
from ..models.curriculum import Curriculum
from ..models.module import Module

logger = logging.getLogger(__name__)
router = APIRouter()


# =============================================================
# Pydantic Schemas
# =============================================================

class CurriculumRequest(BaseModel):
    source_analysis_id: uuid.UUID
    target_audience: str = Field(default="general", description="beginner|intermediate|advanced|general")
    duration_hours: Optional[int] = Field(default=None, description="Target total duration in hours")
    # FIX(P4-B): content fields — pass analysis results directly to avoid
    # a cross-service HTTP round-trip. Optional for backwards compatibility.
    analysis_summary: Optional[str] = Field(default=None, description="Document summary from analysis-engine")
    key_topics: Optional[List[str]] = Field(default=None, description="Key topics extracted by analysis-engine")


class CurriculumCreateResponse(BaseModel):
    id: uuid.UUID
    source_analysis_id: uuid.UUID
    status: str
    title: str
    model_config = ConfigDict(from_attributes=True)


class ModuleOut(BaseModel):
    id: uuid.UUID
    curriculum_id: uuid.UUID
    title: str
    description: Optional[str] = None
    objectives: List[str]
    difficulty: str
    prerequisites: List[uuid.UUID]
    estimated_duration_minutes: Optional[int] = None
    order_index: int
    model_config = ConfigDict(from_attributes=True)


class CurriculumOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    source_analysis_id: uuid.UUID
    title: str
    description: Optional[str] = None
    target_audience: str
    status: str
    modules: List[ModuleOut]
    created_at: str
    updated_at: str
    model_config = ConfigDict(from_attributes=True)


# =============================================================
# Routes
# =============================================================

@router.post("/curricula", response_model=CurriculumCreateResponse, status_code=status.HTTP_201_CREATED, tags=["curricula"])
async def create_curriculum(
    request: CurriculumRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate a curriculum from a document analysis.

    Pass `analysis_summary` and `key_topics` in the request body to get
    content-grounded modules. If omitted, falls back to placeholder generation.
    """
    # Derive title from summary or fallback
    if request.analysis_summary:
        first_sentence = request.analysis_summary.split(".")[0][:80]
        title = f"Curriculum: {first_sentence}"
    else:
        title = f"Curriculum for Analysis {request.source_analysis_id}"

    curriculum_id = uuid.uuid4()
    stmt = insert(Curriculum).values(
        id=curriculum_id,
        tenant_id=tenant_id,
        source_analysis_id=request.source_analysis_id,
        title=title,
        target_audience=request.target_audience,
        status="queued",
    )
    await db.execute(stmt)
    await db.commit()

    await _generate_curriculum_modules(
        curriculum_id=curriculum_id,
        tenant_id=tenant_id,
        target_audience=request.target_audience,
        target_duration_hours=request.duration_hours,
        analysis_summary=request.analysis_summary,
        key_topics=request.key_topics,
        db=db,
    )

    return CurriculumCreateResponse(
        id=curriculum_id,
        source_analysis_id=request.source_analysis_id,
        status="completed",
        title=title,
    )


async def _generate_curriculum_modules(
    curriculum_id: uuid.UUID,
    tenant_id: uuid.UUID,
    target_audience: str,
    target_duration_hours: Optional[int],
    analysis_summary: Optional[str],
    key_topics: Optional[List[str]],
    db: AsyncSession,
):
    """
    FIX(P4-B): generate modules via LLM if analysis content is provided.
    Falls back to placeholder if no content is available.
    """
    if analysis_summary:
        modules = await _llm_generate_modules(
            analysis_summary=analysis_summary,
            key_topics=key_topics or [],
            target_audience=target_audience,
            target_duration_hours=target_duration_hours,
        )
    else:
        logger.warning(
            "curriculum %s: no analysis_summary provided — using placeholder modules. "
            "Pass analysis_summary and key_topics for content-grounded generation.",
            curriculum_id,
        )
        modules = _placeholder_modules(target_duration_hours)

    for module_data in modules:
        module_id = uuid.uuid4()
        stmt = insert(Module).values(
            id=module_id,
            curriculum_id=curriculum_id,
            tenant_id=tenant_id,
            title=module_data["title"],
            description=module_data.get("description", ""),
            objectives=module_data.get("objectives", []),
            difficulty=module_data.get("difficulty", "intermediate"),
            prerequisites=module_data.get("prerequisites", []),
            estimated_duration_minutes=module_data.get("estimated_duration_minutes", 30),
            order_index=module_data.get("order_index", 1),
        )
        await db.execute(stmt)

    await db.execute(
        update(Curriculum)
        .where(Curriculum.id == curriculum_id)
        .values(status="completed")
    )
    await db.commit()


async def _llm_generate_modules(
    analysis_summary: str,
    key_topics: List[str],
    target_audience: str,
    target_duration_hours: Optional[int],
) -> List[dict]:
    """Call LLM to generate curriculum modules from analysis content."""
    duration_hint = ""
    if target_duration_hours:
        duration_hint = f"\nTarget total duration: {target_duration_hours} hours. Scale module durations accordingly."

    topics_str = ", ".join(key_topics) if key_topics else "(see summary)"

    prompt = f"""You are an expert curriculum designer. Generate a structured learning curriculum based on the following document analysis.

ANALYSIS SUMMARY:
{analysis_summary}

KEY TOPICS: {topics_str}
TARGET AUDIENCE: {target_audience}{duration_hint}

Generate a curriculum with 3-7 modules that logically progress from foundational to advanced concepts.
Each module should map directly to content in the analysis.

Respond ONLY with valid JSON in this exact format:
{{
  "modules": [
    {{
      "title": "Module title based on actual content",
      "description": "What this module covers",
      "objectives": ["Specific measurable objective 1", "Objective 2"],
      "difficulty": "beginner",
      "estimated_duration_minutes": 30,
      "order_index": 1
    }}
  ]
}}"""

    provider = get_ai_provider()
    try:
        response = await provider.chat([{"role": "user", "content": prompt}])
        # Strip markdown code fences if present
        clean = response.strip()
        if clean.startswith("```"):
            clean = clean.split("```")[1]
            if clean.startswith("json"):
                clean = clean[4:]
        result = json.loads(clean)
        modules = result.get("modules", [])
        if not modules:
            raise ValueError("LLM returned empty modules list")
        # Normalise prerequisites — LLM sometimes returns integers (indices), we want []
        for i, m in enumerate(modules):
            m["prerequisites"] = []
            m.setdefault("order_index", i + 1)
        return modules
    except Exception as exc:
        logger.warning(
            "LLM curriculum generation failed (%s), falling back to placeholder.", exc
        )
        return _placeholder_modules(None)


def _placeholder_modules(target_duration_hours: Optional[int]) -> List[dict]:
    modules = [
        {"title": "Introduction to the Topic", "description": "Overview of key concepts.",
         "objectives": ["Understand the scope", "Identify key terminology"],
         "difficulty": "beginner", "prerequisites": [], "estimated_duration_minutes": 30, "order_index": 1},
        {"title": "Core Concepts", "description": "Deep dive into fundamentals.",
         "objectives": ["Explain core principles", "Apply concepts to examples"],
         "difficulty": "intermediate", "prerequisites": [], "estimated_duration_minutes": 60, "order_index": 2},
        {"title": "Advanced Applications", "description": "Real-world use cases.",
         "objectives": ["Analyse complex scenarios", "Design solutions"],
         "difficulty": "advanced", "prerequisites": [], "estimated_duration_minutes": 45, "order_index": 3},
    ]
    if target_duration_hours:
        total = sum(m["estimated_duration_minutes"] for m in modules)
        target = target_duration_hours * 60
        if total > 0:
            scale = target / total
            for m in modules:
                m["estimated_duration_minutes"] = int(m["estimated_duration_minutes"] * scale)
    return modules


@router.get("/curricula/{curriculum_id}", response_model=CurriculumOut, tags=["curricula"])
async def get_curriculum(
    curriculum_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the generated curriculum with all modules."""
    result = await db.execute(
        select(Curriculum).where(
            Curriculum.id == curriculum_id,
            Curriculum.tenant_id == tenant_id,
        )
    )
    curriculum = result.scalar_one_or_none()
    if not curriculum:
        raise HTTPException(status_code=404, detail="Curriculum not found")

    modules_result = await db.execute(
        select(Module)
        .where(Module.curriculum_id == curriculum_id)
        .order_by(Module.order_index)
    )
    modules = modules_result.scalars().all()

    return CurriculumOut(
        id=curriculum.id,
        tenant_id=curriculum.tenant_id,
        source_analysis_id=curriculum.source_analysis_id,
        title=curriculum.title,
        description=curriculum.description,
        target_audience=curriculum.target_audience,
        status=curriculum.status,
        modules=[
            ModuleOut(
                id=m.id,
                curriculum_id=m.curriculum_id,
                title=m.title,
                description=m.description,
                objectives=m.objectives,
                difficulty=m.difficulty,
                prerequisites=m.prerequisites,
                estimated_duration_minutes=m.estimated_duration_minutes,
                order_index=m.order_index,
            )
            for m in modules
        ],
        created_at=curriculum.created_at.isoformat(),
        updated_at=curriculum.updated_at.isoformat(),
    )
