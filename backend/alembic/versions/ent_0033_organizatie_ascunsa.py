"""Organizația se poate ascunde din lista utilizatorului (organization_members.hidden), fără a-i șterge datele.

Revision ID: ent_0033
Revises: ent_0032
"""

import sqlalchemy as sa

from alembic import op

revision = "ent_0033"
down_revision = "ent_0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("organization_members", sa.Column("hidden", sa.Boolean(), server_default=sa.text("false"),
                                                    nullable=False))


def downgrade() -> None:
    op.drop_column("organization_members", "hidden")
