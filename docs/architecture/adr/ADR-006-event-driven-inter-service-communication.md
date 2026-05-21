# ADR-006: Event-Driven Inter-Service Communication

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

In a service-oriented architecture (ADR-001), services must communicate. The two primary patterns are synchronous (direct HTTP/RPC calls) and asynchronous (event bus / message queue).

Synchronous coupling between services creates availability chains: if Service B is slow or down, Service A degrades or fails. In a platform where document ingestion, AI orchestration, and governance auditing all need to interact, synchronous coupling would make the system brittle and difficult to operate.

## Decision

**Inter-service communication defaults to asynchronous event-driven messaging.** Services publish events to a shared event bus. Consuming services subscribe to the events they care about. Neither producer nor consumer has a direct dependency on the other's availability or implementation.

**Event contract rules:**
- Events are immutable, append-only records of something that happened
- Events include: `event_id`, `event_type`, `timestamp`, `tenant_id`, `producer_service`, `schema_version`, `payload`
- Event schemas are versioned — breaking changes require a new event type, not mutation of an existing one
- Events are stored durably — consumers can replay from any point

**Synchronous calls are permitted only when:**
- The caller requires an immediate response to proceed (e.g., auth token validation at the gateway)
- The interaction is documented as synchronous in the service's interface contract
- The dependency is one-way and does not create a circular coupling

**Phase 1 event bus:** A lightweight durable queue (Redis Streams or a simple Postgres-backed queue) is acceptable at initialization. Migration to a dedicated message broker (e.g., NATS, RabbitMQ) is a Phase 2 infrastructure decision.

## Consequences

**Positive:**
- Services are decoupled — a slow governance service does not block document ingestion
- Events are replayable — supports debugging, recovery, and future analytics
- New consumers can be added without modifying the producer
- Observability is natural — the event stream is an audit trail of system activity

**Negative:**
- Eventual consistency — consuming services may not reflect events immediately
- Event schema management requires discipline (versioning, backward compatibility)
- Debugging distributed flows is more complex than tracing a synchronous call stack

**Mitigations:**
- Structured logging with correlation IDs traces a request across service boundaries
- Event schema registry documents all event types and versions
- Phase 1 uses a simple, well-understood queue implementation before introducing broker complexity

## Alternatives Considered

**Synchronous HTTP between services:** Simple and familiar. Rejected because availability coupling is incompatible with the reliability requirements of an AI processing pipeline where individual steps may take seconds.

**gRPC:** Strongly typed, efficient. Still synchronous. Rejected as the default for the same availability coupling reason. May be introduced for specific high-throughput synchronous paths in Phase 2.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
