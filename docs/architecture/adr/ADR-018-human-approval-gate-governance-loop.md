# ADR-018: Human Approval Gate in the CLA Governance Loop

**Status:** Accepted  
**Date:** 2026-05-27  
**Deciders:** True Training Platform Team  

---

## Context

The CLA governance orchestrator (ADR-014) produces a `TrainingSpec` with an automated `APPROVE`, `REVISE`, or `REJECT` decision. For most tenants and most content, the automated decision is sufficient. However, several conditions exist where automated approval alone is not appropriate:

- **Regulated industries** — healthcare, government, safety-critical operations — where a human subject-matter expert must attest that the learning objectives are correct before training is delivered
- **High-stakes compliance training** — where incorrect objectives have legal or safety consequences
- **Novel content domains** — where the CLA's evidence base is sparse and automated confidence is low
- **Compliance score flags** — where any objective scored 0 or 1 on Compliance Alignment (ADR-015) requires human review before proceeding

The human approval gate must be designed so that **reviewers are validating evidence, not rubber-stamping scores.** A reviewer who sees only a list of objectives and aggregate scores will approve almost anything that looks reasonable — cognitive load and time pressure collapse review quality. The gate is only meaningful if it presents the evidence chain behind each objective so the reviewer is making an informed decision.

---

## Decision

### The Gate Is Tenant-Configurable

The human approval gate is **off by default** for standard tenants and **on by default** for tenants configured as `compliance_mode: strict`. Tenant policy controls:

- Whether the gate activates for all specs or only for specs with flagged objectives
- The maximum review window (e.g., 48 hours) before the spec is auto-expired
- Whether a single reviewer approval is sufficient or two reviewers are required (four-eyes principle)

### What Reviewers See

The human approval interface MUST surface the following for each objective, not just the objective text and score:

```
Objective: "Identify the three conditions under which emergency shutdown
            procedures must be initiated, as defined in Section 4.2 of
            the Operational Safety Manual."

Score: 0.87 — APPROVED by CLA

Evidence:
  [1] Section 4.2, Operational Safety Manual (similarity: 0.94)
      "Emergency shutdown must be initiated under the following
       conditions: (a) pressure exceeds 150 PSI..."
  [2] Section 4.3, Operational Safety Manual (similarity: 0.81)
      "Supervisors are responsible for initiating shutdown..."

Dimension Scores:
  Evidence Coverage:     5/5
  Operational Relevance: 5/5
  Compliance Alignment:  5/5
  Customer Intent Match: 4/5
  Specificity:           4/5

Flags: none
```

This presentation forces the reviewer to engage with the evidence, not just the score. A reviewer who disagrees with the evidence quality can override the CLA decision with a written reason that is stored in `audit_events`.

### Reviewer Actions

For each objective, a reviewer can:

| Action | Effect |
|---|---|
| `APPROVE` | Objective proceeds to TrainingSpec |
| `REJECT` | Objective removed; reason logged in audit_events |
| `REQUEST_REVISION` | Objective flagged; customer notified to provide additional source material |
| `OVERRIDE_APPROVE` | Approves despite low CLA score; requires written justification; logged with reviewer identity |

For the overall spec, a reviewer can:

| Action | Effect |
|---|---|
| `APPROVE_SPEC` | spec_status → APPROVED; TrainingSpecApprovedEvent emitted |
| `REJECT_SPEC` | spec_status → REJECTED; customer notified |
| `REQUEST_MORE_EVIDENCE` | spec_status → PENDING_EVIDENCE; customer prompted to upload additional documents |

### What Is Stored

Every reviewer action is written to `audit_events` with:

```python
AuditEvent(
    event_type="spec_review_decision",
    producer_service="cla-service",
    resource_type="training_spec",
    resource_id=spec_id,
    user_id=reviewer_id,   # the actual reviewer, extracted from JWT
    outcome={
        "action": "APPROVE | REJECT | OVERRIDE_APPROVE | REQUEST_REVISION",
        "objective_id": objective_id,  # if per-objective action
        "justification": "...",         # required for OVERRIDE_APPROVE
        "reviewer_notes": "..."
    },
    flags=["human_reviewed", "override"]  # "override" if OVERRIDE_APPROVE
)
```

This makes the human approval decision as auditable as the CLA automated decision.

### Bypass Conditions

The human approval gate may be bypassed (even for `compliance_mode: strict` tenants) under the following condition:

