# True Training

**Adaptive institutional intelligence infrastructure.**  
Not an LMS. A clean-room platform initialized from first principles.

---

## Quick Start

```bash
# 1. Clone and configure
cp .env.example .env
# Edit .env — set OPENAI_API_KEY or ANTHROPIC_API_KEY at minimum

# 2. Start everything
make up

# 3. Verify all services are healthy
make ps
```

Services will be available at:

| Service             | URL                       |
|---------------------|---------------------------|
| API Gateway         | http://localhost:8000      |
| Auth Service        | http://localhost:8001/docs |
| Workspace Service   | http://localhost:8002/docs |
| Ingestion Service   | http://localhost:8003/docs |
| ESE Orchestrator    | http://localhost:8004/docs |
| Governance Service  | http://localhost:8005/docs |
| Notification Service| http://localhost:8006/docs |

---

## Architecture

See [`docs/architecture/adr/`](docs/architecture/adr/) for all Architecture Decision Records.

Key decisions:
- **ADR-001** — Service-oriented architecture
- **ADR-003** — AI provider abstraction (OpenAI / Anthropic / Ollama)
- **ADR-004** — Governance audit as first-class service
- **ADR-005** — Multi-tenancy from initialization (every table has `tenant_id`)
- **ADR-006** — Event-driven inter-service communication (Redis Streams)
- **ADR-007** — Phase sequencing: pipeline before features ✅ Accepted

---

## Project Structure

```
true-training/
├── docker-compose.yml          # Local dev — runs all services + infra
├── Makefile                    # Developer commands (make up, make logs, etc.)
├── .env.example                # Copy to .env, fill in secrets
├── docs/
│   └── architecture/
│       └── adr/                # Architecture Decision Records (ADR-001–007)
├── shared/                     # Shared library (copied into each service image)
│   ├── middleware/
│   │   └── tenant.py           # Tenant context extraction + enforcement (ADR-005)
│   ├── events/
│   │   ├── schema.py           # Event type registry + typed payloads (ADR-006)
│   │   └── bus.py              # Redis Streams publisher/subscriber
│   └── db/
│       └── session.py          # Tenant-scoped async SQLAlchemy sessions
├── services/
│   ├── api-gateway/            # Routing, rate limiting, auth forwarding
│   ├── auth-service/           # Identity, JWT, tenant resolution
│   ├── workspace-service/      # Tenant / org / user management
│   ├── ingestion-service/      # Document → chunks → embeddings
│   ├── ese-orchestrator/       # AI ensemble reasoning pipeline
│   ├── governance-service/     # Audit log, explainability, compliance
│   └── notification-service/   # Async alerts and delivery
└── infra/
    ├── postgres/
    │   └── init.sql            # Extensions (pgvector), tenants table, audit_events
    └── redis/
        └── redis.conf          # Redis Streams config
```

---

## Phase 1 Completion Criteria (ADR-007)

Phase 1 is done when **all five gates** are green:

- [ ] Documents can be ingested, chunked, embedded, and stored with full tenant isolation
- [ ] ESE orchestrator processes ingested documents through the ensemble pipeline
- [ ] Every AI decision has a corresponding governance audit record
- [ ] Pipeline is observable — structured logs, correlation IDs, event traces
- [ ] Integration tests cover the full document → intelligence path end-to-end

**Do not start Phase 2 work until all five are checked.**

---

## Development Commands

```bash
make up                  # Start all services
make down                # Stop all services
make logs                # Tail all logs
make logs svc=ingestion-service   # Tail one service
make shell-db            # psql into postgres
make migrate             # Run Alembic migrations
make lint                # Run ruff across all services
make test                # Run all service tests
make clean               # Remove volumes (destructive)
```

---

## ADR Process

Every architectural decision must be recorded **before implementation begins**.

1. Copy an existing ADR from `docs/architecture/adr/` as a template
2. Assign the next sequential ID
3. Fill in Context, Decision, Consequences, Alternatives Considered
4. Set status to `Proposed`
5. Get team review → set to `Accepted` or `Rejected`
6. Update `true-training-architecture.html` ADR registry

> When in doubt: re-implement cleanly instead of migrating.
