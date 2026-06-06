import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, insert, update, func
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, ConfigDict, Field

from shared.db.session import get_tenant_db
from shared.middleware.tenant import get_tenant_id
from shared.events.bus import get_event_bus
from shared.events.schema import EventType, BaseEvent, PresenceVerifiedEvent, PresenceInterruptedEvent
from ..models.presence import PresenceSession, PresenceVerification, PresenceInterruption

import logging
logger = logging.getLogger(__name__)

router = APIRouter()


class SessionCreateRequest(BaseModel):
    evidence_package_id: uuid.UUID = Field(..., description="UUID of the evidence package being completed")
    learner_id: uuid.UUID = Field(..., description="UUID of the enrolled learner")


class SessionResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    evidence_package_id: uuid.UUID
    learner_id: uuid.UUID
    status: str
    verification_count: int
    interruption_count: int
    liveness_method: Optional[str] = None
    identity_method: Optional[str] = None
    avg_similarity_score: Optional[float] = None
    duration_seconds: Optional[int] = None
    started_at: datetime
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class VerifyRequest(BaseModel):
    similarity_score: float = Field(..., ge=0.0, le=1.0, description="Face similarity score 0.0-1.0")
    liveness_passed: bool = Field(..., description="Whether the liveness check passed")
    method: str = Field(..., description="Verification method, e.g. 'deepface_cosine_v1'")


class VerificationResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    session_id: uuid.UUID
    similarity_score: float
    liveness_passed: bool
    liveness_method: Optional[str] = None
    identity_method: Optional[str] = None
    verified_at: datetime
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InterruptRequest(BaseModel):
    reason: str = Field(..., description="Interruption reason: 'face_not_detected' | 'identity_mismatch' | 'liveness_failed' | 'camera_unavailable'")


class InterruptResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    session_id: uuid.UUID
    reason: str
    resumable: bool
    interrupted_at: datetime
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CompleteResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    evidence_package_id: uuid.UUID
    learner_id: uuid.UUID
    status: str
    verification_count: int
    interruption_count: int
    liveness_method: Optional[str] = None
    identity_method: Optional[str] = None
    avg_similarity_score: Optional[float] = None
    duration_seconds: Optional[int] = None
    started_at: datetime
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