**Domain reproducibility bypass:** If a new set of source documents is sufficiently similar (cosine similarity ≥ 0.92 at the document level) to a previously reviewed and approved spec for the same tenant, and the resulting objectives are sufficiently similar (≥ 90% overlap by semantic similarity), the new spec inherits the previous approval. The bypass is logged in `audit_events` with the reference `spec_id`.

This is intentionally conservative. The bypass condition is **domain reproducibility** (same documents, same tenant, same domain), not test corpus regression. It is designed for use cases like:
- Updated versions of the same policy manual (minor edits)
- Re-runs of the same course spec for a new cohort

It is NOT designed for:
- Novel customer content (new domain, new documents)
- Content that triggered compliance flags in the previous run

### Gate Positioning in the Async Flow

```
CLA automated decision → TrainingSpec (status: PENDING_REVIEW)
        ↓
Notification sent to reviewer(s)
        ↓
Reviewer acts within review window
        ↓
   APPROVE_SPEC → spec_status = APPROVED → TrainingSpecApprovedEvent
   REJECT_SPEC  → spec_status = REJECTED → customer notified
   [timeout]    → spec_status = EXPIRED  → customer notified
        ↓
Production pipeline triggered only on APPROVED
```

The gate does not block the customer from seeing their spec while it is under review. The customer can view the draft spec, the CLA scores, and the evidence citations while review is pending — they just cannot trigger production pipeline execution until the spec is approved.

### Events Added to `shared/events/schema.py`

```python
EventType.SPEC_REVIEW_REQUESTED   = "cla.spec.review_requested"
EventType.SPEC_APPROVED           = "cla.spec.approved"
EventType.SPEC_REJECTED           = "cla.spec.rejected"
EventType.SPEC_REVISION_REQUESTED = "cla.spec.revision_requested"
EventType.SPEC_EXPIRED            = "cla.spec.expired"
```

---

## Relationship to Governance (ADR-004)

The human approval gate makes the governance record complete: not just what the AI decided, but **whether a qualified human reviewed it and agreed.** For regulated-industry customers, the combination of CLA automated decision + human reviewer approval + evidence citations constitutes a defensible record of why a course teaches what it teaches.

---

## Consequences

### Positive
- Regulated-industry customers can satisfy audit requirements that AI-generated content was reviewed by a qualified human
- Evidence-first review presentation prevents rubber-stamp approvals
- Override actions are logged with reviewer identity — accountability is clear
- Domain reproducibility bypass prevents the gate from becoming a recurring bottleneck for stable, well-established content domains
- The gate is tenant-configurable — casual self-paced learning platforms can operate fully automated

### Negative
- Human review adds latency to the "upload → generate" flow for strict-mode tenants
- Review quality depends on reviewers engaging with the evidence — the UI must make this the path of least resistance
- The four-eyes principle (two reviewers required) doubles review latency for the highest-stakes tenants

### Mitigations
- The customer can see their draft spec while review is pending — they are not blocked from understanding what the course will cover
- Review window timeouts with clear notifications prevent specs from languishing indefinitely
- The bypass condition eliminates review overhead for stable, reproducible content

---

## Phase 1 Definition of Done

- [ ] `spec_status` field on `TrainingSpec` model with states: `draft | pending_review | approved | rejected | expired`
- [ ] Review API: `POST /specs/{spec_id}/review` accepting reviewer action and justification
- [ ] Reviewer presentation endpoint: `GET /specs/{spec_id}/review-package` returning objectives + evidence + scores
- [ ] Audit event written on every reviewer action
- [ ] `TrainingSpecApprovedEvent` triggers production pipeline
- [ ] Review window timeout job (async, configurable per tenant)
- [ ] Domain reproducibility bypass logic implemented and logged
- [ ] All five `SPEC_*` event types added to `shared/events/schema.py`
- [ ] `compliance_mode` tenant configuration field

---

## Alternatives Considered

**No human gate — fully automated:** Appropriate for general self-paced learning. Incompatible with regulated-industry compliance requirements where human attestation of content accuracy is mandatory.

**Human gate on every spec regardless of tenant config:** Maximum safety but eliminates the platform's speed advantage for standard tenants. Rejected in favour of tenant-configurable gate.

**Test corpus regression as bypass condition:** Rejected. A regression corpus works for detecting drift in an already-validated domain but TrueTraining processes novel customer content by definition. Domain reproducibility is the correct bypass condition — it is based on actual document similarity to a previously reviewed spec, not on performance against a synthetic test set.

**Reviewer sees score summary only (no evidence):** Explicitly rejected. A reviewer who sees only scores and objective text will approve almost anything plausible. The gate is only meaningful if the reviewer is validating the evidence chain, not the score.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
