"""
shared/events/schema.py

Event schema definitions for inter-service communication.
ADR-006: event-driven inter-service communication.

All events are immutable records of something that happened.
New event types must be added here and documented.
Breaking changes require a new event type — never mutate an existing schema version.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

# fix (I1): explicit public surface — prevents accidental re-export of _utcnow
__all__ = [
    "EventType",
    "BaseEvent",
    "DocumentUploadedEvent",
    "DocumentEmbeddedEvent",
    "AnalysisCompletedEvent",
    "PresenceVerifiedEvent",
    "PresenceInterruptedEvent",
    "PipelineStartedEvent",
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EventType(str, Enum):
    USER_REGISTERED          = "auth.user.registered"
    USER_LOGIN               = "auth.user.login"
    USER_LOGOUT              = "auth.user.logout"
    TOKEN_REFRESHED          = "auth.token.refreshed"
    TENANT_CREATED           = "workspace.tenant.created"
    TENANT_UPDATED           = "workspace.tenant.updated"
    ORG_CREATED              = "workspace.org.created"
    USER_INVITED             = "workspace.user.invited"
    USER_ROLE_CHANGED        = "workspace.user.role_changed"
    DOCUMENT_UPLOADED        = "ingestion.document.uploaded"
    DOCUMENT_PARSED          = "ingestion.document.parsed"
    DOCUMENT_CHUNKED         = "ingestion.document.chunked"
    DOCUMENT_PROCESSED      = "ingestion.document.processed"
    DOCUMENT_PROCESSING_FAILED = "ingestion.document.processing_failed"
    DOCUMENT_EMBEDDED        = "ingestion.document.embedded"
    DOCUMENT_INDEXED         = "ingestion.document.indexed"
    DOCUMENT_FAILED          = "ingestion.document.failed"
    ANALYSIS_REQUESTED       = "analysis.requested"
    ANALYSIS_STARTED         = "analysis.started"
    ANALYSIS_COMPLETED       = "analysis.completed"
    ANALYSIS_FAILED          = "analysis.failed"
    AGENT_TURN_COMPLETED     = "analysis.agent.turn_completed"
    AUDIT_EVENT_RECORDED     = "governance.audit.recorded"
    POLICY_VIOLATION_FLAGGED = "governance.policy.violation_flagged"
    NOTIFICATION_QUEUED      = "notification.queued"
    NOTIFICATION_DELIVERED   = "notification.delivered"
    NOTIFICATION_FAILED      = "notification.failed"
    # ADR-012: TruePresence identity verification events
    PRESENCE_SESSION_VERIFIED = "presence.session.verified"
    PRESENCE_SESSION_INTERRUPTED = "presence.session.interrupted"
    SPEC_VIOLATION = "pipeline.spec.violation"
    PIPELINE_STARTED        = "pipeline.started"
    PIPELINE_STEP_COMPLETED = "pipeline.step.completed"
    PIPELINE_STEP_FAILED    = "pipeline.step.failed"


class BaseEvent(BaseModel):
    """Immutable envelope for all inter-service events.

    Envelope fields are written as top-level Redis Stream keys.
    Only `payload` carries domain data.
    """
    event_id: uuid.UUID = Field(default_factory=uuid.uuid4, description="Unique ID for this event instance.")
    event_type: EventType = Field(description="Fully-qualified type string, e.g. 'ingestion.document.uploaded'.")
    schema_version: str = Field(default="1.0", description="Schema version. Increment on breaking changes; never mutate in place.")
    timestamp: datetime = Field(default_factory=_utcnow, description="UTC timestamp when the event was created.")
    tenant_id: uuid.UUID = Field(description="Tenant that owns this event.")
    producer_service: str = Field(description="Service that emitted this event, e.g. 'ingestion-service'.")
    correlation_id: Optional[uuid.UUID] = Field(default=None, description="Request-chain trace ID set by the API Gateway.")
    payload: Dict[str, Any] = Field(default_factory=dict, description="Domain-specific event data. Typed per-event subclass via Payload inner model.")

    model_config = {"use_enum_values": True}

    def to_stream_dict(self) -> Dict[str, str]:
        """Serialise for Redis Streams (flat string dict).

        fix (I3): was self.model_dump_json() which wrote the full event
        envelope into the payload key, causing consumer-side double-nesting.
        Now serialises only self.payload (the domain data).
        """
        if isinstance(self.payload, BaseModel):
            payload_str = self.payload.model_dump_json()
        else:
            payload_str = json.dumps(self.payload)
        return {
            "event_id":         str(self.event_id),
            "event_type":       self.event_type,
            "schema_version":   self.schema_version,
            "timestamp":        self.timestamp.isoformat(),
            "tenant_id":        str(self.tenant_id),
            "producer_service": self.producer_service,
            "correlation_id":   str(self.correlation_id) if self.correlation_id else "",
            "payload":          payload_str,
        }


class DocumentUploadedEvent(BaseEvent):
    """Emitted by ingestion-service when a document is successfully stored."""
    event_type: EventType = EventType.DOCUMENT_UPLOADED
    class Payload(BaseModel):
        document_id:  uuid.UUID = Field(description="UUID of the uploaded document.")
        filename:     str       = Field(description="Original filename.")
        content_type: str       = Field(description="MIME type.")
        size_bytes:   int       = Field(description="File size in bytes.")
        uploaded_by:  uuid.UUID = Field(description="UUID of the uploading user.")
    payload: Payload  # type: ignore[assignment]


class DocumentEmbeddedEvent(BaseEvent):
    """Emitted by ingestion-service when a document's chunks have been embedded."""
    event_type: EventType = EventType.DOCUMENT_EMBEDDED
    class Payload(BaseModel):
        document_id:  uuid.UUID = Field(description="UUID of the embedded document.")
        chunk_count:  int       = Field(description="Number of chunks generated and embedded.")
        model:        str       = Field(description="Embedding model name.")
        provider:     str       = Field(description="Model provider.")
        duration_ms:  int       = Field(description="Wall-clock time in milliseconds.")
    payload: Payload  # type: ignore[assignment]


