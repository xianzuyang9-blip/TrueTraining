"""Create presence_sessions, presence_verifications, and presence_interruptions tables

Revision ID: ps_0001
Revises: ws_0001
Create Date: 2026-05-27
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ps_0001"
down_revision: str | None = "ws_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PRESENCE_TABLES = ["presence_sessions", "presence_verifications", "presence_interruptions"]


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS presence_sessions (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            evidence_package_id UUID NOT NULL,
            learner_id UUID NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            verification_count INTEGER NOT NULL DEFAULT 0,
            interruption_count INTEGER NOT NULL DEFAULT 0,
            liveness_method VARCHAR(128),
            identity_method VARCHAR(128),
            avg_similarity_score FLOAT,
            duration_seconds INTEGER,
            started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            completed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_presence_sessions_tenant ON presence_sessions (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_presence_sessions_learner ON presence_sessions (learner_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_presence_sessions_status ON presence_sessions (status)")

    op.execute("""
        CREATE OR REPLACE FUNCTION update_updated_at_column()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = NOW();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER set_presence_sessions_updated_at
            BEFORE UPDATE ON presence_sessions
            FOR EACH ROW
            EXECUTE FUNCTION update_updated_at_column()
    """)

    op.create_table(
        "presence_verifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("presence_sessions.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("similarity_score", sa.Float(), nullable=False),
        sa.Column("liveness_passed", sa.Boolean(), nullable=False),
        sa.Column("liveness_method", sa.String(128), nullable=True),
        sa.Column("identity_method", sa.String(128), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table(
        "presence_interruptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("presence_sessions.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("reason", sa.String(128), nullable=False),
        sa.Column("resumable", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("interrupted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    for table in _PRESENCE_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation_{table} ON {table} USING (tenant_id = current_setting('app.current_tenant', true)::uuid)")


def downgrade() -> None:
    for table in _PRESENCE_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}")
    op.drop_table("presence_interruptions")
    op.drop_table("presence_verifications")
    op.execute("DROP TRIGGER IF EXISTS set_presence_sessions_updated_at ON presence_sessions")
    op.execute("DROP FUNCTION IF EXISTS update_updated_at_column()")
    op.execute("DROP TABLE IF EXISTS presence_sessions CASCADE")
