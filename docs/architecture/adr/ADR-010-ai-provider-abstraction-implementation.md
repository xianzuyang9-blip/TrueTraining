# ADR-010: AI Provider Abstraction Layer — Implementation Contract and Phase 1 Migration

**Status:** Accepted
**Date:** 2026-05-25
**Deciders:** True Training Platform Team

---

## Context

ADR-003 established the decision to route all LLM inference through a provider abstraction layer with a three-method interface contract (`complete`, `embed`, `stream`). As of Phase 1 initialization, the `analysis-engine` service agents use placeholder provider strings (`"placeholder-model-v1"`, `"local"`) and return mock outputs rather than live inference results.

This state is acceptable for structural scaffolding and integration testing of the pipeline shape, but it means the Phase 1 gate (ADR-007, criterion 2) is not cleared until at least one real provider is wired in.

This ADR records:
1. The concrete implementation contract for the abstraction layer
2. The Phase 1 migration path from placeholder to real adapter
3. Which provider is the Phase 1 target and why

---

## Decision

### Abstraction Layer Location

The provider abstraction layer lives at:

```
services/analysis-engine/app/providers/
  __init__.py
  base.py          ← abstract interface
  ollama.py        ← Phase 1 adapter (local/self-hosted)
  openai.py        ← Phase 2 adapter
  anthropic.py     ← Phase 2 adapter
```

The `pipeline-orchestrator` and all other services that require inference call through `analysis-engine`'s API — they do not import provider adapters directly. The provider layer is internal to `analysis-engine`.

### Interface Contract

All provider adapters implement `BaseProvider`:

```python
from abc import ABC, abstractmethod
from typing import AsyncIterator

class BaseProvider(ABC):

    @abstractmethod
    async def complete(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        **kwargs,
    ) -> str:
        """Return a single completion string."""
        ...

    @abstractmethod
    async def embed(
        self,
        text: str,
        *,
        model: str,
        **kwargs,
    ) -> list[float]:
        """Return an embedding vector."""
        ...

    @abstractmethod
    async def stream(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        **kwargs,
    ) -> AsyncIterator[str]:
        """Yield completion tokens as they arrive."""
        ...
```

### Provider Selection

Provider is selected via the `AI_PROVIDER` environment variable:

| Value | Adapter | Phase |
|---|---|---|
| `ollama` | `OllamaProvider` | Phase 1 — default |
| `openai` | `OpenAIProvider` | Phase 2 |
| `anthropic` | `AnthropicProvider` | Phase 2 |

Default is `ollama`. If `AI_PROVIDER` is unset, `OllamaProvider` is used. A factory function in `providers/__init__.py` resolves the correct adapter at startup:

```python
def get_provider() -> BaseProvider:
    name = os.getenv("AI_PROVIDER", "ollama")
    if name == "ollama":
        return OllamaProvider(base_url=os.getenv("OLLAMA_BASE_URL", "http://ollama:11434"))
    if name == "openai":
        return OpenAIProvider(api_key=os.getenv("OPENAI_API_KEY"))
    if name == "anthropic":
        return AnthropicProvider(api_key=os.getenv("ANTHROPIC_API_KEY"))
    raise ValueError(f"Unknown AI_PROVIDER: {name!r}")
```

### Phase 1 Target: Ollama

Ollama is the Phase 1 default because:
- It runs locally with no external API keys required
- It is already in the team's development stack
- It supports the full `complete` / `embed` / `stream` interface via its REST API
- It enables air-gapped deployment for regulated enterprise tenants (a stated requirement in ADR-003)
- It eliminates cost and rate-limit variables during Phase 1 pipeline validation

### Agent Migration

Each agent in `analysis-engine/app/agents/` currently calls placeholder logic. Post-migration, agents call through the provider:

```python
# Before (placeholder)
result = {"tokens_used": 0, "output": "placeholder", ...}

# After (real provider)
provider = get_provider()
output = await provider.complete(prompt, model=os.getenv("AI_MODEL", "llama3.2"))
result = {"tokens_used": len(output.split()), "output": output, ...}
```

The `model` parameter defaults to `llama3.2` for Ollama and is overridable per tenant via the `AI_MODEL` environment variable or a future per-tenant configuration record.

---

## Phase 1 Completion Gate (ADR-007 criterion 2)

This ADR gates criterion 2 of ADR-007:

> *The ESE orchestrator can process ingested documents through the ensemble pipeline and produce structured outputs.*

This criterion is **not met** while agents use placeholder providers. It is met when:
- [ ] `BaseProvider` ABC is implemented at `analysis-engine/app/providers/base.py`
- [ ] `OllamaProvider` adapter is implemented and passes unit tests
- [ ] At least one agent (`SummarizerAgent` minimum) calls `provider.complete()` and returns a real output
- [ ] `AI_PROVIDER=ollama` is set in `docker-compose.yml`
- [ ] Ollama service is included in `docker-compose.yml`

---

## Consequences

### Positive
- Clears the single largest ADR compliance gap (ADR-003 gap identified 2026-05-25)
- Enables Phase 1 gate to be cleared with Ollama before committing to external API costs
- Provider swap remains a configuration change, not a code change
- `model` and `provider` fields already present on `Analysis` and `AgentTurn` DB models — no schema migration required

### Negative
- Requires Ollama to be running in the local development environment (Docker service)
- Phase 2 adapters (OpenAI, Anthropic) require secret management for API keys
- Ollama model quality varies by model size; Phase 1 outputs may not match Phase 2 quality

### Mitigations
- Ollama is a single Docker service addition to `docker-compose.yml` — low friction
- API key management is a Phase 2 concern; not required to clear Phase 1 gate
- Phase 1 purpose is pipeline shape validation, not output quality benchmarking

---

## Alternatives Considered

**OpenAI as Phase 1 target:** Faster to implement (well-documented SDK). Rejected for Phase 1 because it requires API keys and incurs cost during development and CI runs. Deferred to Phase 2.

**LiteLLM as the abstraction layer:** Provides adapters for all major providers in one library. Rejected for same reason as ADR-003 — introduces a large dependency with its own upgrade risk. Our thin owned abstraction is simpler and more controllable.

**Keep placeholders through Phase 1:** Accept that real inference is a Phase 2 concern. Rejected because ADR-007 criterion 2 explicitly requires structured outputs from the orchestrator — not mocks.

---

*Every architectural decision must be recorded in this registry before implementation begins.*
