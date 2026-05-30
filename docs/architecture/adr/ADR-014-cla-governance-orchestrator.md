# ADR-014: CLA Governance Orchestrator as a Separate Service

**Status:** Accepted  
**Date:** 2026-05-27  
**Deciders:** True Training Platform Team  

---

## Context

TrueTraining's content production pipeline (managed by `pipeline-orchestrator`) sequences ingestion → analysis → curriculum → pedagogy → quiz → module rendering. As designed, this pipeline is optimistic: it retries on failure, moves forward incrementally, and prioritizes throughput.

The brainstorming and architectural review of May 2026 identified a missing governance layer: **a system that proves what a course *should* teach before anything is generated**. Without this layer, the content pipeline operates on unconstrained LLM inference — objectives are plausible-sounding but not necessarily evidence-grounded, defensible, or compliant.

A Chief Learning Architect (CLA) agent was proposed to fill this gap. The key design question was: does the CLA live inside `pipeline-orchestrator`, or does it run as a separate concern?

The answer is architectural, not just organisational. The production orchestrator and the governance orchestrator have **fundamentally different failure contracts**:

| Dimension | `pipeline-orchestrator` | CLA Governance Orchestrator |
|---|---|---|
| Failure philosophy | Optimistic — retry, skip, continue | Pessimistic — block until resolved |
| Primary concern | Throughput and content quality | Correctness and evidence defensibility |
| Retry behaviour | Retry failed agents, emit partial results | Never silently pass an unsupported objective |
| Output | Generated content artifacts | Signed, immutable `TrainingSpec` |
| Frequency | Once per module / per content artifact | **Once per training specification** |
| Latency tolerance | Near real-time preferred | Async background job acceptable |

Collapsing these two orchestrators into one would force correctness decisions ("is this objective evidence-grounded?") to share failure-handling logic with billing decisions ("should we retry this expensive LLM call?"). That is the failure mode that causes hallucinations to be silently promoted into published training content.

---

## Decision

The CLA governance orchestrator is implemented as a **dedicated service** (`cla-service`) that is architecturally and operationally separate from `pipeline-orchestrator`.

### Core Principle

**The CLA runs once per training specification. It does not run per content artifact, per module, or per quiz question.**

The CLA produces exactly one artifact: a **signed `TrainingSpec`**. Once that spec carries a CLA `APPROVE` status, the production pipeline executes deterministically against it. The production pipeline does not call back to the CLA during content generation.

### The `TrainingSpec` Contract

The `TrainingSpec` is an immutable, tenant-scoped document containing:

```python
TrainingSpec(
    spec_id:              uuid      # globally unique, used as production pipeline input
    tenant_id:            uuid      # mandatory tenant scope
    source_document_ids:  list[uuid]  # documents the spec was grounded against
    knowledge_graph_snapshot_id: uuid  # the specific graph version CLA used
    approved_objectives:  list[ObjectiveRecord]  # scored, evidence-cited
    cla_decision:         str       # "APPROVE" | "REVISE" | "REJECT"
    cla_score_summary:    dict      # avg_score, coverage_rate, per-objective scores
    evidence_citations:   list[CitationRecord]  # chunk_ids supporting each objective
    governance_event_id:  uuid      # links to audit_events table
    spec_status:          str       # "draft" | "pending_review" | "approved" | "rejected"
    created_at:           datetime
    approved_at:          datetime | None
)
```

### The `pipeline-orchestrator` Constraint

**`pipeline-orchestrator` MUST NOT accept a pipeline run request without a valid `spec_id` that resolves to an `APPROVED` `TrainingSpec`.** The `POST /pipeline/run` endpoint must be updated to require `spec_id` as a mandatory field. A pipeline run attempted without an approved spec returns `HTTP 422 Unprocessable Entity`.

This constraint closes the current gap where `POST /pipeline/run` accepts only a `document_id` and can be triggered with no governance gate.

### Async Execution Model

The CLA governance orchestrator runs as a fully async background job. The customer-facing flow is:

```
1. Customer uploads documents → ingestion completes → event fires
2. CLA service picks up DocumentEmbeddedEvent (async)
3. CLA runs full LangGraph loop (30–120 seconds depending on document size)
4. TrainingSpec written to DB, TrainingSpecReadyEvent emitted
5. Customer notified: "Your training spec is ready for review"
6. Optional human approval gate (see ADR-018)
7. spec_status = APPROVED → production pipeline can be triggered
```

The customer never waits on CLA synchronously. CLA is a background governance job, not a blocking API call.

### CLA Re-Entry Conditions

