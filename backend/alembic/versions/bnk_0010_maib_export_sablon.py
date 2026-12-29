"""Exportul ordinelor MAIB după șablonul băncii (Import plăți → „Descarcă șablon” → dbf): 23 de coloane, primul rând
gol, destinația pe DE1–DE4, plățile la buget în formatul trezoreriei. Profilul vechi (17 coloane) era respins cu
„Numarul coloanelor este incorect”.

Revision ID: bnk_0010
Revises: ent_0034
Create Date: 2026-12-29
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "bnk_0010"
down_revision = "ent_0034"
branch_labels = None
depends_on = None

SQL_GET = "SELECT id, layout FROM bank_formats WHERE organization_id IS NULL AND bank_name='MAIB' AND direction='export_payments'"
SQL_SET = "UPDATE bank_formats SET layout = CAST(:l AS jsonb) WHERE id = :id"

NEW = {
    "exporter": "dbf", "blank_row_first": True, "treasury_format": True, "purpose_length": 240,
    "fields": [
        {"name": "DATA", "type": "C", "length": 8, "value": "date", "format": "%Y%m%d"},
        {"name": "NDOC", "type": "C", "length": 12, "value": "doc_number"},
        {"name": "CCL", "type": "C", "length": 24, "value": "payer_iban"},
        {"name": "CCOR", "type": "C", "length": 24, "value": "beneficiary_iban"},
        {"name": "CCORT", "type": "C", "length": 15, "value": "const:"},
        {"name": "CFC", "type": "C", "length": 18, "value": "payer_idno"},
        {"name": "CFCCOR", "type": "C", "length": 18, "value": "beneficiary_idno"},
        {"name": "CBC", "type": "N", "length": 3, "decimals": 0, "value": "const:0"},
        {"name": "DENC", "type": "C", "length": 55, "value": "beneficiary_name", "prefix": "(R) "},
        {"name": "CCLF", "type": "C", "length": 24, "value": "const:"},
        {"name": "CFCF", "type": "C", "length": 18, "value": "const:"},
        {"name": "DENCF", "type": "C", "length": 55, "value": "const:"},
        {"name": "P102", "type": "C", "length": 18, "value": "treasury_base"},
        {"name": "M102", "type": "C", "length": 18, "value": "treasury_zero"},
        {"name": "A102", "type": "C", "length": 18, "value": "treasury_zero"},
        {"name": "SUMN", "type": "N", "length": 15, "decimals": 2, "value": "amount"},
        {"name": "TD", "type": "N", "length": 2, "decimals": 0, "value": "const:1"},
        {"name": "DE1", "type": "C", "length": 57, "value": "purpose", "line": 0, "line_length": 57},
        {"name": "DE2", "type": "C", "length": 57, "value": "purpose", "line": 1, "line_length": 57},
        {"name": "DE3", "type": "C", "length": 96, "value": "purpose", "line": 2, "line_length": 57},
        {"name": "DE4", "type": "C", "length": 210, "value": "purpose", "line": 3, "line_length": 57, "rest": True},
        {"name": "BIC", "type": "C", "length": 25, "value": "bank_code"},
        {"name": "URGENT", "type": "C", "length": 1, "value": "urgent"},
    ],
}  # fmt: skip


def upgrade() -> None:
    bind = op.get_bind()
    for fid, layout in bind.execute(sa.text(SQL_GET)).all():
        bind.execute(sa.text(SQL_SET), {"l": json.dumps({**NEW, "previous": layout}), "id": fid})


def downgrade() -> None:
    bind = op.get_bind()
    for fid, layout in bind.execute(sa.text(SQL_GET)).all():
        if layout.get("previous"):
            bind.execute(sa.text(SQL_SET), {"l": json.dumps(layout["previous"]), "id": fid})
