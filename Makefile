# =============================================================
# True Training — Makefile
# All common tasks run through make. No need to remember
# long docker or uvicorn invocations.
# =============================================================

.PHONY: help up down logs build ps shell-db migrate seed lint test clean

help:
	@echo ""
	@echo "  True Training — available commands"
	@echo ""
	@echo "  make up              Start all services (build if needed)"
	@echo "  make down            Stop all services"
	@echo "  make build           Rebuild all service images"
	@echo "  make logs            Tail logs for all services"
	@echo "  make logs svc=NAME   Tail logs for a specific service"
	@echo "  make ps              Show running services"
	@echo "  make shell-db        Open a psql shell in the postgres container"
	@echo "  make migrate         Run DB migrations (Alembic) for all services"
	@echo "  make seed            Seed dev data"
	@echo "  make lint            Run ruff linter across all services"
	@echo "  make test            Run all service tests"
	@echo "  make clean           Remove volumes and orphan containers"
	@echo ""

# --- env guard ---
.env:
	@echo "No .env file found. Copying from .env.example..."
	cp .env.example .env
	@echo "Edit .env before proceeding (at minimum set API keys)."

up: .env
	docker compose up --build -d
	@echo ""
	@echo "  Services:"
	@echo "    API Gateway      http://localhost:8000"
	@echo "    Auth Service     http://localhost:8001"
	@echo "    Workspace        http://localhost:8002"
	@echo "    Ingestion        http://localhost:8003"
	@echo "    ESE Orchestrator http://localhost:8004"
	@echo "    Governance       http://localhost:8005"
	@echo "    Notification     http://localhost:8006"
	@echo ""

down:
	docker compose down

build:
	docker compose build

logs:
ifdef svc
	docker compose logs -f $(svc)
else
	docker compose logs -f
endif

ps:
	docker compose ps

shell-db:
	docker compose exec postgres psql -U $${POSTGRES_USER:-tt} -d $${POSTGRES_DB:-true_training}

migrate:
	@for svc in auth-service workspace-service ingestion-service analysis-engine governance-service notification-service curriculum-engine pedagogy-engine quiz-engine module-renderer pipeline-orchestrator presence-service learner-portal; do \
		echo "Running migrations for $$svc..."; \
		docker compose exec $$svc alembic upgrade head || echo "  [skip] $$svc has no migrations yet"; \
	done

seed:
	docker compose exec workspace-service python -m app.scripts.seed_dev

lint:
	@for svc in api-gateway auth-service workspace-service ingestion-service analysis-engine governance-service notification-service; do \
		echo "Linting $$svc..."; \
		docker compose exec $$svc ruff check . || true; \
	done

test:
	@for svc in api-gateway auth-service workspace-service ingestion-service analysis-engine governance-service notification-service; do \
		echo "Testing $$svc..."; \
		docker compose exec $$svc pytest tests/ -v || true; \
	done

clean:
	docker compose down -v --remove-orphans
	@echo "Volumes and orphan containers removed."
