"""Sexul persoanei (F / M), pentru rândurile „Femei” din M3 (BNS, Ordinul nr.135 din 01.12.2025).

Revision ID: ent_0008
Revises: ent_0007
Create Date: 2026-12-21
"""

import sqlalchemy as sa

from alembic import op

revision = "ent_0008"
down_revision = "ent_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("persons", sa.Column("gender", sa.String(1), nullable=True))


def downgrade() -> None:
    op.drop_column("persons", "gender")
