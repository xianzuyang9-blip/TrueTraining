# ADR-003: AI Provider Abstraction Layer

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

True Training's intelligence pipeline depends on large language model inference for document analysis, content generation, ensemble reasoning, and adaptive feedback. The AI provider landscape is rapidly evolving — pricing, capability, and availability vary significantly across providers and change frequently.

Binding the platform directly to a single provider's SDK would create vendor lock-in, make cost optimization difficult, and require deep refactoring to add or swap providers.

## Decision

All LLM inference calls will be routed through a **provider abstraction layer** inside the `ese-orchestrator` service. This layer exposes a single internal interface regardless of the underlying provider.

**Supported providers at initialization:**
- OpenAI (GPT-4o and successors)
- Anthropic (Claude Sonnet/Opus)
- Ollama (local/self-hosted models for air-gapped or cost-sensitive deployments)

**Interface contract:**
```
complete(prompt, options) → completion
embed(text, options) → vector
stream(prompt, options) → async iterator
```

Provider selection is configurable per request, per tenant, or per deployment environment via configuration — not hardcoded in business logic.

## Consequences

**Positive:**
- Provider swap or addition requires only a new adapter — no business logic changes
- Enables cost/quality optimization: route cheap tasks to smaller models, complex reasoning to flagship models
- Supports air-gapped enterprise deployments via Ollama
- A/B testing across providers is a configuration change, not a code change

**Negative:**
- Abstraction layer adds a thin indirection cost
- Provider-specific capabilities (e.g., structured outputs, tool use schemas) must be normalized or exposed as optional extensions
- Maintaining adapters for multiple providers adds maintenance surface

**Mitigations:**
- Adapters are small, well-tested units with clear contracts
- Provider-specific extensions are opt-in via capability flags, not required by the interface

## Alternatives Considered

**Single-provider commitment (e.g., OpenAI only):** Simpler at initialization. Rejected because vendor lock-in risk is high in a fast-moving market and enterprise buyers often have provider preferences or restrictions.

**LangChain or similar orchestration framework:** Provides abstraction but introduces a large dependency with its own conventions and upgrade risk. Rejected in favor of a thin, owned abstraction layer.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
