# ADR-001: Service-Oriented Architecture Over Monolith

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

True Training is being initialized as a clean-room multi-tenant SaaS platform. The core product — adaptive institutional intelligence infrastructure — requires independent scaling of distinct concerns (document ingestion, AI orchestration, governance auditing, workspace management) that have very different load profiles and deployment cadences.

A monolithic architecture would couple these concerns together, making it difficult to scale AI-intensive services independently, deploy updates without full-system risk, and maintain clear team ownership boundaries as the platform grows.

## Decision

We will build True Training as a service-oriented architecture (SOA) with clearly bounded services, each with its own codebase, deployment unit, and data responsibility.

**Defined services (Phase 1):**
- `api-gateway` — routing, rate limiting, auth forwarding
- `auth-service` — identity, JWT issuance, tenant resolution
- `workspace-service` — tenant, org, and user management
- `ingestion-service` — document parsing, chunking, embedding
- `ese-orchestrator` — AI ensemble logic (isolated)
- `governance-service` — audit log, explainability, compliance
- `notification-service` — async alerts and delivery

Inter-service communication is async via event bus (see ADR-006). Direct synchronous calls are permitted only where latency requirements demand it and are explicitly documented.

## Consequences

**Positive:**
- Services scale independently based on actual load
- Deployments are isolated — a bad ingestion deploy does not affect auth
- Team ownership is clear per service
- Each service can choose the best-fit technology within the approved stack

**Negative:**
- Higher operational complexity than a monolith at initialization
- Distributed tracing and observability must be instrumented from day one
- Integration testing requires service composition

**Mitigations:**
- Docker Compose for local development (all services runnable with one command)
- Centralized structured logging standard across all services
- Contract testing at service boundaries before Phase 2

## Alternatives Considered

**Monolith-first, extract later:** Common advice for early-stage products. Rejected because the ESE orchestrator and governance service have fundamentally different scaling and trust requirements that would be costly to extract retroactively. Multi-tenancy retrofitting risk (see ADR-005) is an additional disqualifier.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
