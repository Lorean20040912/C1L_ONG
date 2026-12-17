"""Cumul intern și cumul extern la salarii.

`contracts.cumul_kind`: baza / intern / extern (NULL la contractul civil), `contracts.external_employer`.
Contractele CIM existente: de bază → baza, restul (fără scutiri, 12% pe baza proprie) → extern.

Revision ID: cgb_0001
Revises: fixd_0003
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "cgb_0001"
down_revision = "fixd_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contracts", sa.Column("cumul_kind", sa.String(), nullable=True))
    op.add_column("contracts", sa.Column("external_employer", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_contracts_cumul_kind", "contracts", "cumul_kind IS NULL OR cumul_kind IN ('baza','intern','extern')"
    )
    op.execute("UPDATE contracts SET cumul_kind = CASE WHEN is_main_job THEN 'baza' ELSE 'extern' END WHERE type = 'cim'")


def downgrade() -> None:
    op.drop_constraint("ck_contracts_cumul_kind", "contracts")
    op.drop_column("contracts", "external_employer")
    op.drop_column("contracts", "cumul_kind")
