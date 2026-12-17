"""Amintire personală lunară pentru salariu, per firmă și utilizator.

Revision ID: ntf_0003
Revises: con5_0001
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

revision = "ntf_0003"
down_revision = "con5_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notification_preferences", sa.Column("salary_reminder", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("notification_preferences", sa.Column("salary_day", sa.Integer(), server_default=sa.text("5"), nullable=False))


def downgrade() -> None:
    op.drop_column("notification_preferences", "salary_day")
    op.drop_column("notification_preferences", "salary_reminder")
