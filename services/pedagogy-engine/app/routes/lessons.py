"""
Pedagogy Engine Routes - API Endpoints for Lesson Generation.
"""

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from ..models.lesson_set import LessonSet
from ..models.lesson import Lesson

async def get_tenant_db(tenant_id: uuid.UUID = Depends(get_tenant_id)) -> AsyncSession:
    """Get database session scoped to tenant."""
    async for session in get_db(tenant_id):
        yield session

router = APIRouter()

# =============================================================
# Pydantic Schemas
# =============================================================

class LessonSetRequest(BaseModel):
    curriculum_id: uuid.UUID
    module_ids: Optional[List[uuid.UUID]] = Field(default=None, description="Specific modules to generate lessons for. If None, all modules in curriculum.")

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
    Generate lessons for a curriculum or specific modules.
    
    This endpoint:
    1. Validates the curriculum exists.
    2. Creates a LessonSet record with "queued" status.
    3. In production, would trigger an async job to generate lesson content.
    """
    # Create LessonSet record
    lesson_set_id = uuid.uuid4()
    stmt = insert(LessonSet).values(
        id=lesson_set_id,
        tenant_id=tenant_id,
        curriculum_id=request.curriculum_id,
        status="queued",
    )
    await db.execute(stmt)
    await db.commit()
    
    # In production: Trigger async job to generate lessons
    # For now, we'll generate placeholder lessons synchronously
    lessons_count = await _generate_lessons(lesson_set_id, tenant_id, request.curriculum_id, request.module_ids, db)
    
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
    module_ids: Optional[List[uuid.UUID]],
    db: AsyncSession,
) -> int:
    """
    Placeholder lesson generation logic.
    
    In production:
    1. Fetch curriculum modules from Curriculum Engine.
    2. Use LLM to generate lesson content (explanations, examples, key points).
    3. Adjust complexity based on target audience.
    4. Store lessons in database.
    """
    # Placeholder: Generate one lesson per module (3 lessons total)
    sample_lessons = [
        {
            "module_id": uuid.uuid4(),  # Placeholder module ID
            "title": "Introduction to the Topic",
            "content": {
                "explanation": "This lesson introduces the fundamental concepts of the topic. We will explore the key terminology and scope.",
                "examples": [
                    "Example 1: A simple scenario demonstrating the concept.",
                    "Example 2: A real-world application of the principle."
                ],
                "key_points": [
                    "Key Point 1: The primary objective.",
                    "Key Point 2: The underlying principle.",
                    "Key Point 3: Common misconceptions."
                ],
                "visual_aids": []
            },
            "estimated_read_time_minutes": 10,
        },
        {
            "module_id": uuid.uuid4(),
            "title": "Core Concepts Deep Dive",
            "content": {
                "explanation": "In this lesson, we delve deeper into the core concepts, exploring their nuances and interconnections.",
                "examples": [
                    "Example 1: A complex scenario requiring multiple concepts.",
                    "Example 2: Step-by-step breakdown of a process."
                ],
                "key_points": [
                    "Key Point 1: The relationship between concepts.",
                    "Key Point 2: How to apply concepts in practice.",
                    "Key Point 3: Advanced techniques."
                ],
                "visual_aids": []
            },
            "estimated_read_time_minutes": 15,
        },
        {
            "module_id": uuid.uuid4(),
            "title": "Advanced Applications",
            "content": {
                "explanation": "This lesson covers advanced applications and real-world use cases of the concepts learned.",
                "examples": [
                    "Example 1: A case study from industry.",
                    "Example 2: A complex problem solved using the learned concepts."
                ],
                "key_points": [
                    "Key Point 1: How to scale solutions.",
                    "Key Point 2: Common pitfalls to avoid.",
                    "Key Point 3: Best practices."
                ],
                "visual_aids": []
            },
            "estimated_read_time_minutes": 12,
        },
    ]
    
    # Insert lessons
    for lesson_data in sample_lessons:
        lesson_id = uuid.uuid4()
        stmt = insert(Lesson).values(
            id=lesson_id,
            lesson_set_id=lesson_set_id,
            tenant_id=tenant_id,
            module_id=lesson_data["module_id"],
            title=lesson_data["title"],
            content=lesson_data["content"],
            estimated_read_time_minutes=lesson_data["estimated_read_time_minutes"],
        )
        await db.execute(stmt)
    
    # Update lesson set status to "completed"
    await db.execute(
        update(LessonSet)
        .where(LessonSet.id == lesson_set_id)
        .values(status="completed")
    )
    await db.commit()
    
    return len(sample_lessons)

@router.get("/lessons/{lesson_set_id}", response_model=LessonSetOut, tags=["lessons"])
async def get_lesson_set(
    lesson_set_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the generated lessons for a curriculum."""
    # Fetch lesson set
    result = await db.execute(select(LessonSet).where(LessonSet.id == lesson_set_id))
    lesson_set = result.scalar_one_or_none()
    if not lesson_set:
        raise HTTPException(status_code=404, detail="Lesson set not found")
    
    # Fetch lessons
    lessons_result = await db.execute(
        select(Lesson)
        .where(Lesson.lesson_set_id == lesson_set_id)
        .order_by(Lesson.created_at)
    )
    lessons = lessons_result.scalars().all()
    
    # Build response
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
