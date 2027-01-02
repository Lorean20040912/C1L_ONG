"""Contribuția CNAS a angajatorului pe o linie de buget separată: implicit în fișa proiectului,
sau pe rândul de finanțare al contractului.

Revision ID: cnas_0001
Revises: fx_0002
"""

import sqlalchemy as sa

from alembic import op

revision = "cnas_0001"
down_revision = "fx_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("grants", sa.Column("cnas_budget_line_id", sa.UUID(), nullable=True))
    op.create_foreign_key("fk_grants_cnas_budget_line", "grants", "budget_lines", ["cnas_budget_line_id"], ["id"], ondelete="SET NULL")
    op.add_column("contract_funding", sa.Column("cnas_budget_line_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_contract_funding_cnas_line", "contract_funding", "budget_lines", ["cnas_budget_line_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("fk_contract_funding_cnas_line", "contract_funding", type_="foreignkey")
    op.drop_column("contract_funding", "cnas_budget_line_id")
    op.drop_constraint("fk_grants_cnas_budget_line", "grants", type_="foreignkey")
    op.drop_column("grants", "cnas_budget_line_id")
