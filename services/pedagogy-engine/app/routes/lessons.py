"""
Pedagogy Engine Routes - API Endpoints for Lesson Generation.

FIX(P4-B): _generate_lessons now calls the configured AI provider to
produce lesson content grounded in the actual curriculum modules.
Previously generated 3 identical hardcoded lessons for every request.

Request body extended with optional `modules` field (list of
{title, objectives, difficulty} dicts from curriculum-engine). If omitted,
falls back to placeholder generation for backwards compatibility.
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
from ..models.lesson_set import LessonSet
from ..models.lesson import Lesson

logger = logging.getLogger(__name__)
router = APIRouter()


# =============================================================
# Pydantic Schemas
# =============================================================

class ModuleInput(BaseModel):
    """Curriculum module descriptor for lesson generation context."""
    module_id: Optional[uuid.UUID] = None
    title: str
    objectives: List[str] = []
    difficulty: str = "intermediate"


class LessonSetRequest(BaseModel):
    curriculum_id: uuid.UUID
    module_ids: Optional[List[uuid.UUID]] = Field(default=None, description="Specific modules to generate lessons for.")
    # FIX(P4-B): pass module content to avoid cross-service HTTP
    modules: Optional[List[ModuleInput]] = Field(default=None, description="Module descriptors from curriculum-engine")


class LessonSetCreateResponse(BaseModel):
    id: uuid.UUID
    curriculum_id: uuid.UUID
    status: str
    lessons_count: int
    model_config = ConfigDict(from_attributes=True)


class LessonOut(BaseModel):
    id: uuid.UUID
    lesson_set_id: uuid.UUID
    module_id: uuid.UUID
    title: str
    content: dict
    estimated_read_time_minutes: Optional[int] = None
    model_config = ConfigDict(from_attributes=True)


class LessonSetOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    curriculum_id: uuid.UUID
    status: str
    lessons: List[LessonOut]
    created_at: str
    updated_at: str
    model_config = ConfigDict(from_attributes=True)


# =============================================================
# Routes
# =============================================================

@router.post("/lessons", response_model=LessonSetCreateResponse, status_code=status.HTTP_201_CREATED, tags=["lessons"])
async def create_lessons(
    request: LessonSetRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate lessons for a curriculum.

    Pass `modules` in the request body for content-grounded generation.
    Each module entry should include title, objectives, and difficulty.
    """
    lesson_set_id = uuid.uuid4()
    stmt = insert(LessonSet).values(
        id=lesson_set_id,
        tenant_id=tenant_id,
        curriculum_id=request.curriculum_id,
        status="queued",
    )
    await db.execute(stmt)
    await db.commit()

    lessons_count = await _generate_lessons(
        lesson_set_id=lesson_set_id,
        tenant_id=tenant_id,
        curriculum_id=request.curriculum_id,
        module_inputs=request.modules,
        db=db,
    )

    return LessonSetCreateResponse(
        id=lesson_set_id,
        curriculum_id=request.curriculum_id,
        status="completed",
        lessons_count=lessons_count,
    )


async def _generate_lessons(
    lesson_set_id: uuid.UUID,
    tenant_id: uuid.UUID,
    curriculum_id: uuid.UUID,
    module_inputs: Optional[List[ModuleInput]],
    db: AsyncSession,
) -> int:
    """
    FIX(P4-B): generate lessons via LLM if module content is provided.
    Falls back to placeholder if no module data is available.
    """
    if module_inputs:
        lessons = await _llm_generate_lessons(module_inputs)
    else:
        logger.warning(
            "lesson_set %s: no modules provided — using placeholder lessons. "
            "Pass modules list for content-grounded generation.",
            lesson_set_id,
        )
        lessons = _placeholder_lessons()

    for lesson_data in lessons:
        lesson_id = uuid.uuid4()
        stmt = insert(Lesson).values(
            id=lesson_id,
            lesson_set_id=lesson_set_id,
            tenant_id=tenant_id,
            module_id=lesson_data["module_id"],
            title=lesson_data["title"],
            content=lesson_data["content"],
            estimated_read_time_minutes=lesson_data.get("estimated_read_time_minutes", 10),
        )
        await db.execute(stmt)

    await db.execute(
        update(LessonSet)
        .where(LessonSet.id == lesson_set_id)
        .values(status="completed")
    )
    await db.commit()

    return len(lessons)


