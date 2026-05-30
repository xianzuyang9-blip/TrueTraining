# ADR-015: Objective Validation and Evidence-Grounded Scoring Rubric

**Status:** Accepted  
**Date:** 2026-05-27  
**Deciders:** True Training Platform Team  

---

## Context

The CLA governance orchestrator (ADR-014) requires a deterministic, auditable mechanism for deciding whether a proposed learning objective should be approved, revised, or rejected. Without a formal scoring model, the CLA decision is effectively a prompt-level judgment — opaque, non-reproducible, and indefensible under audit.

The scoring rubric defined in this ADR makes objective quality **measurable, explainable, and consistent across tenants**. It is the mechanism that separates TrueTraining's CLA from a "smart prompt" and makes it a decision engine.

---

## Decision

### Scoring Dimensions

Every proposed learning objective is scored across five dimensions, each on a 0–5 scale:

#### 1. Evidence Coverage (0–5)
Does the retrieved knowledge base explicitly support this objective?

| Score | Meaning |
|---|---|
| 5 | Directly and explicitly supported in multiple source chunks |
| 4 | Supported in a single authoritative source chunk |
| 3 | Partially supported — relevant content exists but doesn't fully justify the objective |
| 1 | Weakly inferred — the connection requires significant interpretive leap |
| 0 | No support found in retrieved evidence |

#### 2. Specificity (0–5)
Is the objective precise and measurable as written?

