"""Acorduri date personale: adresa operatorului, adresa subiectului, datele b/i (criptate) — pentru formularul tipărit din 1C.

Revision ID: pd_0002
Revises: pd_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "pd_0002"
down_revision = "pd_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("l5_pd_consents", sa.Column("operator_address", sa.String()))
    op.add_column("l5_pd_consents", sa.Column("subject_address", sa.String()))
    op.add_column("l5_pd_consents", sa.Column("id_document_enc", sa.String()))


def downgrade() -> None:
    op.drop_column("l5_pd_consents", "id_document_enc")
    op.drop_column("l5_pd_consents", "subject_address")
    op.drop_column("l5_pd_consents", "operator_address")
