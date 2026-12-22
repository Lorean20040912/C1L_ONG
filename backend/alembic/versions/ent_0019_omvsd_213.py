"""Regula lipsă: OMVSD primite și nedate încă în exploatare se înregistrează pe 213 (nu pe 211, materiale).

Revision ID: ent_0019
Revises: ent_0018
Create Date: 2026-12-22
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op

revision = "ent_0019"
down_revision = "ent_0018"
branch_labels = None
depends_on = None

REASON = "ent_0019: OMVSD la intrare pe 213 (SNC „Stocuri”)"


def upgrade() -> None:
    conn = op.get_bind()
    # analitica (subconto) ca la regula de bază a intrării de stocuri (Dt 211 / Kt 521)
    analytics = conn.execute(
        sa.text(
            "SELECT analytics FROM posting_rules WHERE organization_id IS NULL AND release_id IS NULL AND document_type = 'invoice' "
            "AND operation = 'stock_receipt' AND conditions IS NULL LIMIT 1"
        )
    ).scalar()
    conn.execute(
        sa.text(
            "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, credit_account, "
            "analytics, source_ref, valid_from, version, change_reason) VALUES (:id, NULL, 'invoice', 'stock_receipt', "
            "CAST(:cond AS jsonb), '213', '521', CAST(:an AS jsonb), 'Ordinul MF 119/2013 (cont 213); SNC „Stocuri”', :vf, 1, :why)"
        ),
        {"id": uuid.uuid4(), "cond": json.dumps({"line_kind": "low_value_item"}), "an": json.dumps(analytics or {}),
         "vf": date(2015, 1, 1), "why": REASON},
    )  # fmt: skip


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r"), {"r": REASON})
