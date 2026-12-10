"""Conturile beneficiarului: destinația contului (de ex. „Impozit pe venit — Trezoreria Centru”) și tipul plății
(income_tax / cnas / cnam) la contrapartidă — Ministerul Finanțelor are IBAN-uri diferite pe impozite și trezorerii;
ordinul de plată ține minte contul ales.

Revision ID: iban_0001
Revises: sal_0004
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op

revision = "iban_0001"
down_revision = "sal_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("counterparty_bank_accounts", sa.Column("purpose", sa.String(), nullable=True))
    op.add_column("counterparty_bank_accounts", sa.Column("tax_kind", sa.String(), nullable=True))
    op.add_column(
        "payment_orders",
        sa.Column(
            "counterparty_bank_account_id",
            sa.UUID(),
            sa.ForeignKey("counterparty_bank_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("payment_orders", "counterparty_bank_account_id")
    op.drop_column("counterparty_bank_accounts", "tax_kind")
    op.drop_column("counterparty_bank_accounts", "purpose")
