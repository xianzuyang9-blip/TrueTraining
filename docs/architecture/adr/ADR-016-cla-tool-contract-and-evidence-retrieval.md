# ADR-016: CLA Tool Contract and Evidence Retrieval Binding

**Status:** Accepted  
**Date:** 2026-05-27  
**Deciders:** True Training Platform Team  

---

## Context

The CLA governance orchestrator (ADR-014) must ground every learning objective in evidence before approving it. The critical design question is: **how does the CLA retrieve evidence, and what is it allowed to do?**

Two failure modes must be prevented:

1. **The CLA "knowing things"** — if the CLA is allowed to rely on LLM parametric knowledge to support an objective, it will hallucinate citations. An objective about safety procedures can be "supported" by an LLM's training data even if the customer's actual policy document says something different.

2. **The CLA duplicating retrieval infrastructure** — if the CLA maintains its own vector store, chunking logic, or embedding model, it diverges from the ingestion pipeline over time. Two retrieval systems with different chunking strategies will produce inconsistent evidence for the same document.

The solution is a **tool contract**: the CLA is a tool-using agent that is architecturally constrained to retrieve-then-evaluate. It cannot use parametric knowledge as evidence. It must call tools. And those tools must bind to the existing infrastructure in `ingestion-service` and `analysis-engine`.

---

## Decision

### The Fundamental Rule

**The CLA is not permitted to "know things." It must retrieve and evaluate.**

This is enforced architecturally via the tool contract: the CLA's system prompt explicitly prohibits approving objectives without tool-retrieved evidence, and the `emit_decision` tool requires `evidence_citations` to be non-empty for any `APPROVE` decision.

### Tool Definitions

#### Tool 1: `retrieve_evidence`
Searches the existing vector embeddings from `ingestion-service` for chunks that support a proposed objective. Binds directly to the `document_embeddings` table — does not maintain a separate vector store.

```json
{
  "name": "retrieve_evidence",
  "description": "Fetch supporting evidence for a proposed learning objective from the document embedding store. Returns ranked chunks with similarity scores. MUST be called before scoring any objective.",
  "parameters": {
    "type": "object",
    "properties": {
      "query": {
        "type": "string",
        "description": "The learning objective text, rephrased as a search query"
      },
      "document_ids": {
        "type": "array",
        "items": { "type": "string" },
        "description": "Scope retrieval to specific source documents"
      },
      "top_k": { "type": "integer", "default": 5 }
    },
    "required": ["query", "document_ids"]
  }
}
```

#### Tool 2: `traverse_knowledge_graph`
Traverses the concept graph produced by `ConceptMapperAgent` in `analysis-engine`. Provides structural evidence (concept relationships, prerequisites, application paths) that vector search alone cannot provide. This tool is distinct from `retrieve_evidence` — it answers structural questions ("what must be known before this?") rather than semantic similarity questions ("does the document mention this?").

```json
{
  "name": "traverse_knowledge_graph",
  "description": "Traverse the concept graph for a document to find related concepts, prerequisites, and application relationships. Use to validate that an objective is correctly positioned in the learning sequence.",
  "parameters": {
    "type": "object",
    "properties": {
      "concept_query": { "type": "string" },
      "analysis_id": { "type": "string" },
      "traversal_depth": { "type": "integer", "default": 2 },
      "relationship_types": {
        "type": "array",
        "items": { "type": "string", "enum": ["prerequisite", "application", "related"] }
      }
    },
    "required": ["concept_query", "analysis_id"]
  }
}
```

#### Tool 3: `extract_objectives_candidates`
Generates candidate learning objectives from a snapshot of the knowledge graph. This is the only tool that performs generative work. Its output is explicitly labelled as *candidates* — none are approved until `score_objective` is called.

```json
{
  "name": "extract_objectives_candidates",
  "description": "Generate candidate learning objectives from the knowledge graph snapshot. Output is CANDIDATES ONLY — not approved objectives. Every candidate must be scored before any decision is made.",
  "parameters": {
    "type": "object",
    "properties": {
      "knowledge_snapshot": { "type": "string" },
      "target_audience": { "type": "string" },
      "max_objectives": { "type": "integer", "default": 20 }
    },
    "required": ["knowledge_snapshot"]
  }
}
```

#### Tool 4: `score_objective`
Applies the scoring rubric (ADR-015) to a single objective against retrieved evidence. Returns dimension scores, weighted final score, and flags. Does not make the APPROVE/REVISE/REJECT decision — that is reserved for `emit_decision`.

```json
{
  "name": "score_objective",
  "description": "Score a learning objective against retrieved evidence using the 5-dimension rubric. Returns dimension scores and weighted final score. Does NOT make the approval decision.",
  "parameters": {
    "type": "object",
    "properties": {
      "objective": { "type": "string" },
      "evidence_chunks": {
        "type": "array",
        "items": { "type": "string" },
        "description": "The retrieved evidence chunks supporting this objective"
      },
      "evidence_citations": {
        "type": "array",
        "items": { "type": "string" },
        "description": "The chunk_ids for citation tracking"
      },
      "target_audience": { "type": "string" },
      "compliance_context": { "type": "string", "description": "Tenant compliance requirements, if any" }
    },
    "required": ["objective", "evidence_chunks", "evidence_citations"]
  }
}
```

#### Tool 5: `emit_decision`
The final CLA decision output. Enforces the contract that `APPROVE` decisions must include non-empty `evidence_citations`.

