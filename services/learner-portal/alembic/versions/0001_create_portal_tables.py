"""Create enrollments, enrollment_progress, training_sessions, and certificates tables

Revision ID: lp_0001
Revises: ws_0001
Create Date: 2026-05-27
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "lp_0001"
down_revision: str | None = "ws_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PORTAL_TABLES = ["enrollments", "enrollment_progress", "training_sessions", "certificates"]

_TABLES_WITH_UPDATED_AT = ["enrollments", "enrollment_progress", "training_sessions"]


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS enrollments (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            learner_id UUID NOT NULL,
            package_id UUID NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            enrolled_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            completed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_enrollments_tenant ON enrollments (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_enrollments_learner ON enrollments (learner_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS enrollment_progress (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            enrollment_id UUID NOT NULL REFERENCES enrollments(id) ON DELETE CASCADE,
            lesson_id UUID NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'not_started',
            score NUMERIC(5,2),
            completed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_enrollment_progress_tenant ON enrollment_progress (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_enrollment_progress_enrollment ON enrollment_progress (enrollment_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS training_sessions (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            enrollment_id UUID NOT NULL REFERENCES enrollments(id) ON DELETE CASCADE,
            presence_session_id UUID,
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            completed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_training_sessions_tenant ON training_sessions (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_training_sessions_enrollment ON training_sessions (enrollment_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS certificates (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            learner_id UUID NOT NULL,
            enrollment_id UUID NOT NULL REFERENCES enrollments(id) ON DELETE CASCADE,
            issued_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            certificate_url VARCHAR(512),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_certificates_tenant ON certificates (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_certificates_learner ON certificates (learner_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_certificates_enrollment ON certificates (enrollment_id)")

    op.execute("""
        CREATE OR REPLACE FUNCTION update_updated_at_column()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = NOW();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)

    for table in _TABLES_WITH_UPDATED_AT:
        op.execute(f"""
            CREATE TRIGGER set_updated_at
            BEFORE UPDATE ON {table}
            FOR EACH ROW
            EXECUTE FUNCTION update_updated_at_column()
        """)

    for table in _PORTAL_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation_{table} ON {table} USING (tenant_id = current_setting('app.current_tenant', true)::uuid)")


def downgrade() -> None:
    for table in _PORTAL_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}")

    for table in _TABLES_WITH_UPDATED_AT:
        op.execute(f"DROP TRIGGER IF EXISTS set_updated_at ON {table}")

    op.execute("DROP FUNCTION IF EXISTS update_updated_at_column() CASCADE")

    op.drop_table("certificates")
    op.drop_table("training_sessions")
    op.drop_table("enrollment_progress")
    op.drop_table("enrollments")
