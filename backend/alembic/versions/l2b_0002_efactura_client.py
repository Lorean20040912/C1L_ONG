"""Lotul L2b — clientul mesajului e-Factura (o prestare multi-contrapartidă produce câte un XML pe client).

Revision ID: l2b_0002
Revises: l2b_0001
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "l2b_0002"
down_revision = "l2b_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("efactura_messages", sa.Column("counterparty_id", pg.UUID, sa.ForeignKey("counterparties.id"), nullable=True))


def downgrade() -> None:
    op.drop_column("efactura_messages", "counterparty_id")
