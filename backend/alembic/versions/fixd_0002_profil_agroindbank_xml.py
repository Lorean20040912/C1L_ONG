"""Profil standard de import pentru extrasul XML Agroindbank (`AGRN….MDL.xml`, rădăcina `<Extras>`).

Revision ID: fixd_0002
Revises: fixd_0001
Create Date: 2026-11-30
"""

import json
import uuid

import sqlalchemy as sa
from alembic import op

revision = "fixd_0002"
down_revision = "fixd_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO bank_formats (id, organization_id, bank_name, file_type, direction, encoding, layout, version) "
            "VALUES (:id, NULL, 'Agroindbank', 'xml', 'import_statement', 'utf-8', CAST(:layout AS jsonb), 1)"
        ),
        {"id": uuid.uuid4(), "layout": json.dumps({"parser": "agroindbank_xml"})},
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM bank_formats WHERE organization_id IS NULL AND bank_name = 'Agroindbank' "
        "AND direction = 'import_statement' AND file_type = 'xml' "
        "AND NOT EXISTS (SELECT 1 FROM bank_imports WHERE format_id = bank_formats.id)"
    )
