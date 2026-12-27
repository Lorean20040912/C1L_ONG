"""Ecranele de ONG care apar și în alte secțiuni (Raportare la finanțator, bugetul din Excel, finanțarea primită,
liniile bugetare, închiderea 537 etc.) se arată doar organizațiilor cu funcționalitatea „Granturi” (ONG).

Revision ID: ent_0029
Revises: pers_0001
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0029"
down_revision = "pers_0001"
branch_labels = None
depends_on = None

SCREENS = ["Raportare la finanțator", "Încarcă bugetul din Excel", "Finanțare primită", "Intrare de finanțare",
           "Plăți pe proiect", "Distribuirea cheltuielilor pe proiecte", "Fișa pe proiecte", "Închiderea contului 537",
           "Donatori", "Cursul liniei bugetare", "Linii bugetare pe salarii"]  # fmt: skip


def upgrade() -> None:
    conn = op.get_bind()
    for s in SCREENS:
        conn.execute(
            sa.text(
                "UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') || CAST(:add AS jsonb)) "
                "WHERE code = 'ngo_grants' AND NOT (modules->'screens') ? :s"
            ),
            {"add": json.dumps([s]), "s": s},
        )


def downgrade() -> None:
    conn = op.get_bind()
    for s in SCREENS:
        conn.execute(
            sa.text("UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') - :s) WHERE code = 'ngo_grants'"),
            {"s": s},
        )
