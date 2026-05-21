# ADR-002: ESE Orchestrator as Isolated Service

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

The TruePresenceESE codebase contains a multi-role AI ensemble orchestration pipeline. True Training requires similar ensemble logic — multiple AI agents collaborating to analyze documents, generate insights, and produce adaptive training content.

The risk is that migrating ESE logic without strict isolation could introduce entangled dependencies (identity logic, session state, UI concerns) that belong to ESE's original context and would contaminate the new platform's clean architecture.

## Decision

The AI ensemble orchestrator (`ese-orchestrator`) will be implemented as a **fully isolated service** with a clean, documented API boundary. It will not share code, schemas, or runtime state with any other service.

**Migration gate for any ESE component:**
- Single concern, documented purpose, no ambiguity
- Low coupling — passes dependency isolation check
- Reusable interface that generalizes cleanly
- If ANY uncertainty exists: re-implement cleanly instead of migrating

**Explicitly excluded from migration:**
- Identity and authentication logic (re-implement from scratch per ADR-005)
- Session or UI state
- Any component that requires pulling in more than one other ESE component to function (monolith rule)

## Consequences

**Positive:**
- ESE ensemble logic can evolve independently without risk to other services
- Clean API boundary enables future replacement or augmentation of the orchestrator
- Prevents "logic bleed" — governance, ingestion, and workspace services remain free of AI orchestration concerns

**Negative:**
- Some ESE utility code that would be straightforward to reuse must be re-implemented
- Slower initialization than a direct lift-and-shift

**Mitigations:**
- Re-implementation of utility functions is low-cost compared to the risk of contamination
- The ESE repo remains available as a reference implementation, not a dependency

## Alternatives Considered

**Direct lift-and-shift from ESE repo:** Faster short-term, but introduces the risk of pulling entangled dependencies into the clean platform. Rejected on contamination grounds.

**Shared library for common ESE utilities:** Introduces coupling between the orchestrator and any service that imports the library. Rejected in favor of service-boundary API calls.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
