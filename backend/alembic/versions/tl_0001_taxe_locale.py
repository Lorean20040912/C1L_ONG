"""Registrul obiectelor impozabile pentru taxele locale (clădiri, terenuri).

Revision ID: tl_0001
Revises: mrg_0013
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "tl_0001"
down_revision = "mrg_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "local_tax_objects",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("cadastral_no", sa.String()),
        sa.Column("address", sa.String()),
        sa.Column("cuatm", sa.String()),
        sa.Column("area_m2", sa.Numeric(14, 2)),
        sa.Column("taxable_value", sa.Numeric(15, 2), nullable=False),
        sa.Column("rate_pct", sa.Numeric(7, 4), nullable=False),
        sa.Column("owned_from", sa.Date(), nullable=False),
        sa.Column("owned_to", sa.Date()),
        sa.Column("exempt", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("exemption_note", sa.String()),
        sa.Column("note", sa.String()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('building','land')", name="ck_local_tax_objects_kind"),
        sa.CheckConstraint("taxable_value >= 0 AND rate_pct >= 0", name="ck_local_tax_objects_nonneg"),
        sa.CheckConstraint("owned_to IS NULL OR owned_to >= owned_from", name="ck_local_tax_objects_dates"),
    )
    op.create_index("ix_local_tax_objects_org", "local_tax_objects", ["organization_id", "kind"])
    for stmt in enable_rls_sql("local_tax_objects"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("local_tax_objects"):
        op.execute(stmt)
    op.drop_table("local_tax_objects")
