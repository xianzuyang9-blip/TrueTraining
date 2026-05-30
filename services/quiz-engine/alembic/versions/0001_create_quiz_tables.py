"""Create quiz_sets and quizzes tables

Revision ID: qe_0001
Revises: pe_0001
Create Date: 2026-05-24
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "qe_0001"
down_revision: str | None = "pe_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_QUIZ_TABLES = ["quiz_sets", "quizzes"]


def upgrade() -> None:
    op.create_table(
        "quiz_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("lesson_set_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("lesson_sets.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("passing_score", sa.Integer(), nullable=True, server_default="70"),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'draft'"), index=True),
        sa.Column("metadata", postgresql.JSONB(none_as_null=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_table(
        "quizzes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("quiz_set_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("quiz_sets.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("question_type", sa.String(64), nullable=False),
        sa.Column("correct_answer", sa.Text(), nullable=True),
        sa.Column("options", postgresql.JSONB(none_as_null=False), nullable=True),
        sa.Column("points", sa.Integer(), nullable=True, server_default="1"),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("metadata", postgresql.JSONB(none_as_null=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    for table in _QUIZ_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation_{table} ON {table} USING (tenant_id = current_setting('app.current_tenant', true)::uuid)")


def downgrade() -> None:
    for table in _QUIZ_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}")
    op.drop_table("quizzes")
    op.drop_table("quiz_sets")