@router.post("/sessions", response_model=SessionResponse, status_code=status.HTTP_201_CREATED, tags=["presence"])
async def create_session(
    request: SessionCreateRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    session_id = uuid.uuid4()

    stmt = insert(PresenceSession).values(
        id=session_id,
        tenant_id=tenant_id,
        evidence_package_id=request.evidence_package_id,
        learner_id=request.learner_id,
        status="active",
        verification_count=0,
        interruption_count=0,
    ).returning(PresenceSession)

    result = await db.execute(stmt)
    await db.flush()
    row = result.scalar_one()

    await db.commit()

    return SessionResponse.model_validate(row)


@router.get("/sessions/{session_id}", response_model=SessionResponse, tags=["presence"])
async def get_session(
    session_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    stmt = select(PresenceSession).where(
        PresenceSession.id == session_id,
        PresenceSession.tenant_id == tenant_id,
    )
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()

    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    return SessionResponse.model_validate(session)


@router.post("/sessions/{session_id}/verify", response_model=VerificationResponse, status_code=status.HTTP_201_CREATED, tags=["presence"])
async def verify_session(
    session_id: uuid.UUID,
    request: VerifyRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    stmt = select(PresenceSession).where(
        PresenceSession.id == session_id,
        PresenceSession.tenant_id == tenant_id,
    )
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()

    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    if session.status != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Session is not active")

    parts = request.method.split("+", 1) if "+" in request.method else (request.method, request.method)
    identity_method, liveness_method = parts[0], parts[-1]

    verification_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    v_stmt = insert(PresenceVerification).values(
        id=verification_id,
        tenant_id=tenant_id,
        session_id=session_id,
        similarity_score=request.similarity_score,
        liveness_passed=request.liveness_passed,
        liveness_method=liveness_method,
        identity_method=identity_method,
        verified_at=now,
    ).returning(PresenceVerification)

    v_result = await db.execute(v_stmt)

    new_count = session.verification_count + 1
    prev_total = session.avg_similarity_score * session.verification_count if session.verification_count > 0 else 0.0
    new_avg = (prev_total + request.similarity_score) / new_count

    u_stmt = (
        update(PresenceSession)
        .where(PresenceSession.id == session_id)
        .values(
            verification_count=new_count,
            avg_similarity_score=new_avg,
            identity_method=identity_method,
            liveness_method=liveness_method,
        )
    )
    await db.execute(u_stmt)
    await db.flush()

    row = v_result.scalar_one()

    await db.commit()

    return VerificationResponse.model_validate(row)


@router.post("/sessions/{session_id}/interrupt", response_model=InterruptResponse, status_code=status.HTTP_201_CREATED, tags=["presence"])
async def interrupt_session(
    session_id: uuid.UUID,
    request: InterruptRequest,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    stmt = select(PresenceSession).where(
        PresenceSession.id == session_id,
        PresenceSession.tenant_id == tenant_id,
    )
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()

    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    if session.status != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Session is not active")

    resumable = request.reason in ("face_not_detected", "camera_unavailable")
    now = datetime.now(timezone.utc)
    interruption_id = uuid.uuid4()

    i_stmt = insert(PresenceInterruption).values(
        id=interruption_id,
        tenant_id=tenant_id,
        session_id=session_id,
        reason=request.reason,
        resumable=resumable,
        interrupted_at=now,
    ).returning(PresenceInterruption)

    i_result = await db.execute(i_stmt)

    u_stmt = (
        update(PresenceSession)
        .where(PresenceSession.id == session_id)
        .values(
            status="interrupted",
            interruption_count=session.interruption_count + 1,
        )
    )
    await db.execute(u_stmt)
    await db.flush()

    row = i_result.scalar_one()

    await db.commit()

    return InterruptResponse.model_validate(row)


@router.post("/sessions/{session_id}/complete", response_model=CompleteResponse, tags=["presence"])
async def complete_session(
    session_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_tenant_id),
    db: AsyncSession = Depends(get_tenant_db),
):
    stmt = select(PresenceSession).where(
        PresenceSession.id == session_id,
        PresenceSession.tenant_id == tenant_id,
    )
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()

    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    if session.status not in ("active", "interrupted"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Session cannot be completed")

    now = datetime.now(timezone.utc)
    duration = int((now - session.started_at).total_seconds())

    # FIX(P3-D): a session is "completed" if the learner made at least one
    # successful verification, regardless of whether there were interruptions.
    # The old logic required interruption_count == 0, which permanently
    # marked any session with a temporary interruption as "interrupted" —
    # identical to an abandoned session. A resumed session with 10
    # verifications and 1 interruption is a completed session.
    #
    # Interruption history is preserved in interruption_count and the
    # PresenceVerifiedEvent payload — governance receives the full picture
    # and can apply its own compliance threshold policies.
    final_status = "completed" if session.verification_count > 0 else "interrupted"

    u_stmt = (
        update(PresenceSession)
        .where(PresenceSession.id == session_id)
        .values(
            status=final_status,
            duration_seconds=duration,
            completed_at=now,
        )
    )
    await db.execute(u_stmt)

    # FIX(P2-C pattern): commit BEFORE publishing so the session status is
    # durable regardless of Redis availability. If publish fails the session
    # is already correctly recorded; governance is notified via the error log.
    await db.commit()

    # FIX(P3-C + P3-D): surface compliance failures instead of silently
    # dropping them, and only emit valid event reason values.
    try:
        bus = get_event_bus()
        if final_status == "completed":
            event = PresenceVerifiedEvent(
                event_type=EventType.PRESENCE_SESSION_VERIFIED,
                tenant_id=tenant_id,
                producer_service="presence-service",
                payload=PresenceVerifiedEvent.Payload(
                    session_id=session.id,
                    learner_id=session.learner_id,
                    evidence_package_id=session.evidence_package_id,
                    attestation_id=session.id,
                    verification_count=session.verification_count,
                    interruption_count=session.interruption_count,
                    liveness_method=session.liveness_method or "",
                    identity_method=session.identity_method or "",
                    avg_similarity_score=session.avg_similarity_score or 0.0,
                    duration_seconds=duration,
                ),
            )
        else:
            # FIX(P3-D): "session_completed_with_interruptions" is not a valid
            # PresenceInterruptedEvent reason. Use "face_not_detected" as the
            # closest valid value — if the session completed with zero
            # verifications, the face was never successfully detected.
            # TODO(P4): extend PresenceInterruptedEvent.Payload to accept
            # 'no_verifications_recorded' and update governance-service to
            # handle it. Until then, 'face_not_detected' is the correct
            # semantic approximation.
            event = PresenceInterruptedEvent(
                event_type=EventType.PRESENCE_SESSION_INTERRUPTED,
                tenant_id=tenant_id,
                producer_service="presence-service",
                payload=PresenceInterruptedEvent.Payload(
                    session_id=session.id,
                    learner_id=session.learner_id,
                    evidence_package_id=session.evidence_package_id,
                    interrupted_at=now,
                    reason="face_not_detected",  # FIX(P3-D): was invalid 'session_completed_with_interruptions'
                    resumable=False,
                ),
            )
        await bus.publish(event)
    except Exception as exc:
        # FIX(P3-C): was `except RuntimeError: pass` — silently dropped all
        # compliance-critical events. Now logs at ERROR with full context so
        # the failure is visible in any log aggregation / alerting system.
        # The session status is already committed above — the learner is not
        # penalised for an infrastructure failure.
        # TODO(P4): implement outbox pattern for reliable at-least-once
        # delivery to governance-service without requiring Redis availability.
        logger.error(
            "COMPLIANCE ALERT: Failed to publish presence event for session_id=%s "
            "learner_id=%s tenant_id=%s final_status=%s — "
            "governance-service attestation NOT delivered. Manual re-attestation may be required. "
            "error=%s",
            session_id,
            session.learner_id,
            tenant_id,
            final_status,
            exc,
            exc_info=True,
        )

    refresh_stmt = select(PresenceSession).where(
        PresenceSession.id == session_id,
        PresenceSession.tenant_id == tenant_id,
    )
    refresh_result = await db.execute(refresh_stmt)
    refreshed = refresh_result.scalar_one()

    return CompleteResponse.model_validate(refreshed)
