"""
Learner Portal Routes - API endpoints for accessing training content and tracking progress.
ADR-013: Learner Portal — the learner-facing interface.
"""

import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select, insert
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id, get_user_id
from ..models.portal import Enrollment, EnrollmentProgress, TrainingSession, Certificate


router = APIRouter()


class EnrollmentCreate(BaseModel):
    package_id: uuid.UUID = Field(..., description="Training package to enroll in")


class EnrollmentResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    learner_id: uuid.UUID
    package_id: uuid.UUID
    status: str
    enrolled_at: datetime
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProgressResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    enrollment_id: uuid.UUID
    lesson_id: uuid.UUID
    status: str
    score: Optional[float] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SessionCreate(BaseModel):
    pass


class SessionResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    enrollment_id: uuid.UUID
    presence_session_id: Optional[uuid.UUID] = None
    status: str
    started_at: datetime
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CertificateResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    learner_id: uuid.UUID
    enrollment_id: uuid.UUID
    issued_at: datetime
    certificate_url: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DashboardResponse(BaseModel):
    enrolled_courses: List[EnrollmentResponse]
    progress: List[ProgressResponse]
    upcoming_sessions: List[SessionResponse]


@router.get("/dashboard", response_model=DashboardResponse, tags=["portal"])
async def get_dashboard(
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    learner_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Learner dashboard: enrolled courses, progress, upcoming sessions."""
    enrollments_result = await db.execute(
        select(Enrollment)
        .where(Enrollment.tenant_id == tenant_id, Enrollment.learner_id == learner_id)
        .order_by(Enrollment.enrolled_at.desc())
    )
    enrolled_courses = enrollments_result.scalars().all()

    enrollment_ids = [e.id for e in enrolled_courses]

    progress = []
    if enrollment_ids:
        progress_result = await db.execute(
            select(EnrollmentProgress)
            .where(EnrollmentProgress.tenant_id == tenant_id, EnrollmentProgress.enrollment_id.in_(enrollment_ids))
            .order_by(EnrollmentProgress.created_at.desc())
        )
        progress = progress_result.scalars().all()

    upcoming_sessions = []
    if enrollment_ids:
        sessions_result = await db.execute(
            select(TrainingSession)
            .where(
                TrainingSession.tenant_id == tenant_id,
                TrainingSession.enrollment_id.in_(enrollment_ids),
                TrainingSession.status == "active",
            )
            .order_by(TrainingSession.started_at.desc())
        )
        upcoming_sessions = sessions_result.scalars().all()

    return DashboardResponse(
        enrolled_courses=enrolled_courses,
        progress=progress,
        upcoming_sessions=upcoming_sessions,
    )


@router.get("/enrollments", response_model=List[EnrollmentResponse], tags=["portal"])
async def list_enrollments(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    learner_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List learner's enrollments."""
    stmt = (
        select(Enrollment)
        .where(Enrollment.tenant_id == tenant_id, Enrollment.learner_id == learner_id)
        .order_by(Enrollment.enrolled_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/enrollments", response_model=EnrollmentResponse, status_code=status.HTTP_201_CREATED, tags=["portal"])
async def create_enrollment(
    request: EnrollmentCreate,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    learner_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Enroll in a training package."""
    enrollment_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    stmt = insert(Enrollment).values(
        id=enrollment_id,
        tenant_id=tenant_id,
        learner_id=learner_id,
        package_id=request.package_id,
        status="active",
        enrolled_at=now,
    ).returning(Enrollment)

    result = await db.execute(stmt)
    await db.flush()
    row = result.scalar_one()

    return EnrollmentResponse.model_validate(row)


@router.get("/enrollments/{enrollment_id}/progress", response_model=List[ProgressResponse], tags=["portal"])
async def get_enrollment_progress(
    enrollment_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    learner_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Get detailed progress for an enrollment."""
    enrollment_stmt = select(Enrollment).where(
        Enrollment.id == enrollment_id,
        Enrollment.tenant_id == tenant_id,
        Enrollment.learner_id == learner_id,
    )
    enrollment_result = await db.execute(enrollment_stmt)
    enrollment = enrollment_result.scalar_one_or_none()
    if not enrollment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enrollment not found")

    stmt = (
        select(EnrollmentProgress)
        .where(EnrollmentProgress.tenant_id == tenant_id, EnrollmentProgress.enrollment_id == enrollment_id)
        .order_by(EnrollmentProgress.created_at)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/enrollments/{enrollment_id}/sessions", response_model=SessionResponse, status_code=status.HTTP_201_CREATED, tags=["portal"])
async def start_training_session(
    enrollment_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    learner_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """Start a training session (links to presence-service)."""
    enrollment_stmt = select(Enrollment).where(
        Enrollment.id == enrollment_id,
        Enrollment.tenant_id == tenant_id,
        Enrollment.learner_id == learner_id,
    )
    enrollment_result = await db.execute(enrollment_stmt)
    enrollment = enrollment_result.scalar_one_or_none()
    if not enrollment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enrollment not found")

    session_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    stmt = insert(TrainingSession).values(
        id=session_id,
        tenant_id=tenant_id,
        enrollment_id=enrollment_id,
        status="active",
        started_at=now,
    ).returning(TrainingSession)

    result = await db.execute(stmt)
    await db.flush()
    row = result.scalar_one()

    return SessionResponse.model_validate(row)


@router.get("/certificates", response_model=List[CertificateResponse], tags=["portal"])
async def list_certificates(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    learner_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List learner's completion certificates."""
    stmt = (
        select(Certificate)
        .where(Certificate.tenant_id == tenant_id, Certificate.learner_id == learner_id)
        .order_by(Certificate.issued_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    return result.scalars().all()
