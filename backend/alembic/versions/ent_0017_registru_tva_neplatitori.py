"""Registrul facturilor fiscale (TVA): rândurile automate ale neplătitorilor de TVA (sau dinainte de înregistrarea
ca plătitor) se scot — neplătitorul nu are cartea de vânzări / achiziții.

Revision ID: ent_0017
Revises: ent_0016
Create Date: 2026-12-21
"""

from alembic import op

revision = "ent_0017"
down_revision = "ent_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DELETE FROM vat_invoices v USING organizations o WHERE o.id = v.organization_id AND v.note = 'auto:l2b' "
        "AND (o.vat_payer_from IS NULL OR v.issue_date < o.vat_payer_from)"
    )


def downgrade() -> None:
    pass  # rândurile automate se refac la reînregistrarea documentelor
