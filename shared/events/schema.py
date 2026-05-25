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

import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field

# fix (I1): explicit public surface — prevents accidental re-export of _utcnow
# and any future internal helpers when consumers do `from .schema import *`
__all__ = [
    "EventType",
    "BaseEvent",
    "DocumentUploadedEvent",
    "DocumentEmbeddedEvent",
    "AnalysisCompletedEvent",
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# =============================================================
# EVENT TYPE REGISTRY
# All valid event types. Adding a type here is the contract.
# =============================================================

class EventType(str, Enum):
    # --- Auth ---
    USER_REGISTERED          = "auth.user.registered"
    USER_LOGIN               = "auth.user.login"
    USER_LOGOUT              = "auth.user.logout"
    TOKEN_REFRESHED          = "auth.token.refreshed"

    # --- Workspace ---
    TENANT_CREATED           = "workspace.tenant.created"
    TENANT_UPDATED           = "workspace.tenant.updated"
    ORG_CREATED              = "workspace.org.created"
    USER_INVITED             = "workspace.user.invited"
    USER_ROLE_CHANGED        = "workspace.user.role_changed"

    # --- Ingestion ---
    DOCUMENT_UPLOADED        = "ingestion.document.uploaded"
    DOCUMENT_PARSED          = "ingestion.document.parsed"
    DOCUMENT_CHUNKED         = "ingestion.document.chunked"
    DOCUMENT_EMBEDDED        = "ingestion.document.embedded"
    DOCUMENT_INDEXED         = "ingestion.document.indexed"
    DOCUMENT_FAILED          = "ingestion.document.failed"

    # --- Analysis ---
    ANALYSIS_REQUESTED       = "analysis.requested"
    ANALYSIS_STARTED         = "analysis.started"
    ANALYSIS_COMPLETED       = "analysis.completed"
    ANALYSIS_FAILED          = "analysis.failed"
    AGENT_TURN_COMPLETED     = "analysis.agent.turn_completed"

    # --- Governance ---
    AUDIT_EVENT_RECORDED     = "governance.audit.recorded"
    POLICY_VIOLATION_FLAGGED = "governance.policy.violation_flagged"

    # --- Notifications ---
    NOTIFICATION_QUEUED      = "notification.queued"
    NOTIFICATION_DELIVERED   = "notification.delivered"
    NOTIFICATION_FAILED      = "notification.failed"


# =============================================================
# BASE EVENT
# All events extend this. Schema version is explicit so
# consumers can handle version differences gracefully.
# =============================================================

class BaseEvent(BaseModel):
    """Immutable record of something that happened in the system.

    All inter-service events extend this class. The envelope fields
    (event_id through correlation_id) are written as top-level keys
    in the Redis Stream entry. Only `payload` carries domain data.
    """

    event_id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        description="Unique identifier for this event instance.",
    )
    event_type: EventType = Field(
        description="Fully-qualified event type string, e.g. 'ingestion.document.uploaded'.",
    )
    schema_version: str = Field(
        default="1.0",
        description="Schema version. Increment on breaking payload changes; never mutate in place.",
    )
    timestamp: datetime = Field(
        default_factory=_utcnow,
        description="UTC timestamp when the event was created.",
    )
    tenant_id: uuid.UUID = Field(
        description="Tenant that owns this event. Used for multi-tenant stream routing.",
    )
    producer_service: str = Field(
        description="Name of the service that emitted this event, e.g. 'ingestion-service'.",
    )
    correlation_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Optional request-chain trace ID. Set by the API Gateway and propagated downstream.",
    )
    payload: Dict[str, Any] = Field(
        default_factory=dict,
        description="Domain-specific event data. Typed per-event subclass via Payload inner model.",
    )

    model_config = {"use_enum_values": True}

    def to_stream_dict(self) -> Dict[str, str]:
        """Serialise for Redis Streams (flat string dict).

        All envelope fields are written as top-level string keys.
        The payload field contains only the domain data — not the
        full event envelope — to prevent double-nesting on consumers.
        """
        # fix (I3): was self.model_dump_json() which serialised the entire
        # event (including all envelope fields) back into the payload key,
        # causing double-nesting: consumers would find event_id, tenant_id
        # etc. duplicated inside payload on deserialization.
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


# =============================================================
# TYPED EVENT PAYLOADS
# Specific events with typed payloads for producer clarity.
# =============================================================

class DocumentUploadedEvent(BaseEvent):
    """Emitted by ingestion-service when a document is successfully stored."""

    event_type: EventType = EventType.DOCUMENT_UPLOADED

    class Payload(BaseModel):
        document_id:  uuid.UUID = Field(description="UUID of the uploaded document.")
        filename:     str       = Field(description="Original filename as provided by the uploader.")
        content_type: str       = Field(description="MIME type of the uploaded file.")
        size_bytes:   int       = Field(description="File size in bytes.")
        uploaded_by:  uuid.UUID = Field(description="UUID of the user who performed the upload.")

    payload: Payload  # type: ignore[assignment]


class DocumentEmbeddedEvent(BaseEvent):
    """Emitted by ingestion-service when a document’s chunks have been embedded."""

    event_type: EventType = EventType.DOCUMENT_EMBEDDED

    class Payload(BaseModel):
        document_id:  uuid.UUID = Field(description="UUID of the embedded document.")
        chunk_count:  int       = Field(description="Number of chunks generated and embedded.")
        model:        str       = Field(description="Embedding model name used.")
        provider:     str       = Field(description="Provider of the embedding model.")
        duration_ms:  int       = Field(description="Wall-clock time for the embedding pass in milliseconds.")

    payload: Payload  # type: ignore[assignment]


class AnalysisCompletedEvent(BaseEvent):
    """Emitted by analysis-engine when all agent turns have completed."""

    event_type: EventType = EventType.ANALYSIS_COMPLETED

    class Payload(BaseModel):
        analysis_id:   uuid.UUID  = Field(description="UUID of the completed analysis.")
        document_id:   uuid.UUID  = Field(description="UUID of the source document.")
        model:         str        = Field(description="Primary model used across agent turns.")
        provider:      str        = Field(description="Model provider.")
        duration_ms:   int        = Field(description="Total wall-clock time for all agent turns.")
        output_tokens: int        = Field(description="Total output tokens consumed across all agents.")
        agents_used:   list[str]  = Field(description="Names of agents that ran to completion.")

    payload: Payload  # type: ignore[assignment]
