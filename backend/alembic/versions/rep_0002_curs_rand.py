"""Rapoarte către finanțator: cum s-a ales cursul rândului — automat din tranșe (gol), tranșa aleasă de mână („tranche”, cursul
urmează tranșa) sau cursul scris de mână („rate”, rămâne cum e). Rândurile preluate din rapoartele depuse rămân cu cursul lor.

Revision ID: rep_0002
"""

import sqlalchemy as sa
from alembic import op

revision = "rep_0002"
down_revision = "rep_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("donor_report_rows", sa.Column("rate_mode", sa.String(), nullable=True))
    op.execute("UPDATE donor_report_rows SET rate_mode = 'rate' WHERE kind = 'imported'")


def downgrade() -> None:
    op.drop_column("donor_report_rows", "rate_mode")
