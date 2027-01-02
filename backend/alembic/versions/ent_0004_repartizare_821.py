"""Repartizarea automată a costurilor indirecte de producție pe comenzi: regula actului de depozit `overhead`
(Dt 811 „Activități de bază”, pe comanda — Kt 821 „Costuri indirecte de producție”, al secției).

Revision ID: ent_0004
Revises: ent_0003
Create Date: 2026-12-20
"""

import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op

revision = "ent_0004"
down_revision = "ent_0003"
branch_labels = None
depends_on = None

WHY = "Repartizarea costurilor indirecte de producție pe comenzi (după salariile directe, costurile directe sau o bază dată)"


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
            "credit_account, analytics, source_ref, valid_from, version, change_reason) "
            "VALUES (:id, NULL, 'dep_doc', 'overhead_alloc', NULL, '811', '821', CAST('{}' AS jsonb), "
            "'OMF 119/2013; SNC „Stocuri” (repartizarea costurilor indirecte de producție)', :vf, 1, :why)"
        ),
        {"id": uuid.uuid4(), "vf": date(2015, 1, 1), "why": WHY},
    )


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :w"), {"w": WHY})
