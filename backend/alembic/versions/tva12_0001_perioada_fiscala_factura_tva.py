"""TVA12: perioada fiscală a facturii (o factură eliberată într-o lună poate intra în declarația lunii anterioare).

Revision ID: tva12_0001
Revises: mrg_0013
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "tva12_0001"
down_revision = "mrg_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vat_invoices", sa.Column("tax_period", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("vat_invoices", "tax_period")
