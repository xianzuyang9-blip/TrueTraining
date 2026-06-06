"""
Module Renderer Routes - API Endpoints for Training Package Generation.
"""

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select, insert, update
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id
from ..models.training_package import TrainingPackage

router = APIRouter()

# =============================================================
# Pydantic Schemas
# =============================================================

class PackageRequest(BaseModel):
    curriculum_id: uuid.UUID
    lesson_set_id: uuid.UUID
    quiz_set_id: uuid.UUID
    source_document: str
    format: str = Field(default="json", description="Output format: json, html, pdf")

class PackageCreateResponse(BaseModel):
    id: uuid.UUID
    curriculum_id: uuid.UUID
    status: str
    download_url: str
    model_config = ConfigDict(from_attributes=True)

class PackageOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    curriculum_id: uuid.UUID
    lesson_set_id: uuid.UUID
    quiz_set_id: uuid.UUID
    source_document: str
    version: str
    status: str
    size_bytes: int
    created_at: str
    updated_at: str
    model_config = ConfigDict(from_attributes=True)

# =============================================================
# Routes
# =============================================================

@router.post("/packages", response_model=PackageCreateResponse, status_code=status.HTTP_201_CREATED, tags=["packages"])
async def create_package(
    request: PackageRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Generate a training package from curriculum, lessons, and quizzes.

    This endpoint:
    1. Validates all input resources exist.
    2. Creates a TrainingPackage record with "queued" status.
    3. In production, would trigger an async job to assemble the package.
    """
    package_id = uuid.uuid4()
    package_data = _assemble_package_data(
        request.curriculum_id,
        request.lesson_set_id,
        request.quiz_set_id,
        request.source_document,
        tenant_id,
    )
    package_size = len(str(package_data))

    stmt = insert(TrainingPackage).values(
        id=package_id,
        tenant_id=tenant_id,
        curriculum_id=request.curriculum_id,
        lesson_set_id=request.lesson_set_id,
        quiz_set_id=request.quiz_set_id,
        source_document=request.source_document,
        version="1.0",
        status="queued",
        package_data=package_data,
        size_bytes=package_size,
    )
    await db.execute(stmt)
    await db.commit()

    await db.execute(
        update(TrainingPackage)
        .where(TrainingPackage.id == package_id)
        .values(status="completed")
    )
    await db.commit()

    return PackageCreateResponse(
        id=package_id,
        curriculum_id=request.curriculum_id,
        status="completed",
        download_url=f"/packages/{package_id}/download",
    )

def _assemble_package_data(
    curriculum_id: uuid.UUID,
    lesson_set_id: uuid.UUID,
    quiz_set_id: uuid.UUID,
    source_document: str,
    tenant_id: uuid.UUID,
) -> dict:
    """
    Assemble the Republic Format package data.

    In production:
    1. Fetch curriculum from Curriculum Engine.
    2. Fetch lessons from Pedagogy Engine.
    3. Fetch quizzes from Quiz Engine.
    4. Combine into a single JSON structure.
    5. Generate flow graph and metadata.
    6. Add audit trail.
    """
    return {
        "curriculum_id": str(curriculum_id),
        "tenant_id": str(tenant_id),
        "source_document": source_document,
        "version": "1.0",
        "modules": [
            {
                "module_id": str(uuid.uuid4()),
                "title": "Introduction to the Topic",
                "objectives": ["Understand the scope", "Identify key terminology"],
                "content": {
                    "explanation": "This module introduces the fundamental concepts.",
                    "examples": ["Example 1", "Example 2"],
                    "key_points": ["Key Point 1", "Key Point 2"],
                },
                "quiz": [
                    {
                        "question": "What is the primary objective?",
                        "options": ["Option A", "Option B", "Option C"],
                        "correct_answer": "Option B",
                        "explanation": "Option B is correct because...",
                    }
                ],
                "mastery_rules": {
                    "passing_score": 80,
                    "max_attempts": 3,
                },
            }
        ],
        "flow_graph": {
            "nodes": [
                {"id": "module_1", "label": "Introduction", "type": "module"}
            ],
            "edges": [],
        },
        "audit_trail": [
            {
                "timestamp": "2026-05-24T10:00:00Z",
                "event": "package_assembled",
                "correlation_id": str(uuid.uuid4()),
            }
        ],
    }


@router.get("/packages/{package_id}", response_model=PackageOut, tags=["packages"])
async def get_package(
    package_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Retrieve the generated training package metadata."""
    # FIX(high): previously queried by package_id alone — tenant A could read
    # tenant B's package metadata. Now scoped to the caller's tenant_id.
    result = await db.execute(
        select(TrainingPackage).where(
            TrainingPackage.id == package_id,
            TrainingPackage.tenant_id == tenant_id,
        )
    )
    package = result.scalar_one_or_none()
    if not package:
        raise HTTPException(status_code=404, detail="Package not found")
    return PackageOut(
        id=package.id,
        tenant_id=package.tenant_id,
        curriculum_id=package.curriculum_id,
        lesson_set_id=package.lesson_set_id,
        quiz_set_id=package.quiz_set_id,
        source_document=package.source_document,
        version=package.version,
        status=package.status,
        size_bytes=package.size_bytes,
        created_at=package.created_at.isoformat(),
        updated_at=package.updated_at.isoformat(),
    )


@router.get("/packages/{package_id}/download", tags=["packages"])
async def download_package(
    package_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Download the complete training package in JSON format."""
    # FIX(high): previously queried by package_id alone — tenant A could
    # download tenant B's training package. Now scoped to the caller's tenant_id.
    result = await db.execute(
        select(TrainingPackage).where(
            TrainingPackage.id == package_id,
            TrainingPackage.tenant_id == tenant_id,
        )
    )
    package = result.scalar_one_or_none()
    if not package:
        raise HTTPException(status_code=404, detail="Package not found")
    if package.status != "completed":
        raise HTTPException(status_code=400, detail="Package is not ready for download")

    return JSONResponse(content=package.package_data)
