"""Forma primirii pe linia bugetară pentru 5-CON: active imobilizate / stocuri / servicii / numerar (ca ВидПоступления din 1C).

Revision ID: con5_0001
Revises: bnk_0002
Create Date: 2026-12-05
"""

from alembic import op

revision = "con5_0001"
down_revision = "bnk_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_budget_lines_income_kind", "budget_lines")
    op.create_check_constraint(
        "ck_budget_lines_income_kind", "budget_lines",
        "income_kind IS NULL OR income_kind IN ('cash', 'non_cash', 'fixed_assets', 'stocks', 'services')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_budget_lines_income_kind", "budget_lines")
    op.create_check_constraint("ck_budget_lines_income_kind", "budget_lines", "income_kind IS NULL OR income_kind IN ('cash', 'non_cash')")
