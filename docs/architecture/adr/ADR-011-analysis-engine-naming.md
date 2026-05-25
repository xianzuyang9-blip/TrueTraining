# ADR-011: Service Naming — `analysis-engine` as Canonical Name for ESE Orchestrator

**Status:** Accepted
**Date:** 2026-05-25
**Deciders:** True Training Platform Team

---

## Context

ADR-001 listed the AI ensemble orchestration service as `ese-orchestrator` (Ensemble Semantic Engine orchestrator). During Phase 1 implementation, the service was created and developed under the name `analysis-engine`.

This created a naming drift between the architectural record (ADR-001) and the codebase, which was identified during the first ADR compliance review on 2026-05-25.

The two names refer to the same service. This ADR formally resolves the discrepancy.

---

## Decision

The canonical service name is **`analysis-engine`**.

Rationale:

1. **Implemented name wins.** The service directory, Docker Compose entry, API routes, inter-service references in the api-gateway, and all ADR-002 implementation documentation use `analysis-engine`. Renaming the codebase to match the ADR-001 label would touch more files than updating the ADR record.

2. **`analysis-engine` is more descriptive at the API boundary.** External callers (api-gateway, pipeline-orchestrator) call `/analyses` endpoints. The name `analysis-engine` maps directly to what the service does from the caller's perspective. `ese-orchestrator` is an internal architectural label that would require explanation at every API integration point.

3. **`ese-orchestrator` remains valid as an architectural concept.** The Ensemble Semantic Engine (ESE) is the *internal reasoning model* — the multi-agent ensemble logic. `analysis-engine` is the *service name*. These are not in conflict: the analysis-engine service *contains* the ESE orchestration logic. ADR-002 (which governs the ESE orchestrator as an isolated service) remains fully applicable to `analysis-engine`.

---

## Amendments

**ADR-001 is amended** by this decision: the service previously listed as `ese-orchestrator` is now recorded as `analysis-engine` in the Phase 1 service inventory. ADR-001 is not re-issued; this ADR is the amendment record.

---

## Naming Convention Going Forward

| Context | Name to use |
|---|---|
| Service directory, Docker Compose, API routes | `analysis-engine` |
| ADR references to the service | `analysis-engine` |
| Internal discussion of the multi-agent reasoning model | "ESE" or "ensemble logic" |
| ADR-002 (isolation requirements) | Applies to `analysis-engine` without modification |

---

## Consequences

### Positive
- Naming is now consistent across code and architecture docs
- No code changes required — the implemented name is adopted as canonical
- `ese-orchestrator` as a concept is preserved for internal architecture discussions without polluting the service API surface

### Negative
- Anyone reading ADR-001 in isolation will see `ese-orchestrator` and need to follow the amendment reference to this ADR for the current name

### Mitigations
- ADR-001 will have an amendment note added at its header pointing to ADR-011 (tracked as a documentation task, not a new ADR)

---

## Alternatives Considered

**Rename codebase to `ese-orchestrator`:** Consistent with ADR-001 as written. Rejected — the cost (touching service directory, Dockerfiles, api-gateway route config, all import paths) far exceeds the benefit of matching a label in an ADR that predates implementation.

**Leave the discrepancy unresolved:** Creates confusion for reviewers and new engineers. Rejected — unresolved naming drift is a maintenance liability that compounds over time.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
