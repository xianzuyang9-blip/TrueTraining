# ADR-009: Pipeline Orchestrator as Cross-Pipeline Coordination Service

**Status:** Accepted
**Date:** 2026-05-25
**Deciders:** True Training Platform Team

---

## Context

The document → training pipeline defined in ADR-008 consists of six sequential stages spanning five separate services:

```
Ingestion → Analysis → Curriculum → Pedagogy → Quiz → Module Renderer
```

Each stage is an independent service with its own API, database scope, and event contract. Without a coordination layer, the following problems emerge:

1. **Sequencing ambiguity** — no single service is responsible for knowing when to trigger the next stage
2. **Provenance gaps** — each stage produces an artifact; there is no cross-stage record linking source document → curriculum → lessons → quizzes → package
3. **Partial failure handling** — if pedagogy-engine fails mid-pipeline, no service has the context to retry or report the correct failure state to the caller
4. **Prompt versioning** — prompts used across stages must be versioned and reproducible; distributing this responsibility across six services creates drift

The `api-gateway` is not appropriate for this role — it is a routing and auth boundary, not a business logic coordinator. Individual stage services must not know about each other (ADR-002 isolation principle).

---

## Decision

A dedicated **`pipeline-orchestrator`** service is introduced to own cross-pipeline coordination. It is the single service that:

1. Receives a pipeline execution request (document ID + tenant ID + configuration)
2. Sequences calls to each stage service in order
3. Records a `ProvenanceRecord` for every generated artifact at every stage
4. Maintains a `PromptRegistry` as the authoritative versioned store of all prompts used in generation
5. Tracks `GenerationMetrics` (tokens, cost, latency) per stage per run
6. Reports pipeline-level status and failure context back to the caller

**The pipeline-orchestrator does NOT:**
- Perform any AI inference itself
- Own any tenant data (no database tables with tenant-owned content)
- Duplicate business logic that belongs to a stage service
- Replace the event bus — stage services still emit ADR-006 events independently

---

## Provenance Contract

Every artifact produced by the pipeline carries a `ProvenanceRecord`:

```python
ProvenanceRecord(
    artifact_id:      uuid  # ID of the generated artifact
    artifact_type:    str   # "analysis" | "curriculum" | "lesson" | "quiz" | "package"
    source_id:        uuid  # ID of the artifact this was generated from
    source_type:      str   # type of the source artifact
    generation_run_id: uuid # groups all artifacts from one pipeline execution
    model_used:       str   # AI model identifier
    prompt_version:   str   # version string from PromptRegistry
    parameters:       dict  # generation parameters used
    tenant_id:        uuid  # tenant ownership — mandatory, no exceptions
)
```

The full provenance chain for any artifact is reconstructable by following `source_id` links back to the original document. This satisfies the ADR-004 governance requirement for input/output snapshots at every stage.

---

## Prompt Registry Contract

All prompts used in the pipeline are registered in `PromptRegistry` with a name and version string:

```python
PromptRegistry.register(name="analysis", version="v1", prompt="...")
PromptRegistry.get(name="analysis", version="v1")  # → str
```

Breaking changes to a prompt require a new version string. The version used in each generation run is stored in the `ProvenanceRecord`. This provides reproducibility: any artifact can be regenerated exactly by replaying its `ProvenanceRecord`.

**Phase 1 note:** `PromptRegistry` is in-memory. Phase 2 migration to a durable store (Postgres or Redis) is required before production deployment.

---

## Consequences

### Positive
- Single place to debug a failed pipeline run — all stage results and provenance records are in one service
- Prompt changes are centrally versioned and auditable
- Stage services remain decoupled from each other — they have no knowledge of what came before or after
- Provenance chain satisfies ADR-004 explainability requirement without each stage service having to implement it independently

### Negative
- Pipeline-orchestrator becomes a coordination bottleneck — if it is unavailable, no new pipelines can be started
- In-memory `ProvenanceTracker` and `PromptRegistry` are lost on restart in Phase 1 — not acceptable for production
- Synchronous stage calls (HTTP) within the orchestrator create an availability chain across the pipeline stages

### Mitigations
- Phase 1 acceptable: in-memory stores are sufficient for development and integration testing
- Phase 2 requirement: migrate `ProvenanceTracker` to Postgres; migrate `PromptRegistry` to a durable key-value store
- Phase 2 requirement: introduce retry logic and dead-letter handling for failed stage calls
- Availability chain risk is accepted for Phase 1 given the sequential nature of the pipeline; event-driven stage triggering is a Phase 2 option

---

## Relationship to Other ADRs

| ADR | Relationship |
|---|---|
| ADR-001 | `pipeline-orchestrator` is an additional service beyond the Phase 1 inventory; its existence is recorded here |
| ADR-002 | Orchestrator coordinates the analysis-engine but does not import its internal code — API boundary respected |
| ADR-004 | Provenance records satisfy the per-stage audit event requirement |
| ADR-005 | All `ProvenanceRecord` and `GenerationMetrics` objects carry mandatory `tenant_id` |
| ADR-006 | Stage services still emit independent ADR-006 events; orchestrator does not replace the event bus |
| ADR-007 | Orchestrator is part of the Phase 1 pipeline; its provenance chain is required for the Phase 1 gate |
| ADR-008 | Orchestrator coordinates the canonical pipeline defined in ADR-008 |

---

## Alternatives Considered

**Gateway-level orchestration:** Route pipeline steps through the api-gateway using a workflow DSL. Rejected — the gateway is a routing boundary, not a business logic layer. Mixing coordination logic into the gateway violates the single-responsibility principle and couples pipeline changes to gateway deployments.

**Event-driven choreography only:** Each stage service listens for the completion event of the previous stage and triggers itself. Rejected for Phase 1 — debugging partial pipeline failures is significantly harder without a central coordinator. May be introduced as a Phase 2 option for high-throughput paths.

**Celery task graph:** Use Celery chained tasks to model the pipeline. Rejected — introduces a Celery dependency on every stage service and complicates the tenant context propagation model.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
