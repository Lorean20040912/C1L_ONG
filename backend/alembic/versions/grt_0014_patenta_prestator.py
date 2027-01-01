"""Patenta de întreprinzător a prestatorului (contract civil fără rețineri): numărul și data până la care e valabilă.

Actele de după această dată nu se mai pot plăti fără rețineri: se calculează ca prestări servicii (impozit, CAS, CNAM).

Revision ID: grt_0014
Revises: grt_0013
Create Date: 2027-01-01
"""

import sqlalchemy as sa

from alembic import op

revision = "grt_0014"
down_revision = "grt_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contracts", sa.Column("patent_number", sa.String(40)))
    op.add_column("contracts", sa.Column("patent_valid_to", sa.Date()))


def downgrade() -> None:
    op.drop_column("contracts", "patent_valid_to")
    op.drop_column("contracts", "patent_number")
