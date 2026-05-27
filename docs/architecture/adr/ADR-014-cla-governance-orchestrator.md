# ADR-014: CLA Governance Orchestrator

**Status:** Proposed
**Date:** 2026-05-27
**Deciders:** True Training Platform Team

---

## Context

The pipeline-orchestrator (ADR-009) coordinates the compilation pipeline from document ingestion through Evidence Package assembly. However, the platform lacks a mechanism to ensure that training content is **compliant with its source material** before it enters production.

Without a compliance gate, the pipeline can produce content that drifts from the source document's learning objectives — generating plausible but unverified training material. This is unacceptable in regulated industries where training content must be traceable to authoritative source evidence.

The governance service (ADR-004) records what happened, but it does not **prevent** non-compliant content from being produced. What is needed is a proactive assurance layer that validates a TrainingSpec against source evidence before the pipeline executes on it.

### Problem 1: No Compliance Gate Before Pipeline Execution

The pipeline-orchestrator accepts any TrainingSpec and begins processing. There is no mechanism to verify that the TrainingSpec's learning objectives are grounded in the source document. Non-compliant specs produce non-compliant content — detected only after full pipeline execution, if at all.

### Problem 2: Compliance as a Weighted Dimension Is Insufficient

If compliance were scored as one dimension among many (e.g., a weighted rubric), a TrainingSpec could pass overall while being non-compliant on a critical objective. In regulated contexts, compliance is binary: either the content aligns with the source, or it does not.

### Problem 3: Violation Routing Has No Feedback Loop

When a spec violation is detected downstream (e.g., during quiz generation), there is no structured path back to revise the TrainingSpec. The only option is a full pipeline re-run — wasteful and slow.

---

## Decision

A dedicated **CLA (Curriculum Learning Assurance) governance orchestrator** is introduced. Its role is to validate that a TrainingSpec's learning objectives are grounded in source evidence before the pipeline-orchestrator executes on them.

### Key Decisions

1. **CLA runs once per TrainingSpec, asynchronously, and never blocks the production pipeline.** The pipeline-orchestrator REQUIRES a CLA-approved TrainingSpec as input before running. CLA validation is a precondition, not an inline step.

2. **Compliance alignment is a hard pass/fail gate before scoring, not a weighted dimension.** A TrainingSpec either passes CLA validation or it does not. There is no partial credit for compliance.

3. **The pipeline-orchestrator REQUIRES a CLA-approved TrainingSpec as input before running.** Without CLA approval, the pipeline-orchestrator rejects the run request with a `SPEC_NOT_APPROVED` error.

4. **`spec_violation` event routes back to CLA for surgical revision.** When a violation is detected (either during CLA validation or downstream), a `spec_violation` event is emitted. CLA consumes this event and performs targeted revision of the offending objective — not full re-generation.

5. **CLA validates learning objectives against source evidence using cosine similarity.** Each objective in the TrainingSpec is embedded and compared against the embedded source evidence. Objectives below the similarity threshold are flagged as non-compliant.

6. **Phase 1: CLA runs as a module within pipeline-orchestrator (not a separate service yet).** This avoids the operational overhead of a new service while the CLA contract is being validated. Migration to a standalone service is a Phase 2 decision.

---

## CLA Validation Flow

```
TrainingSpec submitted
    ↓
CLA module validates each objective against source evidence
    ├── cosine_similarity(objective_embedding, evidence_embedding) ≥ threshold → PASS
    └── cosine_similarity(objective_embedding, evidence_embedding) < threshold → FAIL
    ↓
If ALL objectives pass → emit SPEC_APPROVED event → pipeline-orchestrator accepts run
If ANY objective fails → emit SPEC_REJECTED event with violation details
    ↓
spec_violation event → CLA performs surgical revision on failing objectives
    ↓
Revised TrainingSpec → CLA re-validates (loop until approved or max revisions reached)
```

---

## CLA Event Types

| Event | Emitted By | Consumed By | Purpose |
|---|---|---|---|
| `SPEC_APPROVED` | CLA | pipeline-orchestrator | Authorize pipeline execution |
| `SPEC_REJECTED` | CLA | pipeline-orchestrator, governance-service | Record non-compliance |
| `spec_violation` | Any pipeline service | CLA | Route violation back for surgical revision |
| `SPEC_REVISED` | CLA | governance-service | Record revision provenance |

---

## Relationship to Existing ADRs

| ADR | Relationship |
|---|---|
| ADR-004 (Governance) | CLA events are audit-logged to governance-service |
| ADR-006 (Event-Driven) | CLA communicates via the same event bus |
| ADR-009 (Pipeline Orchestrator) | pipeline-orchestrator requires CLA approval before run |
| ADR-003 (Provider Abstraction) | CLA uses the provider abstraction for embedding calls |

---

## Consequences

### Positive
- Non-compliant content cannot enter the pipeline — the gate is enforced at the contract level
- Surgical revision avoids full pipeline re-runs on violation
- CLA validation is evidence-grounded, not subjective
- Audit trail of compliance decisions supports regulated-industry requirements

### Negative
- CLA adds latency before pipeline execution (validation time)
- Phase 1 module coupling means CLA failure impacts pipeline-orchestrator availability
- Cosine similarity threshold requires tuning per domain — a single threshold may not generalize
- Revision loop could cycle if objectives are fundamentally misaligned with source material

### Mitigations
- CLA validation is async — it does not block the pipeline, it is a precondition checked at submission
- Max revision count prevents infinite loops (default: 3)
- Phase 2 standalone service isolates CLA failures from pipeline-orchestrator
- Similarity threshold is tenant-configurable (ADR-005 multi-tenancy)

---

## Phase 1 Definition of Done

- [ ] TrainingSpec model defined with objectives, evidence references, and CLA status field
- [ ] Compliance gate in pipeline-orchestrator rejects runs without CLA-approved TrainingSpec
- [ ] `spec_violation` event type defined and emitted on violation detection
- [ ] CLA validation loop: validate → flag → revise → re-validate (max 3 revisions)
- [ ] `SPEC_APPROVED`, `SPEC_REJECTED`, `SPEC_REVISED` events emitted to governance-service
- [ ] CLA module runs within pipeline-orchestrator process

---

## Alternatives Considered

**Compliance as a weighted scoring dimension:** Simpler to implement — add a compliance score to the existing rubric. Rejected because compliance in regulated contexts is binary. A 70% compliant TrainingSpec is not acceptable.

**CLA as a standalone service from Phase 1:** Cleaner separation of concerns. Rejected for Phase 1 because the CLA contract (event types, validation logic, revision flow) is unvalidated. Running as a module reduces operational overhead while the contract stabilizes. Migration to a standalone service is explicit in the Phase 2 roadmap.

**No CLA — rely on post-hoc governance audit:** The governance service (ADR-004) records violations after they occur. Rejected because detection-after-production is too late for regulated training content. Prevention is cheaper and safer than detection.

**Manual compliance review for every TrainingSpec:** Highest assurance. Rejected because it does not scale and introduces human bottleneck. CLA automates the first-pass validation; human review is reserved for edge cases (ADR-018).

---

*Every architectural decision must be recorded in this registry before implementation begins.*