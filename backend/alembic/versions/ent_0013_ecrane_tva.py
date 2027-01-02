"""Ecranele TVA apar doar la plătitorii de TVA.

Revision ID: ent_0013
Revises: ent_0012
Create Date: 2026-12-21
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0013"
down_revision = "ent_0012"
branch_labels = None
depends_on = None

SCREENS = ["TVA12", "Decont TVA", "Contabilizarea fiscală TVA", "TVA pe avans primit", "TVA pe avans acordat", "Cartea de achiziții", "Cartea de vânzări"]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE features SET modules = jsonb_set(modules, '{screens}', "
            "(modules->'screens') || CAST(:add AS jsonb)) WHERE code = 'vat'"
        ),
        {"add": json.dumps(SCREENS)},
    )


def downgrade() -> None:
    conn = op.get_bind()
    for s in SCREENS:
        conn.execute(
            sa.text(
                "UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') - :s) "
                "WHERE code = 'vat'"
            ),
            {"s": s},
        )
