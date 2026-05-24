# ADR-002: Analysis Engine as Isolated Service

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

True Training requires a sophisticated multi-role AI ensemble orchestration pipeline to analyze documents, generate insights, and produce adaptive training content. The core invention is the **document → intelligence pipeline**: the ability to ingest institutional documents and produce structured, auditable, adaptive intelligence from them.

The risk is that migrating legacy orchestration logic without strict isolation could introduce entangled dependencies (identity logic, session state, UI concerns) that belong to external contexts and would contaminate the platform's clean architecture.

## Decision

The AI ensemble orchestrator (`analysis-engine`) will be implemented as a **fully isolated service** with a clean, documented API boundary. It will not share code, schemas, or runtime state with any other service.

**Migration gate for any orchestration component:**
- Single concern, documented purpose, no ambiguity
- Low coupling — passes dependency isolation check
- Reusable interface that generalizes cleanly
- If ANY uncertainty exists: re-implement cleanly instead of migrating

**Explicitly excluded from migration:**
- Identity and authentication logic (re-implement from scratch per ADR-005)
- Session or UI state
- Any component that requires pulling in more than one other orchestration component to function (monolith rule)

## Consequences

**Positive:**
- Ensemble logic can evolve independently without risk to other services
- Clean API boundary enables future replacement or augmentation of the engine
- Prevents "logic bleed" — governance, ingestion, and workspace services remain free of AI orchestration concerns

**Negative:**
- Some utility code that would be straightforward to reuse must be re-implemented
- Slower initialization than a direct lift-and-shift

**Mitigations:**
- Re-implementation of utility functions is low-cost compared to the risk of contamination
- The legacy orchestration repo remains available as a reference implementation, not a dependency

## Alternatives Considered

**Direct lift-and-shift from legacy repo:** Faster short-term, but introduces the risk of pulling entangled dependencies into the clean platform. Rejected on contamination grounds.

**Shared library for common utilities:** Introduces coupling between the engine and any service that imports the library. Rejected in favor of service-boundary API calls.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
