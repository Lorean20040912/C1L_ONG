"""Temeiul cotelor TVA fără trimiterea la configurația 1C.

Revision ID: ent_0023
Revises: ent_0022
Create Date: 2026-12-23 23:50:00
"""

from alembic import op

revision = "ent_0023"
down_revision = "ent_0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE tax_rates SET legal_basis = regexp_replace(legal_basis, ';\\s*enumerarea \\S+ din configurația 1C( — de verificat de contabilul-șef)?', '') "
        "WHERE code LIKE 'VAT%' AND legal_basis LIKE '%configurația 1C%'"
    )


def downgrade() -> None:
    pass
