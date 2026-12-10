"""Numărul tabelar al persoanei (ca în 1C), unic în organizație; persoanele existente primesc numere în ordine alfabetică.

Revision ID: ts_0003
Revises: ts_0002
"""

import sqlalchemy as sa
from alembic import op

revision = "ts_0003"
down_revision = "ts_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("persons", sa.Column("tab_number", sa.String(), nullable=True))
    op.execute(
        """
        UPDATE persons p SET tab_number = lpad(x.n::text, 5, '0')
        FROM (SELECT id, row_number() OVER (PARTITION BY organization_id ORDER BY full_name, id) AS n FROM persons) x
        WHERE x.id = p.id
        """
    )
    op.create_index("uq_persons_org_tab_number", "persons", ["organization_id", "tab_number"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_persons_org_tab_number", table_name="persons")
    op.drop_column("persons", "tab_number")
