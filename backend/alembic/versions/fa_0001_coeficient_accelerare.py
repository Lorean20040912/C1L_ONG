"""Mijloace fixe: coeficientul de accelerare pentru metoda soldului degresiv (КоэффициентУскорения din 1C).

Revision ID: fa_0001
Revises: pd_0002
"""

import sqlalchemy as sa
from alembic import op

revision = "fa_0001"
down_revision = "pd_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("fixed_assets", sa.Column("acceleration_factor", sa.Numeric(6, 3)))


def downgrade() -> None:
    op.drop_column("fixed_assets", "acceleration_factor")
