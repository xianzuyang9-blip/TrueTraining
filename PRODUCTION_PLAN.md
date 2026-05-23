# True Training – Production Roadmap

## 1. Overview
This document outlines the step‑by‑step plan to evolve the current codebase into a **full‑feature, multi‑tenant, credit‑card enabled training platform** that can ingest any document, run the Ensemble Systems Engineering (ESE) pipeline, and deliver a complete training module to end‑users.

---

## 2. Architecture Pillars
| Pillar | Goal | Core Deliverables |
|--------|------|-------------------|
| **1️⃣ Multi‑Tenant Foundations** | Secure data isolation via PostgreSQL RLS. | Tenant middleware, `get_db(tenant_id)` helper, tenant‑scoped models. |
| **2️⃣ Document Ingestion & Chunking** | Accept PDF/DOCX/TXT/Images, split into searchable chunks, generate embeddings. | Upload API, background worker, chunking logic, pgvector store, search endpoint. |
| **3️⃣ ESE Orchestrator** | Run multiple analysis agents (summarizer, quiz generator, concept map) and merge results. | Orchestrator API, event‑driven workflow (Redis Streams), agent interface, persisted `analysis` & `agent_turn` tables. |
| **4️⃣ Governance & Policy** | Enforce content policies, audit trails, compliance. | Policy engine DSL, audit logging, violation handling. |
| **5️⃣ Notification Service** | Inform tenants when analyses complete. | Email (SendGrid), webhook, SSE/WS for UI. |
| **6️⃣ Front‑End Training Module** | Interactive UI for lessons, quizzes, flashcards. | React/Next.js SPA, JWT auth, tenant branding, progress dashboard. |
| **7️⃣ Payments & Billing** | Credit‑card processing & subscription management. | Stripe Checkout Sessions, subscription tiers, usage‑based billing, webhook handling. |
| **8️⃣ Observability & Ops** | Logging, metrics, tracing, CI/CD, blue‑green deploys. | Structured JSON logs, Prometheus + Grafana, OpenTelemetry, GitHub Actions pipeline. |
| **9️⃣ Security Hardening** | Secrets management, rate limiting, OWASP compliance. | Vault/1Password integration, rate‑limit middleware, CSP, TLS 1.3. |
| **🔟 Documentation & SDK** | Public API spec, client SDKs, onboarding guide. | OpenAPI spec, Postman collection, Python/JS SDK wrappers. |

---

## 3. Phase‑Gate Roadmap
| Phase | Duration | Milestones | Acceptance Criteria |
|------|----------|------------|---------------------|
| **Phase 0 – Stabilisation** | 1 wk | Unit‑test coverage ≥ 80 %; CI pipeline; Docker‑Compose dev environment. | All tests pass on every PR; dev cluster reachable. |
| **Phase 1 – Core Ingestion & Embeddings** | 3 wks | `/documents` upload endpoint; async worker for text extraction, chunking, embedding; pgvector store. | Document → chunks + embeddings persisted; retrieval API works. |
| **Phase 2 – ESE Orchestrator & Agents** | 4 wks | Agent interface; three agents (summarizer, quiz generator, concept map); orchestrator API (`/analyses/{doc_id}/start`). | Starting an analysis creates DB rows; agents run to completion; results fetchable. |
| **Phase 3 – Governance & Auditing** | 2 wks | Policy engine; pre‑flight checks; audit log view. | Violations logged, audit events stored, admin can query. |
| **Phase 4 – Notification Service** | 2 wks | Email templates + SendGrid; webhook subscription; SSE endpoint. | Tenant receives “analysis ready” via chosen channel. |
| **Phase 5 – Auth & Front‑End** | 3 wks | JWT auth service; SPA login flow; training UI (lesson, quiz, flashcards). | User can sign‑in, view generated training material for their tenant. |
| **Phase 6 – Payments & Billing** | 3 wks | Stripe Checkout integration; subscription UI; webhook handling for quota updates. | Tenant can purchase a plan; quota enforcement works. |
| **Phase 7 – Production‑Ready Ops** | 3 wks | Docker‑files, Helm charts, k8s manifests; Prometheus/Loki/Grafana stack; security scans. | Deployable via CI → staging → prod; alerts on failures. |
| **Phase 8 – Beta Launch** | 2 wks | Pilot clients onboard; collect usage & error metrics; iterate. | > 95 % of pilot tasks succeed; no critical bugs. |
| **Phase 9 – GA Release** | 1 wk | Final polish, SLA docs, support SOPs; public docs & SDKs. | Product marketed as “True Training – AI‑Powered Document Training Platform”. |

