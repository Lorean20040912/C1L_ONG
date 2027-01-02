"""Plata către persoană fizică fără proiect (SRL, ÎI): Dt 713 — Kt 544.

Revision ID: ent_0011
Revises: ent_0010
Create Date: 2026-12-21
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa

from alembic import op

revision = "ent_0011"
down_revision = "ent_0010"
branch_labels = None
depends_on = None

REASON = "Plata către persoană fizică fără proiect / grant (entități comerciale)"


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
            "credit_account, analytics, source_ref, valid_from, version, change_reason) "
            "VALUES (:id, NULL, 'individual_payment', 'expense', CAST(:cond AS jsonb), '713', '544', CAST('{}' AS jsonb), "
            "'Ordinul MF 119/2013; SNC „Cheltuieli”', :vf, 1, :why)"
        ),
        {"id": uuid.uuid4(), "cond": json.dumps({"funding": "general"}), "vf": date(2015, 1, 1), "why": REASON},
    )


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r"), {"r": REASON})
