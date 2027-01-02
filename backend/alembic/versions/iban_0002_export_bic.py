"""Exportul FinComBank: BIC-ul băncii plătitorului (BIC_A) lângă BIC-ul beneficiarului (BIC_B), ambele din IBAN.

Revision ID: iban_0002
Revises: iban_0001
Create Date: 2026-12-10
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "iban_0002"
down_revision = "iban_0001"
branch_labels = None
depends_on = None

SQL_GET = "SELECT id, layout FROM bank_formats WHERE organization_id IS NULL AND bank_name='FinComBank' AND direction='export_payments'"
SQL_SET = "UPDATE bank_formats SET layout = CAST(:l AS jsonb) WHERE id = :id"


def _change(add: bool) -> None:
    bind = op.get_bind()
    for fid, layout in bind.execute(sa.text(SQL_GET)).all():
        fields = [f for f in layout.get("fields", []) if f.get("name") != "BIC_A"]
        if add:
            fields.insert(0, {"name": "BIC_A", "value": "payer_bic"})
        bind.execute(sa.text(SQL_SET), {"l": json.dumps({**layout, "fields": fields}), "id": fid})


def upgrade() -> None:
    _change(True)


def downgrade() -> None:
    _change(False)