**Total estimated time:** ~24 weeks (≈ 6 months) with a 2‑person dev + DevOps team.

---

## 4. Detailed Work Items (per service)
### Workspace Service
- Pagination & filtering on list endpoints.
- Role‑based access control (admin/learner/viewer).
- Tenant quota fields (documents, storage).
- Integration tests for multi‑tenant scenarios.

### Ingestion Service
- File validation (size, mime‑type).
- Chunking strategy (recursive heading split, token overlap).
- Vector store index (pgvector `ivfflat`).
- Retry & dead‑letter queue for failed background jobs.

### ESE Orchestrator
- Celery beat scheduler for retries.
- Result aggregation into a **Training Module JSON schema**.
- Versioned module storage for re‑run capability.

### Governance Service
- Rule editor UI (simple JSON DSL).
- Pre‑flight checks before persisting analysis.
- Automated remediation (PII redaction).

### Notification Service
- Jinja2 email templates.
- WebSocket/SSE broadcast for UI.
- Delivery status tracking (sent, bounced, opened).

### Auth Service
- Password‑less magic‑link login (optional for enterprise).
- Refresh‑token rotation.
- Device management (list/revoke tokens).

### API Gateway
- OpenAPI aggregation from downstream services.
- Rate limiting per tenant based on subscription tier.
- Central JSON logging.

### Front‑End (React/Next.js)
- Dynamic theming per tenant.
- Lesson view, interactive quiz, flashcards.
- Progress dashboard (score, completion %, time).
- Mobile‑first responsive design.

### Payments (Stripe)
- Customer & subscription provisioning on signup.
- Usage‑based over‑quota billing.
- Invoice email + portal link.

### CI / CD
- GitHub Actions: lint → test → build Docker images → push to registry.
- Canary deploy to staging, automated smoke tests.
- Rollback strategy (helm rollback, image tag).

---

## 5. Non‑Functional Requirements
| NFR | Target |
|-----|--------|
| Availability | ≥ 99.5 % (multi‑AZ) |
| Scalability | Horizontal pod autoscaling; vector DB sharding > 100 TB |
| Latency | Upload → analysis ≤ 30 s for a 10‑page PDF |
| Security | OWASP Top 10, TLS 1.3, secret rotation every 90 days |
| Data Residency | Region‑specific Postgres clusters (configurable) |
| Compliance | GDPR‑ready (right‑to‑erase, data export) |
| Observability | 99 % request tracing; alerts on error‑rate > 1 % |

---

## 6. Risk Matrix & Mitigations
| Risk | Impact | Likelihood | Mitigation |
|------|--------|------------|------------|
| Embedding cost blow‑out | High (operational) | Medium | Cache embeddings; fallback to open‑source model; per‑tenant usage limits. |
| Tenant data leak via RLS mis‑config | Critical | Low | Automated integration tests verifying RLS; CI lint rule enforcing `tenant_id`. |
| Stripe webhook loss | Medium | Low | Durable DB store for events; idempotent processing; retry queue. |
| Model hallucination / policy violation | Medium | Medium | Governance checks before persisting; human‑in‑the‑loop for high‑risk docs. |
| Vector search performance bottleneck | High | Medium | pgvector `ivfflat` index; benchmark; optional Qdrant off‑load. |
| Regulatory compliance gaps | High | Low | Early legal review; data‑subject rights endpoints. |

---

## 7. Success Metrics (Post‑Launch)
- **Adoption:** ≥ 10 paid tenants within 3 months.
- **Retention:** ≥ 80 % month‑over‑month renewal.
- **Throughput:** ≥ 500 documents/day on default SaaS tier.
- **Error Rate:** < 0.5 % of API calls return 5xx.
- **NPS:** ≥ 70.

---

## 8. Immediate Next Steps (Week 1)
1. **Finalize Ingestion Pipeline** – implement PDF/DOCX parsing, chunking, async worker, store embeddings.
2. **Add a minimal ESE orchestrator stub** – a single *summarizer* agent to validate end‑to‑end flow.
3. **Write integration tests** that simulate a full document upload → analysis → fetch result.
4. **Set up CI workflow** (lint, type‑checking, unit + integration tests).
5. **Create a Stripe sandbox integration** with a demo “Free” plan.

Once these are in place we can move into **Phase 1 → Phase 2** and continue the roadmap.

---

*Prepared by OpenCode – ready to start building.*
