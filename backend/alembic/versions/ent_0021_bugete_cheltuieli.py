"""Bugetul anual pe articolele de cheltuieli (încape sau nu înainte de plată).

Revision ID: ent_0021
Revises: ent_0020
Create Date: 2026-12-23 08:00:00
"""

import sqlalchemy as sa
from alembic import op

from app.core.rls import disable_rls_sql, enable_rls_sql


revision = "ent_0021"
down_revision = "ent_0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cost_budgets",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("cost_item_id", sa.UUID(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=15, scale=2), nullable=False),
        sa.ForeignKeyConstraint(["cost_item_id"], ["cost_items.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "cost_item_id", "year", name="uq_cost_budgets"),
    )
    for stmt in enable_rls_sql("cost_budgets"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("cost_budgets"):
        op.execute(stmt)
    op.drop_table("cost_budgets")
