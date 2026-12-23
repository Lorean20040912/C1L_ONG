"""Observațiile testerilor („Raportează o problemă”).

Revision ID: ent_0022
Revises: ent_0021
Create Date: 2026-12-23 20:00:00
"""

import sqlalchemy as sa
from alembic import op

from app.core.rls import disable_rls_sql, enable_rls_sql


revision = "ent_0022"
down_revision = "ent_0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feedback",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.String(length=20), server_default=sa.text("'problem'"), nullable=False),
        sa.Column("screen", sa.String(length=200), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'new'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for stmt in enable_rls_sql("feedback"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("feedback"):
        op.execute(stmt)
    op.drop_table("feedback")
