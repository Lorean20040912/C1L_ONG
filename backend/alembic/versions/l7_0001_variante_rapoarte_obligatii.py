"""Variante de raport per utilizator și marcaje ale obligațiilor contabilului (lotul L7).

Revision ID: l7_0001
Revises: mrg_0011
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "l7_0001"
down_revision = "mrg_0011"
branch_labels = None
depends_on = None

TABLES = ("l7_report_variants", "obligation_marks")


def upgrade() -> None:
    op.create_table(
        "l7_report_variants",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", pg.UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("report_code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("params", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.UniqueConstraint("organization_id", "user_id", "report_code", "name", name="uq_l7_report_variants_name"),
    )
    op.create_table(
        "obligation_marks",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("done_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("done_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("note", sa.String()),
        sa.UniqueConstraint("organization_id", "code", "period_from", name="uq_obligation_marks"),
    )
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
        op.drop_table(table)
