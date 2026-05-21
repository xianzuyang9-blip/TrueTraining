# ADR-004: Governance Audit as First-Class Service

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

True Training operates in enterprise and public-sector contexts where AI-generated content and decisions must be explainable, traceable, and auditable. In many target markets (healthcare training, government workforce development, regulated industries), auditability is not optional — it is a compliance requirement.

A common pattern is to add logging and audit trails as afterthoughts, bolted onto existing services. This produces incomplete audit records, inconsistent event schemas, and audit infrastructure that cannot be trusted for compliance purposes.

## Decision

Governance and auditability will be implemented as a **dedicated first-class service** (`governance-service`) from platform initialization. All services emit structured audit events to this service. The governance service is the authoritative record of what the platform decided, why, and on whose behalf.

**Governance service responsibilities:**
- Immutable audit log of all AI decisions and content generation events
- Explainability metadata storage (model used, prompt hash, provider, confidence)
- Compliance report generation
- Anomaly and policy violation flagging
- Tenant-scoped audit access API

**Audit event schema (minimum):**
```
{
  event_id, timestamp, tenant_id, user_id,
  service, action, resource_type, resource_id,
  ai_model, provider, prompt_hash,
  outcome, confidence, flags[]
}
```

All AI inference calls in the `ese-orchestrator` emit a governance event. This is not optional and is enforced at the service contract level.

## Consequences

**Positive:**
- Enterprise buyers can demonstrate AI accountability to their own auditors and regulators
- Explainability is a differentiating product feature, not just a compliance checkbox
- Audit records are complete from day one — no retroactive instrumentation required
- Governance service can evolve into a product (compliance dashboard, audit exports)

**Negative:**
- Every AI action generates an audit event — adds write volume to governance service
- Governance service becomes a dependency for AI-producing services

**Mitigations:**
- Governance events are async (fire-and-forget from the emitting service) — no latency impact
- Governance service uses append-only storage optimized for write throughput
- Graceful degradation: if governance service is unavailable, AI actions continue but are flagged for retroactive audit

## Alternatives Considered

**Centralized logging only (e.g., structured logs to ELK/Datadog):** Insufficient for compliance — logs are not purpose-built for audit, lack schema enforcement, and are not tenant-scoped. Rejected.

**Per-service audit tables:** Fragmented, inconsistent, and impossible to query across services. Rejected.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
