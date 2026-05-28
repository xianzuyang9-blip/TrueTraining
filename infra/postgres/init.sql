-- =============================================================
-- True Training — Postgres Initialization
-- Runs once on first container start.
-- Extensions, shared schema, and shared DB functions only.
-- Service-specific tables are managed by each service's
-- Alembic migrations. The audit_events table is owned by
-- governance-service (gs_0001 migration).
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
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    slug VARCHAR(64) UNIQUE NOT NULL,
    name VARCHAR(255) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- =============================================================
-- Shared DB function: update_updated_at_column()
-- Used by triggers on tables with updated_at columns.
-- Defined here (idempotent via CREATE OR REPLACE) so that
-- individual service migrations don't conflict with each other.
-- =============================================================
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- =============================================================
-- ROW-LEVEL SECURITY policy template
-- Each service's Alembic migrations enable RLS on their tables.
-- This comment documents the expected pattern:
--
-- ALTER TABLE <table> ENABLE ROW LEVEL SECURITY;
-- CREATE POLICY tenant_isolation ON <table>
--   USING (tenant_id = current_setting('app.current_tenant', true)::uuid);
--
-- The middleware layer sets app.current_tenant on each connection.
-- ADR-005: enforced at schema + query + service layers.
-- =============================================================
