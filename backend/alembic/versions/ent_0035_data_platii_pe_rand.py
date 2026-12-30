"""Data reală a plății pe fiecare rând al calculului (payroll_entries.paid_on): data îndreptării către plată (ordinul
salariului net sau, la import, documentul „Îndreptare către plată” din 1C). IPC21 ia rândul în luna acestei date.

Revision ID: ent_0035
Revises: bnk_0010
"""

import sqlalchemy as sa

from alembic import op

revision = "ent_0035"
down_revision = "bnk_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payroll_entries", sa.Column("paid_on", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("payroll_entries", "paid_on")
