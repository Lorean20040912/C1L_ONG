"""Pontajul lunii (tabelul de evidență a timpului de lucru): celule pe zile, validat → zile lucrate în calcul.

Revision ID: ts_0001
Revises: ctr_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "ts_0001"
down_revision = "ctr_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "timesheets",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("doc_number", sa.String()),
        sa.Column("doc_date", sa.Date()),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("rows", pg.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.UniqueConstraint("organization_id", "year", "month", name="uq_timesheets_org_month"),
    )
    for stmt in enable_rls_sql("timesheets"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("timesheets"):
        op.execute(stmt)
    op.drop_table("timesheets")