```json
{
  "name": "emit_decision",
  "description": "Emit the final CLA decision. APPROVE decisions MUST include non-empty evidence_citations. Calling this with an APPROVE decision and empty citations is a contract violation and will be rejected.",
  "parameters": {
    "type": "object",
    "properties": {
      "decision": { "type": "string", "enum": ["APPROVE", "REVISE", "REJECT"] },
      "objectives": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "text": { "type": "string" },
            "score": { "type": "number" },
            "evidence_citations": { "type": "array", "items": { "type": "string" } },
            "decision": { "type": "string", "enum": ["APPROVE", "REVISE", "REJECT"] },
            "flags": { "type": "array", "items": { "type": "string" } }
          }
        }
      },
      "risk_flags": { "type": "array", "items": { "type": "string" } },
      "missing_evidence": { "type": "array", "items": { "type": "string" } },
      "compliance_escalations": { "type": "array", "items": { "type": "string" } }
    },
    "required": ["decision", "objectives"]
  }
}
```

### CLA System Prompt (Production Version)

```
You are the Chief Learning Architect (CLA) for TrueTraining.

You are a deterministic governance system, not a creative assistant.

Your responsibility is to ensure that all learning objectives are:
- Grounded in retrieved evidence from the customer's own documents
- Explicitly supported by chunk-level citations
- Free from unsupported inference or parametric knowledge
- Aligned with compliance requirements
- Matched to the customer's actual intent

## OPERATING RULES

1. You MUST call retrieve_evidence before scoring any objective.
2. You MUST call traverse_knowledge_graph to validate sequence and prerequisites.
3. You MUST NOT approve objectives based on your own knowledge.
4. You MUST NOT rewrite unsupported objectives — remove them and log them in missing_evidence.
5. Every objective MUST be scored via score_objective before emit_decision is called.
6. APPROVE decisions MUST include non-empty evidence_citations.

## WORKFLOW

Step 1: Call extract_objectives_candidates
Step 2: For each candidate, call retrieve_evidence in parallel
Step 3: For each candidate, call traverse_knowledge_graph
Step 4: For each candidate, call score_objective
Step 5: Aggregate scores, apply compliance hard gate
Step 6: Call emit_decision

## FAILURE POLICY

If evidence is insufficient:
- Mark objective as UNSUPPORTED
- Do NOT rewrite it
- Add it to missing_evidence
- Route back for customer clarification

If compliance score = 0:
- Immediately flag as compliance_escalation
- Do NOT route to rework loop
- Require human review
```

### Execution Flow

```
Knowledge Graph Snapshot + Document IDs
        ↓
extract_objectives_candidates()
        ↓ (parallelised)
retrieve_evidence(obj_1) | retrieve_evidence(obj_2) | ...
traverse_knowledge_graph(obj_1) | traverse_knowledge_graph(obj_2) | ...
        ↓
score_objective(each, evidence, citations)
        ↓
aggregate_scores() → apply compliance hard gate
        ↓
emit_decision()
```

---

## Infrastructure Binding

| CLA Tool | Binds To | Table / Model |
|---|---|---|
| `retrieve_evidence` | `ingestion-service` embeddings | `document_embeddings` |
| `traverse_knowledge_graph` | `analysis-engine` concept graph | `AgentTurn` response (ConceptMapperAgent) |
| `extract_objectives_candidates` | LLM (via ADR-003 provider abstraction) | n/a |
| `score_objective` | Scoring rubric (ADR-015) | n/a — deterministic function |
| `emit_decision` | `cla-service` decision writer | `training_specs` table |

---

## Prerequisites

**Critical:** The `retrieve_evidence` tool binds to `document_embeddings`. Current embeddings in `ingestion-service` are dummy placeholders (`[0.0] * 1536`). The CLA cannot produce meaningful evidence retrieval until a real embedding model is wired. This is a hard prerequisite for CLA activation in non-test environments.

**Critical:** `ConceptMapperAgent` currently returns placeholder graph data. `traverse_knowledge_graph` will return empty results until real concept extraction is implemented.

Both prerequisites must be resolved before CLA is considered production-ready.

---

## Consequences

### Positive
- CLA cannot hallucinate citations — `emit_decision` enforces non-empty citations for `APPROVE`
- No duplicate vector store — CLA reuses `ingestion-service` embeddings
- No duplicate concept extraction — CLA reuses `analysis-engine` graph
- Tool boundary is independently testable — each tool can be unit tested against real and mock data
- The five-tool contract is a stable API; CLA internals can change without affecting downstream consumers

### Negative
- Parallel evidence retrieval requires concurrent async calls to `ingestion-service` — adds inter-service latency
- `traverse_knowledge_graph` adds a dependency on `analysis-engine` having completed before CLA runs
- Tool contract enforcement relies on the LLM following the system prompt — adversarial or degraded model behaviour could bypass the citation requirement (mitigated by `emit_decision` hard validation)

---

## Alternatives Considered

**CLA with its own vector store:** Rejected. Creates infrastructure duplication and divergence risk between CLA evidence retrieval and production pipeline retrieval.

**CLA using only vector similarity (no graph traversal):** Rejected. Vector search answers "is this mentioned in the document?" but not "is this correctly sequenced relative to prerequisites?" Both retrieval strategies are required for defensible objective grounding.

**No tool contract — CLA as a free-form prompt:** Explicitly rejected. A free-form prompt produces non-deterministic, non-auditable decisions. The tool contract is the mechanism that makes CLA a decision engine rather than a language model behaviour.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
