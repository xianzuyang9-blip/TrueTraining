"""Create audit_events and policy_violations tables

Revision ID: 0001
Revises:
Create Date: 2026-05-21
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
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
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_audit_tenant_created ON audit_events (tenant_id, created_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_audit_event_type ON audit_events (event_type)")
    op.execute("""
        CREATE OR REPLACE RULE no_update_audit AS
            ON UPDATE TO audit_events DO INSTEAD NOTHING
    """)
    op.execute("""
        CREATE OR REPLACE RULE no_delete_audit AS
            ON DELETE TO audit_events DO INSTEAD NOTHING
    """)
    op.create_table(
        "policy_violations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("audit_event_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("audit_events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("rule", sa.String(255), nullable=False),
        sa.Column("severity", sa.String(32), nullable=False, server_default=sa.text("'medium'")),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("flagged_by", sa.String(64), nullable=False, server_default=sa.text("'automated'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("policy_violations")
    op.execute("DROP TABLE IF EXISTS audit_events CASCADE")
