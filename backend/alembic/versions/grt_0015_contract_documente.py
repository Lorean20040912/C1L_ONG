"""Documentele unui contract (actele de recepție, acordurile adiționale): legătura contract ↔ document.

Un document legat de un contract nu mai apare la închiderea lunii ca „document neînregistrat”: e doar originalul.

Revision ID: grt_0015
Revises: grt_0014
Create Date: 2027-01-01
"""

import sqlalchemy as sa

from alembic import op

revision = "grt_0015"
down_revision = "grt_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contract_documents",
        sa.Column("contract_id", sa.UUID(), sa.ForeignKey("contracts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("document_id", sa.UUID(), sa.ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("ix_contract_documents_document", "contract_documents", ["document_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_contract_documents_document", table_name="contract_documents")
    op.drop_table("contract_documents")