class AnalysisCompletedEvent(BaseEvent):
    """Emitted by analysis-engine when all agent turns have completed."""
    event_type: EventType = EventType.ANALYSIS_COMPLETED
    class Payload(BaseModel):
        analysis_id:   uuid.UUID = Field(description="UUID of the completed analysis.")
        document_id:   uuid.UUID = Field(description="UUID of the source document.")
        model:         str       = Field(description="Primary model used.")
        provider:      str       = Field(description="Model provider.")
        duration_ms:   int       = Field(description="Total wall-clock time.")
        output_tokens: int       = Field(description="Total output tokens across all agents.")
        agents_used:   List[str] = Field(description="Names of agents that ran to completion.")
    payload: Payload  # type: ignore[assignment]


class PresenceVerifiedEvent(BaseEvent):
    """Emitted by presence-service when a training session completes with continuous
    identity and liveness verified throughout. Consumed by governance-service to
    produce an attested completion record. See ADR-012.
    """
    event_type: EventType = EventType.PRESENCE_SESSION_VERIFIED
    class Payload(BaseModel):
        session_id:           uuid.UUID = Field(description="UUID of the training session.")
        learner_id:           uuid.UUID = Field(description="UUID of the enrolled learner.")
        evidence_package_id:  uuid.UUID = Field(description="UUID of the Evidence Package being completed (ADR-008).")
        attestation_id:       uuid.UUID = Field(description="UUID of the full PresenceAttestationRecord stored by presence-service.")
        verification_count:   int       = Field(description="Number of successful identity/liveness re-verifications during the session.")
        interruption_count:   int       = Field(description="Number of presence interruptions recorded. 0 for a clean session.")
        liveness_method:      str       = Field(description="Liveness detection method used, e.g. 'mediapipe_blink_v1'.")
        identity_method:      str       = Field(description="Identity matching method used, e.g. 'deepface_cosine_v1'.")
        avg_similarity_score: float     = Field(description="Average face similarity score across all verifications. Range 0.0-1.0.")
        duration_seconds:     int       = Field(description="Total session duration in seconds.")
    payload: Payload  # type: ignore[assignment]


class PresenceInterruptedEvent(BaseEvent):
    """Emitted by presence-service when presence cannot be confirmed during a session.
    Session is paused; tenant policy determines whether it can resume. See ADR-012.
    """
    event_type: EventType = EventType.PRESENCE_SESSION_INTERRUPTED
    class Payload(BaseModel):
        session_id:          uuid.UUID = Field(description="UUID of the training session.")
        learner_id:          uuid.UUID = Field(description="UUID of the enrolled learner.")
        evidence_package_id: uuid.UUID = Field(description="UUID of the Evidence Package being completed (ADR-008).")
        interrupted_at:      datetime  = Field(description="UTC timestamp of the interruption.")
        reason:              str       = Field(description="Interruption reason: 'face_not_detected' | 'identity_mismatch' | 'liveness_failed' | 'camera_unavailable'.")
        resumable:           bool      = Field(description="Whether the session can resume per tenant policy.")
    payload: Payload  # type: ignore[assignment]


class PipelineStartedEvent(BaseEvent):
    """Emitted by pipeline-orchestrator when a new pipeline run is queued.

    Consumed by the pipeline worker to begin the multi-stage generation
    process: Analysis → Curriculum → Lessons → Quizzes → Package.
    """
    event_type: EventType = EventType.PIPELINE_STARTED

    class Payload(BaseModel):
        pipeline_id:      uuid.UUID       = Field(description="UUID of the PipelineRun record.")
        document_id:      uuid.UUID       = Field(description="UUID of the source document to process.")
        generation_run_id: uuid.UUID      = Field(description="UUID correlating all provenance records for this run.")
        target_audience:  str             = Field(description="Intended audience descriptor, e.g. 'general' or 'advanced'.")
        duration_hours:   Optional[int]   = Field(default=None, description="Requested training duration in hours, if specified.")

    payload: Payload  # type: ignore[assignment]
