# ADR-016: CLA Tool Contract and Evidence Retrieval

**Status:** Proposed
**Date:** 2026-05-27
**Deciders:** True Training Platform Team

---

## Context

The CLA governance orchestrator (ADR-014) validates learning objectives against source evidence using cosine similarity. The scoring rubric (ADR-015) requires evidence-grounded scoring with specific source text citations. Both of these capabilities depend on **retrieving the right evidence** from the right place at the right time.

Currently, the platform uses dummy embeddings (`[0.0]*1536`) in the ingestion pipeline. This means no real semantic search is possible — cosine similarity against zero vectors is meaningless. The CLA cannot function without real embeddings.

Additionally, the CLA needs a defined set of tools with clear contracts so that validation, scoring, and decision emission are performed through a consistent, testable interface — not ad-hoc function calls scattered across the module.

---

## Decision

### 1. CLA Tool Set

The CLA module exposes five tools with explicit contracts:

| Tool | Input | Output | Purpose |
|---|---|---|---|
| `retrieve_evidence` | `query: str, top_k: int, tenant_id: uuid` | `list[EvidenceChunk]` | Semantic search against embedded source document chunks |
| `extract_objectives_candidates` | `document_id: uuid, tenant_id: uuid` | `list[ObjectiveCandidate]` | Extract candidate learning objectives from source document via LLM |
| `score_objective` | `objective: str, evidence: list[EvidenceChunk]` | `ObjectiveScore` | Score an objective against the 5-dimension rubric (ADR-015) |
| `emit_decision` | `decision: CLADecision` | `event_id: uuid` | Emit a CLA decision event (APPROVE/REVISE/REJECT) to the event bus |
| `traverse_knowledge_graph` | `concept: str, depth: int, tenant_id: uuid` | `list[ConceptNode]` | Traverse the concept graph from analysis-engine to find related evidence |

### 2. Evidence Retrieval Uses Real Embeddings

The dummy `[0.0]*1536` embedding pattern is replaced with real vector embeddings. Evidence retrieval performs semantic similarity search against the embedded chunk store using the query embedding.

**Embedding model (Phase 1 default):** `nomic-embed-text` via Ollama

- Open-weight model, runs locally, no API cost per embedding
- 768-dimensional output (not 1536 — the contract must accommodate variable dimensions)
- Adequate quality for evidence retrieval in Phase 1
- Swap to a higher-dimensional model (e.g., OpenAI `text-embedding-3-small`) is a configuration change via ADR-003 provider abstraction

### 3. Tool Contract Follows ADR-003 Provider Abstraction Pattern

Each CLA tool is implemented behind the same provider abstraction pattern established in ADR-003. This means:

- Tool implementations are swappable without changing the CLA module's business logic
- Embedding provider is configurable per tenant or per deployment
- Evidence retrieval backend (vector store) is a pluggable adapter
- Knowledge graph traversal delegates to the analysis-engine's concept graph

### 4. Knowledge Graph Traversal Uses Analysis-Engine Concept Graph

The `traverse_knowledge_graph` tool queries the concept graph produced by the analysis-engine (ADR-008). This graph maps document concepts and their relationships. CLA uses it to:

- Find evidence related to an objective even when the objective doesn't directly match a chunk
- Expand the evidence pool for borderline objectives
- Identify conceptual gaps where an objective references a concept not present in the source

---

## Tool Contracts

### `retrieve_evidence`

```python
retrieve_evidence(
    query: str,
    top_k: int = 5,
    tenant_id: uuid,
    filters: dict | None = None  # e.g., {"document_id": uuid}
) -> list[EvidenceChunk]

EvidenceChunk(
    chunk_id: str
    document_id: uuid
    content: str
    embedding: list[float]
    metadata: dict  # page number, section heading, etc.
    similarity_score: float  # cosine similarity to query
)
```

### `extract_objectives_candidates`

