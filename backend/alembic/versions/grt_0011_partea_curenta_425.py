"""Regula pasului „Partea curentă a finanțărilor pe termen lung” (decembrie): Dt 425 — Kt 537.

Revision ID: grt_0011
Revises: grt_0010
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op

revision = "grt_0011"
down_revision = "grt_0010"
branch_labels = None
depends_on = None

REASON = "Închiderea anului: partea de recunoscut în următoarele 12 luni trece din 425 în 537"


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO posting_rules (id, document_type, operation, conditions, debit_account, credit_account, "
            "analytics, source_ref, valid_from, version, change_reason) VALUES "
            "(:id, 'month_close.year_end', 'long_term_current', NULL, '425', '537', CAST(:analytics AS jsonb), "
            "'SNC Prezentarea situațiilor financiare: datorii curente (în 12 luni)', :valid_from, 1, :reason)"
        ).bindparams(
            id=uuid.uuid4(),
            analytics=json.dumps({"required": ["grant"], "budget_line": "drop"}),
            valid_from=date(2015, 1, 1),
            reason=REASON,
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r").bindparams(r=REASON))
