-- =============================================================
-- True Training — Postgres Initialization
-- Runs once on first container start.
-- Extensions and shared schema only — service-specific tables
-- are managed by each service's Alembic migrations.
-- =============================================================

-- pgvector: semantic embedding storage (ADR-001, ingestion-service)
CREATE EXTENSION IF NOT EXISTS vector;

-- uuid generation
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- pg_trgm: fuzzy text search on document content
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- =============================================================
-- TENANTS table (owned by workspace-service, referenced by all)
-- This is the authoritative tenant registry. All other tables
-- reference tenant_id from this table.
-- ADR-005: multi-tenancy from initialization.
-- =============================================================

CREATE TABLE IF NOT EXISTS tenants (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    slug        VARCHAR(64) UNIQUE NOT NULL,
    name        VARCHAR(255) NOT NULL,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- =============================================================
-- ROW-LEVEL SECURITY policy template
-- Each service's Alembic migrations enable RLS on their tables.
-- This comment documents the expected pattern:
--
--   ALTER TABLE <table> ENABLE ROW LEVEL SECURITY;
--   CREATE POLICY tenant_isolation ON <table>
--     USING (tenant_id = current_setting('app.current_tenant_id')::uuid);
--
-- The middleware layer sets app.current_tenant_id on each connection.
-- ADR-005: enforced at schema + query + service layers.
-- =============================================================

-- =============================================================
-- AUDIT LOG table (owned by governance-service)
-- Append-only. No updates, no deletes.
-- ADR-004: governance audit as first-class service.
-- =============================================================

CREATE TABLE IF NOT EXISTS audit_events (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    user_id         UUID,
    event_type      VARCHAR(128) NOT NULL,
    producer_service VARCHAR(64) NOT NULL,
    resource_type   VARCHAR(128),
    resource_id     UUID,
    ai_model        VARCHAR(128),
    ai_provider     VARCHAR(64),
    prompt_hash     VARCHAR(64),
    outcome         JSONB,
    flags           TEXT[] DEFAULT '{}',
    schema_version  VARCHAR(16) NOT NULL DEFAULT '1.0',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_tenant_created
    ON audit_events (tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_event_type
    ON audit_events (event_type);

-- Ensure audit_events is append-only: deny updates and deletes
CREATE OR REPLACE RULE no_update_audit AS ON UPDATE TO audit_events DO INSTEAD NOTHING;
CREATE OR REPLACE RULE no_delete_audit AS ON DELETE TO audit_events DO INSTEAD NOTHING;
