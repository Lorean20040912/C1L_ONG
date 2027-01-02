"""Actele de stoc pe proiecte (616/716, 535) și distribuirea din granturi apar doar la ONG.

Revision ID: ent_0012
Revises: ent_0011
Create Date: 2026-12-21
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0012"
down_revision = "ent_0011"
branch_labels = None
depends_on = None

SCREENS = ["Acte de stoc (intrare / casare)", "Distribuirea stocurilor"]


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
