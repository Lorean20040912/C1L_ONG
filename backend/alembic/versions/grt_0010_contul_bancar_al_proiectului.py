"""Contul bancar al proiectului (grants.bank_account_id): se alege la crearea proiectului; rândurile extrasului de pe
acel cont, din perioada proiectului, merg pe proiect (un cont poate servi mai multe proiecte în perioade diferite).

Revision ID: grt_0010
Revises: ent_0035
"""

import sqlalchemy as sa

from alembic import op

revision = "grt_0010"
down_revision = "ent_0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("grants", sa.Column("bank_account_id", sa.UUID(), sa.ForeignKey("bank_accounts.id"), nullable=True))


def downgrade() -> None:
    op.drop_column("grants", "bank_account_id")
