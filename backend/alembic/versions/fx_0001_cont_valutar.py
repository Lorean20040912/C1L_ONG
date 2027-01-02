"""Conturile contabile legate de conturi bancare în valută se marchează „valutare” (reevaluarea la închiderea lunii).

Revision ID: fx_0001
Revises: iban_0002
"""

from alembic import op

revision = "fx_0001"
down_revision = "iban_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE accounts SET is_currency = true
        WHERE coalesce(is_currency, false) = false
          AND id IN (SELECT account_id FROM bank_accounts WHERE account_id IS NOT NULL AND upper(currency) <> 'MDL')
        """
    )


def downgrade() -> None:
    pass
