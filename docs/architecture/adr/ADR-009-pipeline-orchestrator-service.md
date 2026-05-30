# ADR-009: Pipeline Orchestrator Service

**Status:** Accepted
**Date:** 2026-05-25
**Amended:** 2026-05-25 (naming: Republic Package → Evidence Package)
**Deciders:** True Training Platform Team

---

## Context

ADR-008 defines TrueTraining's canonical pipeline:

```
Document → Ingestion → Analysis → Curriculum → Pedagogy → Quiz → Renderer → Evidence Package
```

As the system grew from a single analysis service toward a multi-stage compilation pipeline, three problems emerged that individual services cannot solve in isolation:

### Problem 1: Sequencing Ambiguity
Each service publishes events and subscribes to others, but no single service owns the question: *"Has the full pipeline for this document completed successfully?"* Without an orchestrator, a partially-failed pipeline produces no error signal — it simply stops.

### Problem 2: Provenance Gaps
The governance service (ADR-004) requires a complete audit trail from document upload to Evidence Package assembly. In a pure choreography model, reconstructing the provenance chain requires correlating events across six services — fragile and query-expensive.

### Problem 3: Partial Failure Handling
If the pedagogy-engine fails after the curriculum-engine has succeeded, the system needs to know: retry pedagogy only, or restart from ingestion? Without an orchestrator tracking step-level state, the only safe option is a full restart.

### Problem 4: Prompt Version Binding
The Evidence Package must record exactly which prompt version produced each output. In a choreography model, prompt versioning is local to each service and never assembled into a single provenance record.

---

## Decision

A dedicated **`pipeline-orchestrator`** service is introduced. It is the **sole owner** of:

1. Pipeline run state (which steps have completed, which are pending, which have failed)
2. The assembled `ProvenanceRecord` for each pipeline run
3. Step retry logic and failure escalation
4. The final Evidence Package assembly trigger — only the orchestrator instructs module-renderer to assemble
5. The `PromptRegistry` — versioned prompt store that all pipeline services query at runtime

---

## What the Orchestrator Owns vs. Does Not Own

| Concern | Owner |
|---|---|
| Pipeline run state | `pipeline-orchestrator` |
| `ProvenanceRecord` assembly | `pipeline-orchestrator` |
| Step retry + failure escalation | `pipeline-orchestrator` |
| Evidence Package assembly trigger | `pipeline-orchestrator` |
| `PromptRegistry` (versioned prompts) | `pipeline-orchestrator` |
| Document chunking and embedding | `ingestion-service` |
| Semantic analysis and agent turns | `analysis-engine` |
| Curriculum structure generation | `curriculum-engine` |
| Lesson generation | `pedagogy-engine` |
| Quiz and assessment generation | `quiz-engine` |
| JSON export rendering | `module-renderer` |
| Audit event persistence | `governance-service` |
| Tenant data tables | `workspace-service` |
| AI inference | Provider via ADR-010 abstraction |

The orchestrator **does not perform inference, does not hold tenant data tables, and does not replace the event bus.** It reads events and issues commands; it does not become a synchronous bottleneck.

---

## ProvenanceRecord Contract

```python
ProvenanceRecord(
    run_id:           uuid     # unique ID for this pipeline execution
    document_id:      uuid     # source document
    tenant_id:        uuid     # mandatory tenant scope
    started_at:       datetime
    completed_at:     datetime | None
    status:           Literal["running", "completed", "failed", "partial"]
    steps: list[StepRecord](
        step_name:      str      # e.g. "ingestion", "analysis", "curriculum"
        started_at:     datetime
        completed_at:   datetime | None
        status:         Literal["pending", "running", "completed", "failed", "skipped"]
        model:          str      # model used for this step
        provider:       str      # provider used for this step
        prompt_version: str      # PromptRegistry key + version hash
        input_hash:     str      # SHA-256 of step input
        output_hash:    str      # SHA-256 of step output
        retry_count:    int
        error:          str | None
    )
    evidence_package_id: uuid | None  # set on successful completion
)
```

