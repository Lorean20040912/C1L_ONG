"""Rapoartele pe granturi / donatori apar doar la ONG.

Revision ID: ent_0010
Revises: ent_0009
Create Date: 2026-12-21
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0010"
down_revision = "ent_0009"
branch_labels = None
depends_on = None

SCREENS = ["Pachet pentru donator", "Achiziții pe granturi", "Salarii pe proiecte și linii"]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE features SET modules = jsonb_set(modules, '{screens}', "
            "(modules->'screens') || CAST(:add AS jsonb)) WHERE code = 'ngo_grants'"
        ),
        {"add": json.dumps(SCREENS)},
    )


def downgrade() -> None:
    conn = op.get_bind()
    for s in SCREENS:
        conn.execute(
            sa.text(
                "UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') - :s) "
                "WHERE code = 'ngo_grants'"
            ),
            {"s": s},
        )
