# ADR-018: Human Approval Gate Governance Loop

**Status:** Proposed
**Date:** 2026-05-27
**Deciders:** True Training Platform Team

---

## Context

The CLA governance orchestrator (ADR-014) automates compliance validation. The scoring rubric (ADR-015) automates objective quality assessment. Together, they provide automated assurance that training content is compliant and well-formed.

However, full automation is insufficient for certain decisions:

- **High-stakes content** (healthcare, safety-critical training) where an incorrect objective could cause real-world harm
- **Novel or ambiguous source material** where CLA's cosine similarity threshold may not reliably distinguish compliance from drift
- **Edge cases** where the automated system lacks confidence (borderline scores, conflicting evidence)
- **Regulatory requirements** that mandate human review for specific content categories

Conversely, requiring human review for every decision does not scale. The platform needs a mechanism that **defaults to automated processing** but **escalates to human review** when the automated system's confidence is insufficient — and provides a **bypass path** when the automated system's confidence is very high.

---

## Decision

### 1. Human Approval Gate for Compliance-Critical Decisions

A **human approval gate** is introduced for compliance-critical decisions. When triggered, the pipeline pauses and presents an evidence package to a human reviewer. The reviewer can:

- `APPROVE` — content proceeds through the pipeline
- `REVISE` — content is returned for targeted revision with reviewer guidance
- `REJECT` — content is rejected; must be rewritten from source evidence

### 2. Domain-Reproducibility Bypass

If the generated output achieves **≥0.92 cosine similarity** against the **source document** (NOT the test corpus), human review can be bypassed. The content is considered sufficiently aligned with its source that human review adds no value.

Key constraints:

- The similarity threshold is measured against the **source document**, never the test corpus. Bypassing review based on test-set similarity is explicitly forbidden — it would optimize for the test set rather than for source fidelity.
- The default threshold is **0.92**, configurable per tenant (ADR-005 multi-tenancy).
- The bypass decision and similarity score are audit-logged to governance-service (ADR-004).
- Bypass is **per-objective**, not per-TrainingSpec — an individual objective that falls below threshold still requires human review even if other objectives bypass.

### 3. Bypass Threshold Is Configurable Per Tenant

| Tenant Type | Default Threshold | Rationale |
|---|---|---|
| Standard | 0.92 | Balanced automation and oversight |
| Regulated (healthcare, safety) | 0.97 | Higher bar for bypass; most content requires human review |
| Internal/non-critical | 0.88 | Lower bar; faster throughput for low-risk content |

Threshold configuration is stored in the workspace-service (ADR-005) and enforced by the CLA module.

### 4. Evidence Package for Human Review

When human review is triggered, the reviewer receives an **evidence package** containing:

- The objective text
- The source evidence chunks (with highlighting of relevant passages)
- The CLA compliance score and similarity metrics
- The 5-dimension scoring rubric results (ADR-015)
- The Art Director's visual prompt (if applicable, ADR-017)
- Revision history (if this objective was previously revised)
- The reviewer's available actions: APPROVE / REVISE / REJECT

### 5. spec_violation Routes to CLA for Surgical Revision

When a `spec_violation` event is detected (either during human review or downstream), it is routed to the CLA module for **surgical revision** — not full re-generation of the TrainingSpec.

Surgical revision means:

- Only the violating objective is revised
- The rest of the TrainingSpec remains unchanged
- The revision is re-validated through the CLA loop (ADR-014)
- The revision provenance is recorded in the audit trail

Full re-generation is only triggered if the violation is structural (e.g., the source document has been re-ingested with new content that invalidates multiple objectives).

### 6. Review Decisions Are Audit-Logged

Every human review decision is persisted to the governance-service (ADR-004) as a `HUMAN_REVIEW_DECISION` event:

```python
HumanReviewDecision(
    decision_id: uuid
    objective_id: str
    training_spec_id: uuid
    reviewer_id: uuid  # the human reviewer
    tenant_id: uuid
    verdict: Literal["APPROVE", "REVISE", "REJECT"]
    similarity_score: float  # source document cosine similarity
    bypass_eligible: bool  # was this above the bypass threshold?
    review_reason: str  # why human review was triggered
    evidence_package_id: uuid  # what the reviewer saw
    revision_guidance: str | None  # populated on REVISE
    reviewed_at: datetime
)
```

These events are themselves governed — they are immutable, tenant-scoped, and queryable for compliance audits. A regulator can verify not just that content was approved, but **who** approved it, **what evidence** they saw, and **why** human review was triggered.

---

## Human Approval Flow

```
CLA validates objective
    ↓
Compute cosine similarity against source document
    ├── similarity ≥ tenant_threshold → bypass human review → APPROVE (automated)
    └── similarity < tenant_threshold → trigger human review
        ↓
    Present evidence package to reviewer
        ├── reviewer APPROVE → proceed
        ├── reviewer REVISE → route to CLA for surgical revision → re-validate
        └── reviewer REJECT → record rejection; objective must be rewritten
```

---

## Consequences

### Positive
- Human review is triggered only when needed — high-confidence content bypasses automatically
- Bypass threshold is evidence-grounded (source document similarity), not arbitrary
- Configurable threshold respects different risk tolerances across tenant types
- Surgical revision avoids wasting pipeline work on full re-generation
- Review decisions create a complete governance trail — regulators can verify human oversight

### Negative
- Human review introduces latency (minutes to hours, depending on reviewer availability)
- 0.92 threshold requires calibration — too low and poor content bypasses; too high and reviewers are overwhelmed
- Reviewer availability is a capacity constraint — a sudden influx of borderline content creates a review backlog
- Bypass based on source similarity could be gamed if the generation model is tuned to maximize similarity rather than pedagogical quality

### Mitigations
- Human review is async — the pipeline does not block while waiting for a reviewer; other objectives proceed independently
- Threshold calibration is tenant-configurable — starting conservative (0.92) and adjusting based on review outcome data
- Review queue has escalation rules: if a review is pending beyond a configurable timeout, it escalates to a tenant admin
- Bypass similarity is measured against source evidence, not generated text alone — gaming requires reproducing source semantics, which is the desired behavior
- Random audit sampling (configurable percentage) of bypassed content catches threshold errors over time

---

## Alternatives Considered

**Human review for all decisions:** Maximum assurance. Rejected because it does not scale. A TrainingSpec with 20 objectives requiring human review for each would create an unsustainable review burden. Automated bypass for high-confidence content is necessary.

**No human review — full automation:** Maximum throughput. Rejected because regulated domains require human accountability for content decisions. An AI-only approval process is not acceptable for healthcare or safety-critical training.

**Bypass based on test corpus similarity:** Would enable validation against a known-good reference set. Rejected because it optimizes for the test set rather than source fidelity. A model could achieve high test-corpus similarity while drifting from the actual source document — a form of overfitting that defeats the purpose of compliance validation.

**Consensus review (multiple reviewers):** Higher decision quality. Rejected for Phase 1 due to operational complexity. Phase 2 may introduce multi-reviewer consensus for the most critical content categories.

---

*Every architectural decision must be recorded in this registry before implementation begins.*