| Score | Meaning |
|---|---|
| 5 | Precise, uses a measurable action verb (Bloom's taxonomy Level 3+), clearly bounded |
| 3 | Moderately defined — action is clear but scope is ambiguous |
| 1 | Vague aspiration — "understand", "appreciate", "be aware of" |
| 0 | Not a learning objective — a topic heading or a statement of intent |

#### 3. Operational Relevance (0–5)
Does this objective map to a real job function or operational need for the target audience?

| Score | Meaning |
|---|---|
| 5 | Critical job function — a person in this role must be able to do this |
| 4 | Important supporting skill — directly enables critical functions |
| 3 | Useful but secondary — good to know, not essential |
| 1 | Marginal — academic or background knowledge with limited operational application |
| 0 | Irrelevant to the stated audience and role |

#### 4. Compliance Alignment (HARD GATE + 0–5 score)
Does this objective align with applicable compliance requirements? Is it legally safe to teach?

**This dimension operates as both a hard gate and a weighted score.**

- A score of **0** (risky or ambiguous) triggers an automatic `REJECT` flag on the objective, regardless of the aggregate score. The objective is routed to human escalation, not the rework loop.
- A score of **1** (ambiguous) triggers a `REVISE` flag and is not approved without explicit human review.

| Score | Meaning |
|---|---|
| 5 | Explicitly required by applicable regulation, standard, or policy |
| 4 | Strongly aligned with compliance expectations |
| 3 | Neutral — no compliance dimension |
| 1 | Ambiguous — may conflict with policy; requires human review |
| 0 | Risky — likely in conflict with regulation or legal standard; automatic REJECT |

#### 5. Customer Intent Match (0–5)
Does this objective reflect what the customer actually asked for, based on the uploaded documents and any explicit instructions?

| Score | Meaning |
|---|---|
| 5 | Explicitly and directly requested by the customer's source material |
| 4 | Clearly implied by the customer's content and context |
| 3 | Reasonably inferred from the overall document purpose |
| 1 | Extrapolated — the system added this; the customer did not ask for it |
| 0 | Contradicts customer intent or is clearly outside the document scope |

---

### Weighted Formula

```
Final Score =
  (Evidence Coverage    × 0.35)
+ (Operational Relevance × 0.20)
+ (Compliance Alignment  × 0.20)
+ (Customer Intent Match × 0.15)
+ (Specificity           × 0.10)
```

**Design rationale for weights:**

- **Evidence at 35%** is the anchor. An unsupported objective should not pass regardless of any other dimension.
- **Compliance at 20% + hard gate** reflects the enterprise, regulated-industry context. A compliance-risky objective is a legal liability, not just a content quality issue.
- **Operational Relevance at 20%** ensures the system produces training that is useful, not just accurate.
- **Customer Intent at 15%** (raised from the initially proposed 10%) ensures the CLA does not systematically substitute technically correct content for what the customer actually needs. Intent misalignment is not recoverable in the rework loop.
- **Specificity at 10%** (reduced from the initially proposed 15%) — specificity is partly recoverable via the rework loop (an objective can be sharpened); intent misalignment cannot.

### Decision Thresholds

| Score | Decision | Action |
|---|---|---|
| ≥ 0.80 | `APPROVE` | Objective included in `TrainingSpec` |
| 0.50–0.79 | `REVISE` | Routed to rework loop; unsupported elements removed |
| < 0.50 | `REJECT` | Removed from spec; logged in `missing_evidence` |
| Compliance = 0 | `REJECT` (hard) | Human escalation required; not routed to rework loop |
| Compliance = 1 | `REVISE` (flagged) | Human review required before approval |

### System-Level Decision (Spec-Wide)

Once all objectives are scored, the CLA computes a system-level decision:

| Coverage Rate | Decision |
|---|---|
| ≥ 80% objectives APPROVED | `APPROVE` spec |
| 50–79% APPROVED | `REVISE` spec — rework loop runs |
| < 50% APPROVED | `REJECT` spec — customer notified, spec not generated |

---

### CLA Output Contract

Every CLA run produces a structured output record stored as a `TrainingSpec` (see ADR-014):

```json
{
  "decision": "APPROVE | REVISE | REJECT",
  "objectives": [
    {
      "text": "objective string",
      "score": 0.0,
      "dimension_scores": {
        "evidence_coverage": 0,
        "specificity": 0,
        "operational_relevance": 0,
        "compliance_alignment": 0,
        "customer_intent_match": 0
      },
      "evidence_strength": "high | medium | low | none",
      "evidence_citations": ["chunk_id_1", "chunk_id_2"],
      "flags": [],
      "decision": "APPROVE | REVISE | REJECT"
    }
  ],
  "risk_flags": [],
  "missing_evidence": [],
  "compliance_escalations": [],
  "summary": {
    "avg_score": 0.0,
    "coverage_rate": 0.0,
    "approved_count": 0,
    "revised_count": 0,
    "rejected_count": 0,
    "escalated_count": 0
  }
}
```

---

## Consequences

### Positive
- Objective quality is measurable, auditable, and explainable — reviewers see scores and evidence, not just a list of objectives
- Compliance hard gate prevents legally risky content from being silently approved
- Customer Intent weight at 15% prevents the CLA from producing technically correct but commercially useless training
- The output contract is a stable API — downstream systems depend on it without caring about the scoring internals

### Negative
- Dimension scoring requires the CLA agent to retrieve evidence and score per-objective — latency scales with the number of objectives
- Threshold values (0.80 APPROVE, 0.50 REVISE) are initial estimates and will need calibration against real customer data
- Compliance Alignment scoring requires the CLA to have access to applicable regulatory context — this is tenant-configurable but adds complexity

### Mitigations
- Latency: evidence retrieval is parallelisable across objectives — all `retrieve_evidence` calls can run concurrently
- Threshold calibration: thresholds are tenant-configurable overrides, allowing regulated tenants to set higher bars
- Compliance context: stored as a tenant configuration object accessible to the CLA at runtime

---

## Alternatives Considered

**Binary pass/fail per objective:** Simpler but produces no gradation — a 0.81 objective and a 0.51 objective receive the same treatment despite meaningfully different evidence quality.

**Single evidence score only:** Reduces the scoring surface but loses the operational relevance and customer intent dimensions, which are the most important quality signals for enterprise training content.

**LLM-judged scoring (no rubric):** Non-deterministic, non-auditable, and inconsistent across runs. Explicitly rejected — the scoring rubric exists precisely to replace LLM judgment with a structured decision function.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
