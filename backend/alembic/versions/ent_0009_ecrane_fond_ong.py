"""Ecranele fondului de imobilizări (Dt 537 — Kt 341) apar doar la ONG: SRL / ÎI / GȚ folosesc „Punere în funcțiune”.

Revision ID: ent_0009
Revises: ent_0008
Create Date: 2026-12-21
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0009"
down_revision = "ent_0008"
branch_labels = None
depends_on = None

SCREENS = ["Act de dare în exploatare", "Formare fond de imobilizări", "Amortizarea pe granturi", "Cifre de control",
           "Finanțatori"]  # fmt: skip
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
