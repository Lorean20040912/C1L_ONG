"""Reevaluarea surselor în valută pe termen lung (425.x) pe finanțator și pașii ONG ai închiderii lunii.

Reguli noi `ffx.currency`: `reval_up_425` (Dt 537 — Kt 425) și `reval_down_425` (Dt 425 — Kt 537); contul 425.x
exact vine din rândul reevaluat. Pașii ONG ai asistentului de închidere nu cer tabele noi (documentele
distribuirii, reevaluării și închiderii 537 își au deja tabelele).

Revision ID: nk2_0001
Revises: mrg_0012
Create Date: 2026-12-03
"""

import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op

revision = "nk2_0001"
down_revision = "mrg_0012"
branch_labels = None
depends_on = None

REASON = "nk2_0001 reevaluarea surselor în valută 425.x pe finanțator"
RULES = [
    ("ffx.currency", "reval_up_425", "537", "425"),
    ("ffx.currency", "reval_down_425", "425", "537"),
]


def upgrade() -> None:
    conn = op.get_bind()
    for doc_type, operation, dt, kt in RULES:
        conn.execute(
            sa.text(
                "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
                "credit_account, analytics, source_ref, valid_from, version, change_reason) "
                "VALUES (:id, NULL, :dt, :op, NULL, :d, :k, NULL, "
                "'NKO instrucțiunea 1C (reevaluare 243, 425.2)', :vf, 1, :why)"
            ),
            {"id": uuid.uuid4(), "dt": doc_type, "op": operation, "d": dt, "k": kt, "vf": date(2015, 1, 1), "why": REASON},
        )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r").bindparams(r=REASON)
    )