The CLA re-runs only under these conditions:

1. Source documents change materially (new upload or significant edit to existing)
2. Customer explicitly requests a spec revision
3. A compliance policy change invalidates previously approved objectives
4. The production pipeline emits a `spec_violation` event — a downstream agent could not ground content in the approved spec without hallucinating

Condition 4 triggers a **surgical re-entry**: only the failing objective is re-evaluated, not the full spec. The CLA returns a `REVISE` decision on that objective, and the production pipeline resumes.

### LangGraph State Machine

The CLA orchestrator is implemented as a LangGraph state machine with the following nodes and routing:

```
[INGESTION EVENT TRIGGER]
        ↓
[CLA: extract_objectives_candidates]
        ↓
[CLA: retrieve_evidence (per objective)]
        ↓
[CLA: score_objective (per objective)]
        ↓
[CLA: aggregate + emit_decision]
        ↓
   PASS ──────────────────→ [TrainingSpec written, APPROVED]
        ↓ FAIL
[REWORK ROUTER]
(removes unsupported objectives,
 does NOT rewrite them)
        ↓
[CLA: re-score remaining]
        ↓
   PASS → [TrainingSpec written]
   FAIL (retry_count >= MAX) → [REJECT, human escalation]
```

The rework router **removes** unsupported objectives. It does not ask the LLM to rewrite them. Rewriting is a generative act that violates the CLA's evidence-only constraint.

### Relationship to Existing Services

- **`ingestion-service`**: CLA consumes document chunks and embeddings from ingestion. It does not maintain its own vector store.
- **`analysis-engine`**: CLA consumes the concept graph produced by `ConceptMapperAgent`. It does not duplicate concept extraction.
- **`pipeline-orchestrator`**: CLA is a prerequisite, not a dependency. Pipeline requires an approved `TrainingSpec`; it does not call CLA.
- **`governance-service`**: Every CLA decision is written to `audit_events`. The governance service is the authoritative record of what CLA decided and why.

---

## Consequences

### Positive
- The correctness spine is architecturally isolated — it cannot be bypassed by calling `pipeline-orchestrator` directly
- CLA failure (e.g., insufficient evidence) blocks content generation cleanly, not silently
- The `TrainingSpec` is a first-class, auditable artifact — regulators can inspect exactly what objectives were approved and why
- Async execution means CLA never becomes a UX bottleneck
- Surgical re-entry on `spec_violation` means CLA does not re-run the full spec for a single failing objective

### Negative
- Adds a new service (`cla-service`) to the deployment topology
- Production pipeline cannot be triggered until CLA completes — adds latency to the "upload → generate" flow (mitigated by async UX)
- `pipeline-orchestrator` requires a breaking change to make `spec_id` mandatory

### Mitigations
- `cla-service` can be colocated with `analysis-engine` in early deployment to reduce operational overhead
- The async UX pattern (notify when spec is ready) is standard for enterprise content platforms
- The `pipeline-orchestrator` breaking change is scheduled for the CLA integration sprint, not retroactively

---

## Prerequisites

- Real embedding model must be wired into `ingestion-service` before CLA evidence retrieval produces meaningful results (current embeddings are dummy `[0.0] * 1536` placeholders — see `ingestion-service/app/routes/documents.py`)
- `ConceptMapperAgent` must be producing real graph output (currently returns placeholder data)
- `TrainingSpec` database table must be created via Alembic migration in `cla-service`

---

## Phase 1 Definition of Done

- [ ] `cla-service` directory scaffolded with FastAPI app
- [ ] LangGraph state machine implemented with all five nodes
- [ ] `TrainingSpec` model and Alembic migration
- [ ] `POST /pipeline/run` updated to require `spec_id`
- [ ] CLA subscribes to `DocumentEmbeddedEvent` via Redis Streams
- [ ] Every CLA decision writes to `audit_events`
- [ ] `TrainingSpecReadyEvent` added to `shared/events/schema.py`
- [ ] `TrainingSpecApprovedEvent` added to `shared/events/schema.py`

---

## Alternatives Considered

**CLA as a node inside `pipeline-orchestrator`:** Rejected. Collapses correctness and throughput failure contracts into one system. A billing retry and a hallucination block should never share the same handler.

**CLA as a pre-flight check in the API gateway:** Rejected. A synchronous pre-flight on a 30–120 second operation is a UX anti-pattern and does not provide the full LangGraph state machine semantics required.

**No CLA, human review only:** Acceptable for early MVP but does not scale and does not produce an auditable, machine-readable evidence record.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
