"""
Curriculum Engine Routes - API Endpoints for Curriculum Generation.
"""

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_db
from shared.middleware.tenant import get_tenant_id
from ..models.curriculum import Curriculum
from ..models.module import Module

async def get_tenant_db(tenant_id: uuid.UUID = Depends(get_tenant_id)) -> AsyncSession:
    """Get database session scoped to tenant."""
    async for session in get_db(tenant_id):
        yield session

router = APIRouter()

# =============================================================
# Pydantic Schemas
# =============================================================

class CurriculumRequest(BaseModel):
    source_analysis_id: uuid.UUID
    target_audience: str = Field(default="general", description="beginner|intermediate|advanced|general")
    duration_hours: Optional[int] = Field(default=None, description="Target total duration in hours")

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
    Start a new curriculum generation job based on an analysis.
    
    This endpoint:
    1. Validates the source analysis exists.
    2. Creates a Curriculum record with "queued" status.
    3. In production, would trigger an async job to generate modules.
    """
    # In production: Fetch and validate the source analysis from Analysis Engine
    # For now, we assume the analysis exists
    
    # Generate a title based on the analysis ID (placeholder logic)
    title = f"Curriculum for Analysis {request.source_analysis_id}"
    
    # Create Curriculum record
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
    
    # In production: Trigger async job to generate modules
    # For now, we'll generate a placeholder curriculum synchronously
    await _generate_curriculum_modules(curriculum_id, tenant_id, request.duration_hours, db)
    
    return CurriculumCreateResponse(
        id=curriculum_id,
        source_analysis_id=request.source_analysis_id,
        status="completed",
        title=title,
    )

async def _generate_curriculum_modules(
    curriculum_id: uuid.UUID,
    tenant_id: uuid.UUID,
    target_duration_hours: Optional[int],
    db: AsyncSession,
):
    """
    Placeholder curriculum generation logic.
    
    In production:
    1. Fetch analysis results (key concepts, topics) from Analysis Engine.
    2. Use LLM to generate learning objectives and module structure.
    3. Calculate difficulty and prerequisites based on content complexity.
    4. Store modules in database.
    """
    # Placeholder: Generate 3 sample modules
    sample_modules = [
        {
            "title": "Introduction to the Topic",
            "description": "Overview of key concepts and objectives.",
            "objectives": ["Understand the scope of the topic", "Identify key terminology"],
            "difficulty": "beginner",
            "prerequisites": [],
            "estimated_duration_minutes": 30,
            "order_index": 1,
        },
        {
            "title": "Core Concepts",
            "description": "Deep dive into fundamental principles.",
            "objectives": ["Explain core principles", "Apply concepts to examples"],
            "difficulty": "intermediate",
            "prerequisites": [0],  # Depends on module 0 (Introduction)
            "estimated_duration_minutes": 60,
            "order_index": 2,
        },
        {
            "title": "Advanced Applications",
            "description": "Real-world use cases and advanced techniques.",
            "objectives": ["Analyze complex scenarios", "Design solutions using learned concepts"],
            "difficulty": "advanced",
            "prerequisites": [1],  # Depends on module 1 (Core Concepts)
            "estimated_duration_minutes": 45,
            "order_index": 3,
        },
    ]
    
    # Adjust duration if target is specified
    if target_duration_hours:
        total_current_minutes = sum(m["estimated_duration_minutes"] for m in sample_modules)
        target_minutes = target_duration_hours * 60
        if total_current_minutes > 0:
            scale_factor = target_minutes / total_current_minutes
            for module in sample_modules:
                module["estimated_duration_minutes"] = int(module["estimated_duration_minutes"] * scale_factor)
    
    # Insert modules
    for idx, module_data in enumerate(sample_modules):
        # Resolve prerequisite module IDs (placeholder: use order_index as reference)
        # In production, this would reference actual module IDs
        module_id = uuid.uuid4()
        
        stmt = insert(Module).values(
            id=module_id,
            curriculum_id=curriculum_id,
            tenant_id=tenant_id,
            title=module_data["title"],
            description=module_data["description"],
            objectives=module_data["objectives"],
            difficulty=module_data["difficulty"],
            prerequisites=module_data["prerequisites"],
            estimated_duration_minutes=module_data["estimated_duration_minutes"],
            order_index=module_data["order_index"],
        )
        await db.execute(stmt)
    
    # Update curriculum status to "completed"
    await db.execute(
        update(Curriculum)
        .where(Curriculum.id == curriculum_id)
        .values(status="completed")
    )
    await db.commit()

@router.get("/curricula/{curriculum_id}", response_model=CurriculumOut, tags=["curricula"])
async def get_curriculum(
    curriculum_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the generated curriculum with all modules."""
    # Fetch curriculum
    result = await db.execute(select(Curriculum).where(Curriculum.id == curriculum_id))
    curriculum = result.scalar_one_or_none()
    if not curriculum:
        raise HTTPException(status_code=404, detail="Curriculum not found")
    
    # Fetch modules
    modules_result = await db.execute(
        select(Module)
        .where(Module.curriculum_id == curriculum_id)
        .order_by(Module.order_index)
    )
    modules = modules_result.scalars().all()
    
    # Build response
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
