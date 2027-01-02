"""Facturi: nota „Achitat” — numerar sau transfer (în 1C se scria în comentariu)

Revision ID: ent_0028
"""

import sqlalchemy as sa
from alembic import op

revision = "ent_0028"
down_revision = "ent_0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("paid_method", sa.String(10), nullable=True))
    op.create_check_constraint("ck_documents_paid_method", "documents", "paid_method IN ('cash', 'transfer')")


def downgrade() -> None:
    op.drop_constraint("ck_documents_paid_method", "documents", type_="check")
    op.drop_column("documents", "paid_method")
