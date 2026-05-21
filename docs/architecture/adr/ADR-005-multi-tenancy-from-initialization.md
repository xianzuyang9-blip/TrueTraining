# ADR-005: Multi-Tenancy from Initialization

**Status:** Accepted  
**Date:** 2026-05-20  
**Deciders:** True Training Platform Team

---

## Context

True Training is a SaaS platform targeting organizations (enterprises, public-sector agencies, training providers) as tenants. Each tenant requires complete data isolation — one tenant must never be able to access another tenant's documents, users, training content, AI outputs, or audit records.

Retrofitting multi-tenancy into a platform designed for a single tenant is one of the most expensive and risky architectural migrations in software. It requires touching every schema, every query, every API, and every access control check — with no safe incremental path.

## Decision

**Multi-tenancy is a non-negotiable constraint from day one.** Every schema, service, query, and API is designed with `tenant_id` isolation as a foundational assumption — not a feature to be added later.

**Enforcement rules:**

1. **Schema level:** Every table that contains tenant-owned data includes a `tenant_id` column. No exceptions. Foreign key relationships are scoped within tenant boundaries.

2. **Query level:** All ORM/query builders are wrapped to automatically inject `tenant_id` filters. A query that does not scope to a tenant is a bug, not a feature.

3. **API level:** Every authenticated request resolves a `tenant_id` from the JWT/session context. Requests without a resolvable tenant are rejected at the gateway.

4. **Service level:** Services do not accept cross-tenant data references. The `workspace-service` owns tenant resolution and is the authoritative source of tenant identity.

5. **Audit level:** All governance events are tenant-scoped (see ADR-004).

**Tenant isolation model:** Row-level isolation (shared schema, tenant-scoped rows) for Phase 1. Schema-per-tenant available as a configuration option for enterprise/regulated deployments in Phase 2.

## Consequences

**Positive:**
- No costly retrofitting migration at any future point
- Tenant data isolation is provable and auditable from launch
- Enterprise buyers can be given documented isolation guarantees
- Enables SaaS pricing model (per-tenant billing) from day one

**Negative:**
- Slightly higher complexity at initialization — every schema and query requires tenant awareness
- Developer discipline required — tenant context must be propagated through all layers

**Mitigations:**
- Middleware layer automatically injects and validates `tenant_id` on all service requests
- Code review checklist item: does this query scope to a tenant?
- Integration test suite includes cross-tenant isolation assertions from Phase 1

## Alternatives Considered

**Single-tenant at launch, multi-tenant later:** Rejected. The cost of retrofitting far exceeds the cost of doing it correctly at initialization. This is a false economy.

**Separate database per tenant:** Provides strong isolation but is operationally expensive at scale. Deferred to Phase 2 as an option for regulated enterprise tenants.

---
*Every architectural decision must be recorded in this registry before implementation begins.*
