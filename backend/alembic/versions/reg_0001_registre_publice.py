"""Registrele publice pentru identificarea după IDNO (ASP: întreprinderi, ONG; SFS: plătitorii TVA).

Revision ID: reg_0001
Revises: cnas_0001
"""

import sqlalchemy as sa

from alembic import op

revision = "reg_0001"
down_revision = "cnas_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "registry_companies",
        sa.Column("idno", sa.String(13), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("legal_form", sa.String()),
        sa.Column("address", sa.String()),
        sa.Column("cuatm", sa.String()),
        sa.Column("director", sa.String()),
        sa.Column("caem", sa.String()),
        sa.Column("registered_on", sa.Date()),
        sa.Column("liquidated_on", sa.Date()),
        sa.Column("source", sa.String()),
        sa.Column("vat_name", sa.String()),
        sa.Column("vat_registered_on", sa.Date()),
        sa.Column("vat_cancelled_on", sa.Date()),
    )
    op.create_table(
        "registry_imports",
        sa.Column("kind", sa.String(), primary_key=True),
        sa.Column("resource", sa.String(), nullable=False),
        sa.Column("as_of", sa.Date()),
        sa.Column("rows", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("registry_imports")
    op.drop_table("registry_companies")
