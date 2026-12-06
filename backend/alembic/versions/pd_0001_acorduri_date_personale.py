"""Acorduri la prelucrarea datelor personale (după СогласиеНаОбработкуПерсональныхДанных din 1C).

Revision ID: pd_0001
Revises: tl_0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "pd_0001"
down_revision = "tl_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "l5_pd_consents",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("person_id", pg.UUID, sa.ForeignKey("persons.id"), nullable=False),
        sa.Column("number", sa.String()),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date()),
        sa.Column("responsible", sa.String()),
        sa.Column("operator_address", sa.String()),
        sa.Column("subject_address", sa.String()),
        sa.Column("id_document", sa.String()),
        sa.Column("revoked_date", sa.Date()),
        sa.Column("comment", sa.Text()),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.CheckConstraint("valid_until IS NULL OR valid_until >= received_date", name="ck_l5_pd_consents_term"),
    )
    op.create_index("ix_l5_pd_consents_org", "l5_pd_consents", ["organization_id", "person_id"])
    for stmt in enable_rls_sql("l5_pd_consents"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("l5_pd_consents"):
        op.execute(stmt)
    op.drop_table("l5_pd_consents")
