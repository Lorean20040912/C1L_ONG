"""Situațiile financiare și rapoartele pe conturi apar doar în partidă dublă.

Revision ID: ent_0015
Revises: ent_0014
Create Date: 2026-12-21
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0015"
down_revision = "ent_0014"
branch_labels = None
depends_on = None

SCREENS = ["RSF2", "Bilanț", "Cont de profit și pierdere", "Cartea mare", "Jurnal-ordin", "Rulaje pe conturi", "Balanța pe conturi cu analitică"]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE features SET modules = jsonb_set(modules, '{screens}', "
            "(modules->'screens') || CAST(:add AS jsonb)) WHERE code = 'double_entry'"
        ),
        {"add": json.dumps(SCREENS)},
    )


def downgrade() -> None:
    conn = op.get_bind()
    for s in SCREENS:
        conn.execute(
            sa.text(
                "UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') - :s) "
                "WHERE code = 'double_entry'"
            ),
            {"s": s},
        )
