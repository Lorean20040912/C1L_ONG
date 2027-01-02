"""Articolele de mișcare implicite ale ONG create la entitățile comerciale (SRL, ÎI, GȚ) se redenumesc în cele
comerciale (doar cele cu denumirea implicită neschimbată, pe același cod).

Revision ID: ent_0031
Revises: ent_0030
"""

import sqlalchemy as sa

from alembic import op

revision = "ent_0031"
down_revision = "ent_0030"
branch_labels = None
depends_on = None

# cod, denumirea ONG implicită -> denumirea, secțiunea comercială
_MAP = [
    ("001", "Încasări din granturi și surse țintă (finanțatori)", "Încasări de la clienți (vânzări)", "operating"),
    ("002", "Cotizații de membru", "Avansuri primite de la clienți", "operating"),
    ("003", "Donații și sponsorizări", "Aporturi ale fondatorilor în capital", "financing"),
    ("004", "Încasări din activitatea economică", "Încasări din vânzarea activelor imobilizate", "investing"),
    ("104", "Cheltuieli din surse țintă (proiecte)", "Dividende plătite", "financing"),
]


def upgrade() -> None:
    conn = op.get_bind()
    for code, old, new, section in _MAP:
        conn.execute(
            sa.text(
                "UPDATE cash_flow_items i SET name = :new, section = :section, is_target = false "
                "FROM organizations o WHERE o.id = i.organization_id AND o.entity_type::text NOT LIKE 'ngo%' "
                "AND i.code = :code AND i.name = :old"
            ),
            {"code": code, "old": old, "new": new, "section": section},
        )


def downgrade() -> None:
    pass