```python
extract_objectives_candidates(
    document_id: uuid,
    tenant_id: uuid
) -> list[ObjectiveCandidate]

ObjectiveCandidate(
    objective_text: str
    source_evidence_ids: list[str]  # chunk IDs that support this objective
    bloom_level: str | None  # automatically inferred
    confidence: float
)
```

### `score_objective`

```python
score_objective(
    objective: str,
    evidence: list[EvidenceChunk],
    rubric_version: str = "latest"
) -> ObjectiveScore  # as defined in ADR-015
```

### `emit_decision`

```python
emit_decision(
    decision: CLADecision(
        training_spec_id: uuid
        objective_id: str
        verdict: Literal["APPROVE", "REVISE", "REJECT"]
        scores: ObjectiveScore | None  # None if compliance failed before scoring
        compliance_status: Literal["pass", "fail"]
        revision_guidance: str | None
    )
) -> uuid  # event_id for audit trail
```

### `traverse_knowledge_graph`

```python
traverse_knowledge_graph(
    concept: str,
    depth: int = 2,
    tenant_id: uuid
) -> list[ConceptNode]

ConceptNode(
    concept_id: str
    label: str
    related_chunks: list[str]  # chunk IDs
    relationship_type: str  # "prerequisite", "related", "subsumes", etc.
    distance: int  # hops from origin concept
)
```

---

## Embedding Migration Path

| Phase | Embedding Model | Dimension | Vector Store | Notes |
|---|---|---|---|---|
| Phase 1 | `nomic-embed-text` via Ollama | 768 | In-process (pgvector or in-memory) | Local, no API cost |
| Phase 2 | Configurable per tenant via ADR-003 | Variable | Dedicated vector store (e.g., Qdrant, Weaviate) | Supports multi-model |

**Breaking change:** The embedding dimension shifts from 1536 (dummy) to 768 (nomic-embed-text). All existing dummy embeddings must be re-generated on migration. This is acceptable because dummy embeddings carry no semantic information — there is no data loss.

---

## Consequences

### Positive
- CLA has a defined, testable tool interface — not ad-hoc internal calls
- Real embeddings enable actual semantic search — CLA validation becomes meaningful
- Provider abstraction allows embedding model swap without CLA logic changes
- Knowledge graph traversal enriches evidence beyond direct chunk matching
- Tool contracts are versioned and auditable through governance-service (ADR-004)

### Negative
- Embedding generation adds latency to the ingestion pipeline (no longer a no-op)
- Ollama dependency adds operational complexity (must be running for embedding calls)
- Knowledge graph traversal adds a dependency on analysis-engine's graph quality
- 768-dimension embeddings are less expressive than 1536-dimension alternatives — retrieval quality may be lower

### Mitigations
- Embedding generation is async in the ingestion pipeline — it does not block document upload
- Ollama is already in the platform's deployment stack (ADR-003 Ollama provider)
- Knowledge graph traversal is optional — CLA falls back to `retrieve_evidence` alone if the graph is unavailable
- Phase 2 supports higher-dimensional models for tenants that need better retrieval quality

---

## Alternatives Considered

**No tool contracts — CLA calls internal functions directly:** Simpler to implement. Rejected because it makes CLA logic untestable in isolation and prevents provider-level swapping of evidence retrieval or scoring implementations.

**OpenAI embeddings as Phase 1 default:** Higher quality. Rejected because it adds a per-call cost to every embedding operation and requires API key management from day one. `nomic-embed-text` via Ollama eliminates both concerns for Phase 1.

**No knowledge graph traversal — rely on chunk similarity only:** Simpler tool set. Rejected because chunk similarity alone misses conceptually related evidence that doesn't share surface-level vocabulary. The knowledge graph provides a second retrieval path that improves evidence coverage.

**Hybrid retrieval (keyword + semantic):** Better recall. Deferred to Phase 2 — Phase 1 uses semantic-only retrieval to validate the CLA contract. Keyword search (BM25) can be added as a `retrieve_evidence` adapter without changing the tool interface.

---

*Every architectural decision must be recorded in this registry before implementation begins.*