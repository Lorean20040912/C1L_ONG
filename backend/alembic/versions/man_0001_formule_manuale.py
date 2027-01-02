"""Formulele contabile corectate de mână pe document (factura primită): pe fiecare rând generat Dt / Kt / conținut
ales de contabil, ținut lângă valorile automate de la salvare (dacă rândul facturii se schimbă, corectarea nu se mai aplică).

Revision ID: man_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "man_0001"
down_revision = "rep_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("manual_entries", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "manual_entries")
