"""Salariile organizațiilor care nu sunt ONG (SRL, SA, ÎI...): contractul fără finanțare pe granturi este
cheltuiala activității proprii — Dt 713 „Cheltuieli generale și administrative” Kt 531 (salariul) și Kt 533
(contribuția CNAS). Contul de cheltuieli se poate schimba din parametrii de contabilizare a salariilor.

Revision ID: sal_0004
Revises: ts_0003
Create Date: 2026-12-10
"""

import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "sal_0004"
down_revision = "ts_0003"
branch_labels = None
depends_on = None

COMMERCIAL = {"funding": "commercial"}
RULES = [
    ("payroll", "salary_expense", "713", "531"),
    ("payroll", "employer_contribution", "713", "533"),
]

posting_rules = sa.table(
    "posting_rules",
    sa.column("id", sa.UUID),
    sa.column("organization_id", sa.UUID),
    sa.column("document_type", sa.String),
    sa.column("operation", sa.String),
    sa.column("conditions", postgresql.JSONB),
    sa.column("debit_account", sa.String),
    sa.column("credit_account", sa.String),
    sa.column("analytics", postgresql.JSONB),
    sa.column("source_ref", sa.String),
    sa.column("valid_from", sa.Date),
    sa.column("version", sa.Integer),
    sa.column("change_reason", sa.Text),
)


def upgrade() -> None:
    op.bulk_insert(
        posting_rules,
        [
            {"id": uuid.uuid4(), "organization_id": None, "document_type": dt, "operation": opn, "conditions": COMMERCIAL,
             "debit_account": d, "credit_account": k, "analytics": {}, "source_ref": "SNC; activitatea proprie (fără granturi)",
             "valid_from": date(2015, 1, 1), "version": 1, "change_reason": "Salariile organizațiilor care nu sunt ONG"}
            for dt, opn, d, k in RULES
        ],  # fmt: skip
    )


def downgrade() -> None:
    op.execute("DELETE FROM posting_rules WHERE organization_id IS NULL AND document_type = 'payroll' AND conditions = '{\"funding\": \"commercial\"}'::jsonb")
