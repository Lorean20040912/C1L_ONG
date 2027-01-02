"""Ordinul de plată / rândul extrasului cu tipul operațiunii (ca în 1C): plata furnizorului, impozite, salarii,
comision bancar etc.; contul corespondent ales de contabil pentru operațiunile fără regulă.

Revision ID: ent_0005
Revises: ent_0004
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "ent_0005"
down_revision = "ent_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_orders", sa.Column("operation", sa.String(), nullable=True))
    op.add_column("payment_orders", sa.Column("account_id", UUID(), sa.ForeignKey("accounts.id"), nullable=True))
    op.add_column("payment_orders", sa.Column("person_id", UUID(), sa.ForeignKey("persons.id"), nullable=True))


def downgrade() -> None:
    op.drop_column("payment_orders", "person_id")
    op.drop_column("payment_orders", "account_id")
    op.drop_column("payment_orders", "operation")
