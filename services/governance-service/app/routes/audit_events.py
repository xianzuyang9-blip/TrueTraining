"""
Audit Events Routes - API endpoints for governance audit logging.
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
from ..models.audit_event import AuditEvent


router = APIRouter()


class AuditEventCreate(BaseModel):
    event_type: str = Field(..., description="Type of event (e.g., 'ai_inference', 'policy_check')")
    producer_service: str = Field(..., description="Service that produced this event")
    resource_type: Optional[str] = None
    resource_id: Optional[uuid.UUID] = None
    ai_model: Optional[str] = None
    ai_provider: Optional[str] = None
    prompt_hash: Optional[str] = None
    outcome: Optional[dict] = None
    flags: Optional[List[str]] = None


class AuditEventResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: Optional[uuid.UUID]
    event_type: str
    producer_service: str
    resource_type: Optional[str]
    resource_id: Optional[uuid.UUID]
    ai_model: Optional[str]
    ai_provider: Optional[str]
    prompt_hash: Optional[str]
    outcome: Optional[dict]
    flags: Optional[List[str]]
    schema_version: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


@router.post("/audit-events", response_model=AuditEventResponse, status_code=status.HTTP_201_CREATED, tags=["audit"])
async def create_audit_event(
    request: AuditEventCreate,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    user_id: uuid.UUID = Depends(get_user_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """
    Record an audit event for governance tracking.

    This endpoint is called by all services to log AI inference calls,
    policy checks, and other governance-relevant events.

    Per ADR-004: "All AI inference calls must emit a governance event. This is not optional."

    user_id is extracted from the JWT token — callers cannot set it arbitrarily.
    """
    event_id = uuid.uuid4()

    stmt = insert(AuditEvent).values(
        id=event_id,
        tenant_id=tenant_id,
        user_id=user_id,
        event_type=request.event_type,
        producer_service=request.producer_service,
        resource_type=request.resource_type,
        resource_id=request.resource_id,
        ai_model=request.ai_model,
        ai_provider=request.ai_provider,
        prompt_hash=request.prompt_hash,
        outcome=request.outcome,
        flags=request.flags or [],
    ).returning(AuditEvent)

    result = await db.execute(stmt)
    await db.flush()
    row = result.scalar_one()

    return AuditEventResponse.model_validate(row)


@router.get("/audit-events", response_model=List[AuditEventResponse], tags=["audit"])
async def list_audit_events(
    event_type: Optional[str] = None,
    resource_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    """List audit events with optional filtering and pagination."""
    stmt = select(AuditEvent).where(AuditEvent.tenant_id == tenant_id)

    if event_type:
        stmt = stmt.where(AuditEvent.event_type == event_type)
    if resource_type:
        stmt = stmt.where(AuditEvent.resource_type == resource_type)

    stmt = stmt.order_by(AuditEvent.created_at.desc()).limit(limit).offset(offset)

    result = await db.execute(stmt)
    events = result.scalars().all()

    return events
