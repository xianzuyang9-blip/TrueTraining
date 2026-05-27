# ADR-015: Objective Validation Scoring Rubric

**Status:** Proposed
**Date:** 2026-05-27
**Deciders:** True Training Platform Team

---

## Context

The CLA governance orchestrator (ADR-014) establishes a compliance gate that checks whether learning objectives are grounded in source evidence. But compliance alone does not determine whether an objective is **well-formed**. A compliant objective can still be vague, unverifiable, or pedagogically unsound.

The platform needs a structured, reproducible method to evaluate the quality of individual learning objectives — not just whether they are traceable to source material, but whether they are specific enough to teach, measurable enough to assess, and sound enough to learn from.

Without a rubric, objective quality is subjective and reviewer-dependent. Two reviewers may reach different verdicts on the same objective, producing inconsistent TrainingSpecs and downstream content of variable quality.

---

## Decision

A **5-dimension scoring rubric** is adopted for objective validation. Each dimension is scored on a 0–4 scale (5 levels). Compliance is a **hard gate** checked before scoring — non-compliant objectives receive a `REVISE` verdict without scores.

### The Five Dimensions

| Dimension | Definition | Score 0 | Score 4 |
|---|---|---|---|
| **Accuracy** | Is the objective factually correct relative to source evidence? | Contradicts source | Fully consistent with source |
| **Completeness** | Does the objective cover the intended scope from the source? | Missing critical scope | Covers all relevant source scope |
| **Verifiability** | Can the objective's achievement be measured or observed? | No measurable outcome | Clear, observable assessment criteria |
| **Pedagogical Soundness** | Is the objective structured for effective learning? | No learning structure | Aligned with Bloom's taxonomy level, scaffolded |
| **Specificity** | Is the objective precise and unambiguous? | Vague or generic | Precise action verb, scoped context, clear boundary |

### Scoring Scale (Per Dimension)

| Score | Meaning |
|---|---|
| 0 | Failing — objective is fundamentally deficient in this dimension |
| 1 | Weak — significant improvement required |
| 2 | Adequate — meets minimum threshold but lacks rigor |
| 3 | Strong — meets the quality standard for production |
| 4 | Excellent — exceeds standard; no improvement needed |

### Verdict Logic

| Verdict | Condition | Action |
|---|---|---|
| `APPROVE` | All dimensions ≥ 3 | Objective is approved for pipeline execution |
| `REVISE` | Any dimension scored 1–2 | Objective is returned for targeted revision with dimension-specific feedback |
| `REJECT` | Any dimension scored 0 | Objective is fundamentally deficient; must be rewritten from source evidence |

### Compliance Gate (Pre-Scoring)

Compliance (ADR-014) is checked **before** scoring. If an objective fails CLA compliance validation:

- No dimension scores are computed
- The objective receives an automatic `REVISE` verdict
- The compliance failure reason is attached as revision guidance

This ordering is intentional: scoring a non-compliant objective wastes computation and produces misleading signals.

### Evidence Grounding

Each dimension score **must cite specific source text.** A score without evidence citation is invalid. This ensures:

- Scores are reproducible — different reviewers (or LLM passes) should reach the same verdict given the same evidence
- Revision guidance is actionable — the objective author knows exactly which source passage to consult
- Audit trail (ADR-004) captures the evidentiary basis of every scoring decision

---

## Scoring Contract

```python
ObjectiveScore(
    objective_id: str
    dimensions: dict[
        Literal["accuracy", "completeness", "verifiability",
                "pedagogical_soundness", "specificity"],
        DimensionScore(
            score: int  # 0-4
            evidence_citation: str  # source text reference
            rationale: str  # why this score
        )
    ]
    verdict: Literal["APPROVE", "REVISE", "REJECT"]
    compliance_status: Literal["pass", "fail"]  # checked before scoring
    revision_guidance: str | None  # populated on REVISE or REJECT
)
```

---

## Automated Scoring via LLM

**Phase 1:** Scoring is performed by an LLM call through the provider abstraction layer (ADR-003). The LLM receives:

- The objective text
- The relevant source evidence passages
- The rubric definition
- Few-shot examples of scored objectives at each level

The LLM returns structured `ObjectiveScore` objects. This enables scalability — every objective in every TrainingSpec is scored, not just a sample.

**Phase 2:** Human review is introduced for:

- Objectives scored at the boundary (any dimension = 2 or 3)
- High-stakes domains (healthcare, safety-critical training)
- Random audit sampling (configurable per tenant)

Human reviewers use the same rubric and evidence citation requirements. Their scores override LLM scores and are flagged as `human_reviewed` in the audit trail.

---

## Consequences

### Positive
- Objective quality is measured, not guessed — reproducible across reviewers and LLM passes
- Compliance gate prevents wasted scoring on non-compliant objectives
- Evidence-grounded scores produce actionable revision guidance
- 5-level scale provides meaningful granularity without overwhelming reviewers
- Automated scoring in Phase 1 enables full coverage at scale

### Negative
- 5 dimensions × 5 levels = 25 possible score profiles per objective — complexity surface
- LLM scoring in Phase 1 may exhibit inconsistency across runs (temperature sensitivity)
- Evidence citation requirement increases prompt complexity and token cost
- Rubric calibration across domains requires ongoing maintenance

### Mitigations
- Verdict logic collapses 25 profiles into 3 outcomes — operational simplicity is preserved
- LLM scoring uses temperature=0 and structured output mode for determinism
- Evidence citation is enforced at the schema level — scores without citations are rejected by the contract
- Rubric definitions are versioned in the PromptRegistry (ADR-009) — updates are tracked

---

## Alternatives Considered

**3-dimension rubric (Accuracy, Relevance, Clarity):** Simpler. Rejected because it conflates verifiability with clarity and omits pedagogical soundness — both are distinct concerns that require independent assessment.

**Binary pass/fail per dimension:** Easier to implement. Rejected because it loses the gradient between "weak but salvageable" (1–2) and "strong but not perfect" (3–4). The REVISE verdict depends on this distinction.

**100-point scale per dimension:** Fine-grained. Rejected because 100-point scales create false precision — reviewers (human or LLM) cannot reliably distinguish between a 73 and a 74 on a learning objective.

**No automated scoring — human review only:** Highest quality per objective. Rejected because it does not scale. A single source document may produce 20+ objectives; manual scoring of every objective across every TrainingSpec is a bottleneck.

---

*Every architectural decision must be recorded in this registry before implementation begins.*