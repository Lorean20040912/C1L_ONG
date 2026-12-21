"""Rapoartele de salarii apar doar cu funcționalitatea Salarii pornită.

Revision ID: ent_0014
Revises: ent_0013
Create Date: 2026-12-21
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0014"
down_revision = "ent_0013"
branch_labels = None
depends_on = None

SCREENS = ["IRM19", "Stat de plată", "Fișa de salariu", "Contribuții CNAS / CNAM", "Declarația BASS (CNAS)", "Declarația CNAM", "M1 — raport trimestrial salariu", "M3 — raport statistic salariu"]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE features SET modules = jsonb_set(modules, '{screens}', "
            "(modules->'screens') || CAST(:add AS jsonb)) WHERE code = 'payroll'"
        ),
        {"add": json.dumps(SCREENS)},
    )


def downgrade() -> None:
    conn = op.get_bind()
    for s in SCREENS:
        conn.execute(
            sa.text(
                "UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') - :s) "
                "WHERE code = 'payroll'"
            ),
            {"s": s},
        )
