"""Documentele de bancă și casă: linia de buget a proiectului (comisioane, cheltuieli plătite direct).

Revision ID: fx_0002
Revises: fx_0001
"""

import sqlalchemy as sa

from alembic import op

revision = "fx_0002"
down_revision = "fx_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "treasury_docs",
        sa.Column(
            "budget_line_id", sa.UUID(), sa.ForeignKey("budget_lines.id"), nullable=True
        ),
    )


def downgrade() -> None:
    op.drop_column("treasury_docs", "budget_line_id")
