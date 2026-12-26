"""Lotul L2b — regimul TVA al livrărilor (impozabilă / cota 0% / fără drept de deducere) pe rândurile de vânzare.

Revision ID: l2b_0001
Revises: mrg_0012
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

revision = "l2b_0001"
down_revision = "mrg_0012"
branch_labels = None
depends_on = None

TABLES = ("sales_invoice_lines", "l2_document_lines")


def upgrade() -> None:
    for t in TABLES:
        op.add_column(t, sa.Column("vat_regime", sa.String(), server_default=sa.text("'taxable'"), nullable=False))
        op.create_check_constraint(f"ck_{t}_vat_regime", t, "vat_regime in ('taxable','zero','exempt')")


def downgrade() -> None:
    for t in TABLES:
        op.drop_constraint(f"ck_{t}_vat_regime", t)
        op.drop_column(t, "vat_regime")
