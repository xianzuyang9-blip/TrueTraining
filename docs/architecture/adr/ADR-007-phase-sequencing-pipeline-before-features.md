# ADR-007: Phase Sequencing — Pipeline Before Features

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

True Training's long-term vision includes a broad set of advanced capabilities: AI avatars, simulation environments, enterprise billing, agent debate systems, mobile applications, and more. There is natural pressure — from stakeholders, product thinking, and developer enthusiasm — to build visible features early.

The platform's core invention, however, is not any of these features. It is the **document → intelligence pipeline**: the ability to ingest institutional documents and produce structured, auditable, adaptive intelligence from them. Without this pipeline being stable, correct, and auditable, every feature built on top of it is built on an unverified foundation.

## Decision

**The document → intelligence pipeline must be stable and auditable before any Phase 2+ features are built.**

Phase 1 is complete when and only when:
1. Documents can be ingested, chunked, embedded, and stored with full tenant isolation
2. The ESE orchestrator can process ingested documents through the ensemble pipeline and produce structured outputs
3. Every AI decision in the pipeline has a corresponding governance audit record
4. The pipeline is observable — structured logs, correlation IDs, and event traces are in place
5. Integration tests cover the full document → intelligence path end-to-end

**Explicitly deferred to Phase 2 or later:**
- AI avatars or persona simulation
- Agent debate / multi-agent adversarial systems
- Enterprise billing and subscription management
- Mobile applications
- Advanced reporting dashboards
- Public API / developer platform

**The gate rule:** If a proposed work item cannot demonstrate that it directly advances the document → intelligence pipeline to the Phase 1 completion criteria above, it is deferred. No exceptions without a new ADR.

## Consequences

**Positive:**
- The platform's core invention is proven before resources are spent on features
- Enterprise buyers can evaluate the pipeline's correctness and auditability before committing
- Phase 2 features are built on a verified, observable foundation — not assumptions
- Team focus is preserved during the highest-risk initialization period

**Negative:**
- Features that are visible and exciting to stakeholders are deliberately deprioritized
- External pressure to show "more" must be actively managed

**Mitigations:**
- Architecture reference document (this dashboard) is the artifact for communicating phase scope to stakeholders
- Phase 1 completion criteria are explicit and measurable — not subjective
- Phase 2 roadmap is documented and visible, signaling that deferred work is planned, not abandoned

## Alternatives Considered

**Feature-parallel development:** Build pipeline and features simultaneously to accelerate time-to-demo. Rejected because features built on an unverified pipeline will require rework when the pipeline changes, and governance auditability cannot be validated retroactively.

**MVP-first (minimal visible product):** Prioritize the most user-visible surface (UI, onboarding) to generate early feedback. Rejected because the platform's value proposition is intelligence infrastructure — a polished UI over an unverified pipeline is not an honest MVP.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
