"""Contractul: suma lunară dată ca brut (implicit) sau ca „salariu total” (brut + CNAS angajator, ca în bugetele
de granturi ale ONG); brutul se deduce lunar din total cu cota CNAS în vigoare.

Revision ID: ctr_0001
Revises: cal_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "ctr_0001"
down_revision = "cal_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contracts", sa.Column("amount_basis", sa.String(), server_default=sa.text("'gross'"), nullable=False))


def downgrade() -> None:
    op.drop_column("contracts", "amount_basis")
