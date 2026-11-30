"""Genuri de activitate (nomenclator pe organizație) și legarea lor de documente / înregistrări.

Revision ID: cgb_0002
Revises: cgb_0001
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "cgb_0002"
down_revision = "cgb_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "activity_kinds",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("report_activity_type", sa.String()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.UniqueConstraint("organization_id", "code", name="uq_activity_kinds_org_code"),
        sa.CheckConstraint(
            "report_activity_type IS NULL OR report_activity_type IN ('special_purpose','economic','other')",
            name="ck_activity_kinds_report_type",
        ),
    )
    for stmt in enable_rls_sql("activity_kinds"):
        op.execute(stmt)
    op.add_column("documents", sa.Column("activity_kind_id", pg.UUID, sa.ForeignKey("activity_kinds.id")))
    op.add_column("entry_lines", sa.Column("activity_kind_id", pg.UUID, sa.ForeignKey("activity_kinds.id")))
    op.create_index("ix_entry_lines_activity_kind", "entry_lines", ["activity_kind_id"])


def downgrade() -> None:
    op.drop_index("ix_entry_lines_activity_kind", table_name="entry_lines")
    op.drop_column("entry_lines", "activity_kind_id")
    op.drop_column("documents", "activity_kind_id")
    for stmt in disable_rls_sql("activity_kinds"):
        op.execute(stmt)
    op.drop_table("activity_kinds")
