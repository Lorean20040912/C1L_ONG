"""Noutățile fiscale găsite de asistent (legal_updates): rezumat, sursă, cote propuse, acceptare de către contabil.

Revision ID: ent_0018
Revises: ent_0017
Create Date: 2026-12-22
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "ent_0018"
down_revision = "ent_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "legal_updates",
        sa.Column("id", postgresql.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("source_url", sa.String(), nullable=True),
        sa.Column("source_title", sa.String(), nullable=True),
        sa.Column("proposed", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'new'"), nullable=False),
        sa.Column("found_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=True),
        sa.Column("found_by", postgresql.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_by", postgresql.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fingerprint", name="uq_legal_updates_fingerprint"),
    )


def downgrade() -> None:
    op.drop_table("legal_updates")
