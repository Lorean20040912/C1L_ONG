"""Document „Taxe locale” (după МестныеСборы din 1C), sursa declarației TL13.

Revision ID: tl_0002
Revises: ntf_0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "tl_0002"
down_revision = "ntf_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "local_fee_docs",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("semester", sa.Integer(), nullable=False),
        sa.Column("doc_date", sa.Date(), nullable=False),
        sa.Column("lines", pg.JSONB, nullable=False),
        sa.Column("total", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id")),
        sa.Column("posted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("semester IN (1,2)", name="ck_local_fee_docs_semester"),
    )
    op.create_index("ix_local_fee_docs_org", "local_fee_docs", ["organization_id", "year", "semester"])
    for stmt in enable_rls_sql("local_fee_docs"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("local_fee_docs"):
        op.execute(stmt)
    op.drop_table("local_fee_docs")