This record is the **definitive audit artifact** for a pipeline run. The governance service stores it in full on `PIPELINE_COMPLETED` or `PIPELINE_FAILED` events.

---

## PromptRegistry Contract

```python
class PromptRegistry:
    def get(self, key: str, version: str = "latest") -> PromptTemplate:
        """
        Returns the versioned prompt template for the given key.
        key format: "{service}.{agent}.{task}"  e.g. "analysis.summarizer.v1"
        """

    def register(self, key: str, template: str, metadata: dict) -> str:
        """
        Registers a new prompt version. Returns the version hash.
        Breaking changes: register a new key. Never mutate an existing version.
        """
```

**Phase 1 limitation:** The PromptRegistry is implemented as an in-memory store. This means prompt versions are lost on service restart. Before production deployment, the registry **MUST** be migrated to a Postgres-backed store with the same interface. This migration is a hard prerequisite for Evidence Package reproducibility guarantees.

---

## Architecture Position

```
API Gateway
    ↓  POST /pipeline/run
pipeline-orchestrator
    ├── emits PipelineStepCommand → each service via Redis Streams
    ├── receives StepCompleted / StepFailed events from each service
    ├── maintains ProvenanceRecord in memory (Phase 1) / Postgres (Phase 2)
    ├── queries PromptRegistry for each step before issuing command
    └── on all steps complete → instructs module-renderer to assemble Evidence Package
                                → emits PIPELINE_COMPLETED to governance-service
```

---

## Why Not Pure Choreography?

Choreography (each service subscribes to the previous service's output event) was evaluated and rejected for this pipeline because:

- No single owner of "is the pipeline done?" — detecting completion requires all six services to agree
- Partial failure recovery requires global state that no individual service can hold
- Provenance assembly across six services' events is fragile and operationally expensive
- Prompt versioning bound to individual services cannot produce a single reproducible Evidence Package hash

Choreography remains appropriate for **notification and audit fan-out** (governance, notifications) where no sequencing guarantee is needed. It is not appropriate as the primary coordination mechanism for a sequential compilation pipeline.

---

## Why Not Gateway Orchestration?

Moving orchestration into the API gateway was evaluated and rejected because:

- The gateway is a stateless request router; adding stateful pipeline tracking violates its single responsibility
- Long-running pipeline runs (minutes) would require the gateway to hold open connections or implement its own state machine — a guaranteed complexity trap
- Gateway failure would orphan all in-flight pipeline runs

---

## Consequences

### Positive
- Single source of truth for pipeline state — operational visibility is immediate
- Partial failure recovery is safe: retry only the failed step, not the whole pipeline
- ProvenanceRecord is assembled in one place — governance queries are simple
- Prompt versioning is centrally enforced — Evidence Package reproducibility is guaranteed

### Negative
- Orchestrator becomes a critical path service — it must be reliable
- In-memory state in Phase 1 means a restart loses all in-flight run state
- Additional service to operate and monitor

### Mitigations
- Phase 2: Postgres-backed state store eliminates the restart risk
- Orchestrator exposes `/health` and `/runs/{run_id}/status` endpoints for observability
- All events are durable in Redis Streams — a restarted orchestrator can replay from the stream to reconstruct in-flight state (Phase 2)

---

## Phase 1 Definition of Done

- [ ] `pipeline-orchestrator` starts cleanly via `make up`
- [ ] `POST /pipeline/run` accepts `{document_id, tenant_id}` and returns `run_id`
- [ ] Orchestrator tracks step state across all six pipeline services
- [ ] `ProvenanceRecord` is assembled and emitted to governance on completion
- [ ] `PromptRegistry` is queryable by all pipeline services
- [ ] Partial failure produces a `PIPELINE_FAILED` event with the failed step identified
- [ ] Evidence Package assembly is triggered only by the orchestrator

---

*Every architectural decision must be recorded in this registry before implementation begins.*
