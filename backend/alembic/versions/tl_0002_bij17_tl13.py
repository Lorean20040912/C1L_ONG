"""BIJ17 (câmpuri pe obiect) și TL13 (linii pe taxe locale pe trimestru).

Revision ID: tl_0002
Revises: mrg_0014
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "tl_0002"
down_revision = "mrg_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("local_tax_objects", sa.Column("bij_row", sa.SmallInteger()))
    op.add_column("local_tax_objects", sa.Column("bonitate", sa.Numeric(8, 4)))
    op.add_column("local_tax_objects", sa.Column("rate_per_ha", sa.Numeric(12, 2)))
    op.add_column("local_tax_objects", sa.Column("relief", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")))
    op.add_column("local_tax_objects", sa.Column("relief_code", sa.String()))
    op.create_check_constraint("ck_local_tax_objects_bij_row", "local_tax_objects", "bij_row IS NULL OR bij_row BETWEEN 1 AND 7")
    op.create_table(
        "local_tax_levies",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("base", sa.Numeric(15, 2), nullable=False),
        sa.Column("rate", sa.Numeric(15, 4), nullable=False),
        sa.Column("relief", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("local_part", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("cuatm", sa.String()),
        sa.Column("subdivision", sa.String()),
        sa.Column("note", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("base >= 0 AND rate >= 0 AND relief >= 0 AND local_part >= 0", name="ck_local_tax_levies_nonneg"),
    )
    op.create_index("ix_local_tax_levies_org", "local_tax_levies", ["organization_id", "period_from"])
    for stmt in enable_rls_sql("local_tax_levies"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("local_tax_levies"):
        op.execute(stmt)
    op.drop_table("local_tax_levies")
    op.drop_constraint("ck_local_tax_objects_bij_row", "local_tax_objects")
    for c in ("relief_code", "relief", "rate_per_ha", "bonitate", "bij_row"):
        op.drop_column("local_tax_objects", c)
