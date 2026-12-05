"""Stocuri pe material (intrare / casare), reguli 21x ↔ 535 ↔ 616 și setările verificărilor contabile.

Revision ID: svf_0001
Revises: cgb_0002
Create Date: 2026-11-30
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "svf_0001"
down_revision = "cgb_0002"
branch_labels = None
depends_on = None

REASON = "Stocuri pe material: intrare neutilizată (535) și casare (716/616) — regulile contabilului-șef"
GRANT = {"required": ["grant"], "activity_type": "special_purpose"}
DROP = {**GRANT, "budget_line": "drop"}
RULES = [
    # (tip document, operațiune, condiții, Dt, Kt, analitică)
    ("stock_intake", "purchase", None, "211", "521", {}),
    ("stock_intake", "deferred_income", None, "537", "535", GRANT),
    ("stock_writeoff", "expense", None, "716", "211", DROP),
    ("stock_writeoff", "income_recognition", None, "537", "616", DROP),
    ("stock_writeoff", "income_recognition", {"income_from": "deferred"}, "535", "616", DROP),
]
TABLES = ("stock_items", "stock_docs", "stock_doc_lines", "verification_settings")


def upgrade() -> None:
    op.create_table(
        "stock_items",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False, server_default=sa.text("'buc'")),
        sa.Column("account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "code", name="uq_stock_items_org_code"),
    )
    op.create_table(
        "stock_docs",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")),
        sa.Column("invoice_document_id", pg.UUID, sa.ForeignKey("documents.id")),
        sa.Column("unused_in_month", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("note", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('intake','writeoff')", name="ck_stock_docs_kind"),
    )
    op.create_index("ix_stock_docs_org_kind", "stock_docs", ["organization_id", "kind"])
    op.create_table(
        "stock_doc_lines",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column(
            "stock_doc_id", pg.UUID, sa.ForeignKey("stock_docs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("stock_item_id", pg.UUID, sa.ForeignKey("stock_items.id"), nullable=False),
        sa.Column("account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("quantity", sa.Numeric(15, 3)),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        # intrare: partea rămasă neutilizată în luna procurării (trece pe 535);
        # casare: partea acoperită din 535 (calculată la înregistrare)
        sa.Column("deferred_amount", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("amount > 0", name="ck_stock_doc_lines_amount"),
        sa.CheckConstraint("deferred_amount >= 0 AND deferred_amount <= amount", name="ck_stock_doc_lines_deferred"),
    )
    op.create_index("ix_stock_doc_lines_doc", "stock_doc_lines", ["stock_doc_id"])
    op.create_index("ix_stock_doc_lines_item", "stock_doc_lines", ["stock_item_id"])
    op.create_table(
        "verification_settings",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False, unique=True),
        sa.Column("fixed_asset_threshold", sa.Numeric(15, 2), nullable=False, server_default=sa.text("12000")),
        sa.Column("stale_receivable_days", sa.Integer(), nullable=False, server_default=sa.text("90")),
        sa.Column("stale_stock_days", sa.Integer(), nullable=False, server_default=sa.text("90")),
        sa.Column("tolerance", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0.01")),
        sa.Column("accounts", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)
    conn = op.get_bind()
    for doc_type, operation, cond, dt, kt, analytics in RULES:
        conn.execute(
            sa.text(
                "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
                "credit_account, analytics, source_ref, valid_from, version, change_reason) "
                "VALUES (:id, NULL, :dt, :op, CAST(:cond AS jsonb), :d, :k, CAST(:an AS jsonb), "
                "'ART sit.2; contabil-șef', :vf, 1, :why)"
            ),
            {
                "id": uuid.uuid4(), "dt": doc_type, "op": operation, "cond": json.dumps(cond) if cond else None,
                "d": dt, "k": kt, "an": json.dumps(analytics), "vf": date(2015, 1, 1), "why": REASON,
            },
        )  # fmt: skip


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r").bindparams(r=REASON)
    )
    for table in reversed(TABLES):
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
        op.drop_table(table)
