"""ÎI și GȚ: articolele de mișcare implicite „Aporturi ale fondatorilor” / „Dividende plătite” devin aportul și sumele
retrase de titular (membrii GȚ); „Extras pe subconto” e raport de partidă dublă (se ascunde la partida simplă).

Revision ID: ent_0032
Revises: ent_0031
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "ent_0032"
down_revision = "ent_0031"
branch_labels = None
depends_on = None

_MAP = [
    ("003", "Aporturi ale fondatorilor în capital", "Aportul titularului (membrilor GȚ)"),
    ("104", "Dividende plătite", "Sume retrase de titular (membrii GȚ)"),
]
SCREEN = "Extras pe subconto"


def upgrade() -> None:
    conn = op.get_bind()
    for code, old, new in _MAP:
        conn.execute(
            sa.text(
                "UPDATE cash_flow_items i SET name = :new FROM organizations o WHERE o.id = i.organization_id "
                "AND o.entity_type::text IN ('ii', 'gt') AND i.code = :code AND i.name = :old"
            ),
            {"code": code, "old": old, "new": new},
        )
    conn.execute(
        sa.text(
            "UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') || CAST(:add AS jsonb)) "
            "WHERE code = 'double_entry' AND NOT (modules->'screens') ? :s"
        ),
        {"add": json.dumps([SCREEN]), "s": SCREEN},
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE features SET modules = jsonb_set(modules, '{screens}', (modules->'screens') - :s) "
            "WHERE code = 'double_entry'"
        ),
        {"s": SCREEN},
    )