async def _llm_generate_lessons(module_inputs: List[ModuleInput]) -> List[dict]:
    """Call LLM to generate one lesson per module."""
    provider = get_ai_provider()
    lessons = []

    for module in module_inputs:
        objectives_str = "\n".join(f"  - {o}" for o in module.objectives) if module.objectives else "  - (see module title)"
        prompt = f"""You are an expert instructional designer. Create a detailed lesson for the following curriculum module.

MODULE: {module.title}
DIFFICULTY: {module.difficulty}
LEARNING OBJECTIVES:
{objectives_str}

Generate comprehensive lesson content that directly addresses the objectives.

Respond ONLY with valid JSON:
{{
  "title": "Lesson title",
  "explanation": "Clear, detailed explanation of the topic (3-5 paragraphs)",
  "examples": ["Concrete example 1", "Concrete example 2"],
  "key_points": ["Key takeaway 1", "Key takeaway 2", "Key takeaway 3"],
  "estimated_read_time_minutes": 12
}}"""

        try:
            response = await provider.chat([{"role": "user", "content": prompt}])
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("```")[1]
                if clean.startswith("json"):
                    clean = clean[4:]
            result = json.loads(clean)
            lessons.append({
                "module_id": module.module_id or uuid.uuid4(),
                "title": result.get("title", module.title),
                "content": {
                    "explanation": result.get("explanation", ""),
                    "examples": result.get("examples", []),
                    "key_points": result.get("key_points", []),
                    "visual_aids": [],
                },
                "estimated_read_time_minutes": result.get("estimated_read_time_minutes", 10),
            })
        except Exception as exc:
            logger.warning("LLM lesson generation failed for module '%s' (%s), using placeholder.", module.title, exc)
            lessons.append(_placeholder_lesson_for_module(module))

    return lessons


def _placeholder_lesson_for_module(module: ModuleInput) -> dict:
    return {
        "module_id": module.module_id or uuid.uuid4(),
        "title": module.title,
        "content": {
            "explanation": f"This lesson covers {module.title}.",
            "examples": ["Example 1", "Example 2"],
            "key_points": [o for o in module.objectives] or ["Key point 1", "Key point 2"],
            "visual_aids": [],
        },
        "estimated_read_time_minutes": 10,
    }


def _placeholder_lessons() -> List[dict]:
    return [
        {
            "module_id": uuid.uuid4(),
            "title": "Introduction to the Topic",
            "content": {
                "explanation": "This lesson introduces the fundamental concepts of the topic.",
                "examples": ["Example 1: A simple scenario.", "Example 2: A real-world application."],
                "key_points": ["Primary objective", "Underlying principle", "Common misconceptions"],
                "visual_aids": [],
            },
            "estimated_read_time_minutes": 10,
        },
        {
            "module_id": uuid.uuid4(),
            "title": "Core Concepts Deep Dive",
            "content": {
                "explanation": "A deeper exploration of core concepts and their interconnections.",
                "examples": ["Example 1: Complex scenario.", "Example 2: Step-by-step breakdown."],
                "key_points": ["Relationship between concepts", "Practical application", "Advanced techniques"],
                "visual_aids": [],
            },
            "estimated_read_time_minutes": 15,
        },
        {
            "module_id": uuid.uuid4(),
            "title": "Advanced Applications",
            "content": {
                "explanation": "Advanced applications and real-world use cases.",
                "examples": ["Industry case study", "Complex problem walkthrough"],
                "key_points": ["Scaling solutions", "Common pitfalls", "Best practices"],
                "visual_aids": [],
            },
            "estimated_read_time_minutes": 12,
        },
    ]


@router.get("/lessons/{lesson_set_id}", response_model=LessonSetOut, tags=["lessons"])
async def get_lesson_set(
    lesson_set_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the generated lessons for a curriculum."""
    result = await db.execute(
        select(LessonSet).where(
            LessonSet.id == lesson_set_id,
            LessonSet.tenant_id == tenant_id,
        )
    )
    lesson_set = result.scalar_one_or_none()
    if not lesson_set:
        raise HTTPException(status_code=404, detail="Lesson set not found")

    lessons_result = await db.execute(
        select(Lesson)
        .where(Lesson.lesson_set_id == lesson_set_id)
        .order_by(Lesson.created_at)
    )
    lessons = lessons_result.scalars().all()

    return LessonSetOut(
        id=lesson_set.id,
        tenant_id=lesson_set.tenant_id,
        curriculum_id=lesson_set.curriculum_id,
        status=lesson_set.status,
        lessons=[
            LessonOut(
                id=l.id,
                lesson_set_id=l.lesson_set_id,
                module_id=l.module_id,
                title=l.title,
                content=l.content,
                estimated_read_time_minutes=l.estimated_read_time_minutes,
            )
            for l in lessons
        ],
        created_at=lesson_set.created_at.isoformat(),
        updated_at=lesson_set.updated_at.isoformat(),
    )
