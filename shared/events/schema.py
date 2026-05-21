"""
shared/events/schema.py

Event schema definitions for inter-service communication.
ADR-006: event-driven inter-service communication.

All events are immutable records of something that happened.
New event types must be added here and documented.
Breaking changes require a new event type — never mutate
an existing schema version in place.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# =============================================================
# EVENT TYPE REGISTRY
# All valid event types. Adding a type here is the contract.
# =============================================================

class EventType(str, Enum):
    # --- Auth ---
    USER_REGISTERED         = "auth.user.registered"
    USER_LOGIN              = "auth.user.login"
    USER_LOGOUT             = "auth.user.logout"
    TOKEN_REFRESHED         = "auth.token.refreshed"

    # --- Workspace ---
    TENANT_CREATED          = "workspace.tenant.created"
    TENANT_UPDATED          = "workspace.tenant.updated"
    ORG_CREATED             = "workspace.org.created"
    USER_INVITED            = "workspace.user.invited"
    USER_ROLE_CHANGED       = "workspace.user.role_changed"

    # --- Ingestion ---
    DOCUMENT_UPLOADED       = "ingestion.document.uploaded"
    DOCUMENT_PARSED         = "ingestion.document.parsed"
    DOCUMENT_CHUNKED        = "ingestion.document.chunked"
    DOCUMENT_EMBEDDED       = "ingestion.document.embedded"
    DOCUMENT_INDEXED        = "ingestion.document.indexed"
    DOCUMENT_FAILED         = "ingestion.document.failed"

    # --- ESE Orchestrator ---
    ANALYSIS_REQUESTED      = "ese.analysis.requested"
    ANALYSIS_STARTED        = "ese.analysis.started"
    ANALYSIS_COMPLETED      = "ese.analysis.completed"
    ANALYSIS_FAILED         = "ese.analysis.failed"
    AGENT_TURN_COMPLETED    = "ese.agent.turn_completed"

    # --- Governance ---
    AUDIT_EVENT_RECORDED    = "governance.audit.recorded"
    POLICY_VIOLATION_FLAGGED = "governance.policy.violation_flagged"

    # --- Notifications ---
    NOTIFICATION_QUEUED     = "notification.queued"
    NOTIFICATION_DELIVERED  = "notification.delivered"
    NOTIFICATION_FAILED     = "notification.failed"


# =============================================================
# BASE EVENT
# All events extend this. Schema version is explicit so
# consumers can handle version differences gracefully.
# =============================================================

class BaseEvent(BaseModel):
    event_id:         uuid.UUID   = Field(default_factory=uuid.uuid4)
    event_type:       EventType
    schema_version:   str         = "1.0"
    timestamp:        datetime    = Field(default_factory=_utcnow)
    tenant_id:        uuid.UUID
    producer_service: str
    correlation_id:   Optional[uuid.UUID] = None  # traces a request chain
    payload:          Dict[str, Any] = Field(default_factory=dict)

    model_config = {"use_enum_values": True}

    def to_stream_dict(self) -> Dict[str, str]:
        """Serialize for Redis Streams (flat string dict)."""
        return {
            "event_id":         str(self.event_id),
            "event_type":       self.event_type,
            "schema_version":   self.schema_version,
            "timestamp":        self.timestamp.isoformat(),
            "tenant_id":        str(self.tenant_id),
            "producer_service": self.producer_service,
            "correlation_id":   str(self.correlation_id) if self.correlation_id else "",
            "payload":          self.model_dump_json(),
        }


# =============================================================
# TYPED EVENT PAYLOADS
# Specific events with typed payloads for producer clarity.
# =============================================================

class DocumentUploadedEvent(BaseEvent):
    event_type: EventType = EventType.DOCUMENT_UPLOADED

    class Payload(BaseModel):
        document_id:   uuid.UUID
        filename:      str
        content_type:  str
        size_bytes:    int
        uploaded_by:   uuid.UUID

    payload: Payload  # type: ignore[assignment]


class DocumentEmbeddedEvent(BaseEvent):
    event_type: EventType = EventType.DOCUMENT_EMBEDDED

    class Payload(BaseModel):
        document_id:    uuid.UUID
        chunk_count:    int
        model:          str
        provider:       str
        duration_ms:    int

    payload: Payload  # type: ignore[assignment]


class AnalysisCompletedEvent(BaseEvent):
    event_type: EventType = EventType.ANALYSIS_COMPLETED

    class Payload(BaseModel):
        analysis_id:    uuid.UUID
        document_id:    uuid.UUID
        model:          str
        provider:       str
        duration_ms:    int
        output_tokens:  int
        agents_used:    list[str]

    payload: Payload  # type: ignore[assignment]
