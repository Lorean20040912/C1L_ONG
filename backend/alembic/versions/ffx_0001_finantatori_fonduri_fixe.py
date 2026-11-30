"""Finanțatori, surse finanțate în valută, fonduri fixe cu fond de imobilizări.

- `funders` (nomenclatorul finanțatorilor), `ffx_documents` + `ffx_document_lines` (documentele lotului);
- `fixed_assets`: norma de amortizare, finanțatorul, contul investiției, marcajul `fund_managed`;
- reguli standard `ffx.*`; conturile se citesc din Setări (politica contabilă, `settings.acc_*`).

Revision ID: ffx_0001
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

revision = "ffx_0001"
down_revision = "cgb_0002"
branch_labels = None
depends_on = None

REASON = "ffx_0001 reguli contabil-șef (surse finanțate, fonduri fixe)"
REF = "OMF 119/2013; regulile contabilului-șef (ffx)"

# (tip document, operațiune, debit, credit)
RULES = [
    ("ffx.funding", "receipt_fx", "{ffx_bank_fx}", "{ffx_source}"),
    ("ffx.funding", "receipt_mdl", "{ffx_bank_mdl}", "{ffx_source}"),
    ("ffx.currency", "sale_main", "{ffx_bank_mdl}", "{ffx_bank_fx}"),
    ("ffx.currency", "sale_loss", "{ffx_source}", "{ffx_bank_fx}"),
    ("ffx.currency", "sale_gain", "{ffx_bank_mdl}", "{ffx_source}"),
    ("ffx.currency", "reval_up", "{ffx_bank_fx}", "{ffx_source}"),
    ("ffx.currency", "reval_down", "{ffx_source}", "{ffx_bank_fx}"),
    ("ffx.fixed_asset", "commissioning", "{ffx_fa_in_use}", "{ffx_fa_invest}"),
    ("ffx.fixed_asset", "fund_formation", "{ffx_source}", "{ffx_fund}"),
    ("ffx.fixed_asset", "amortization", "{ffx_fund}", "{ffx_depr}"),
    ("ffx.fixed_asset", "writeoff_depr", "{ffx_depr}", "{ffx_fa_in_use}"),
    ("ffx.fixed_asset", "writeoff_residual", "{ffx_fund}", "{ffx_fa_in_use}"),
]


def _uuid_col(name, fk=None, nullable=True):
    return sa.Column(name, pg.UUID, sa.ForeignKey(fk) if fk else None, nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "funders",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _uuid_col("organization_id", "organizations.id", nullable=False),
        sa.Column("code", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        _uuid_col("donor_id", "donors.id"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "code"),
    )
    op.create_table(
        "ffx_documents",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _uuid_col("organization_id", "organizations.id", nullable=False),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("doc_date", sa.Date, nullable=False),
        sa.Column("status", sa.String, server_default=sa.text("'posted'"), nullable=False),
        _uuid_col("funder_id", "funders.id"),
        _uuid_col("fixed_asset_id", "fixed_assets.id"),
        _uuid_col("bank_account_id", "bank_accounts.id"),
        _uuid_col("grant_id", "grants.id"),
        sa.Column("currency", sa.CHAR(3)),
        sa.Column("currency_amount", sa.Numeric(15, 2)),
        sa.Column("rate", sa.Numeric(12, 4)),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("received_amount", sa.Numeric(15, 2)),
        sa.Column("book_amount", sa.Numeric(15, 2)),
        sa.Column("source_account", sa.String),
        sa.Column("period_year", sa.Integer),
        sa.Column("period_month", sa.Integer),
        sa.Column("note", sa.Text),
        _uuid_col("created_by", "users.id"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_ffx_documents_org_kind", "ffx_documents", ["organization_id", "kind"])
    op.create_table(
        "ffx_document_lines",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _uuid_col("organization_id", "organizations.id", nullable=False),
        sa.Column("ffx_document_id", pg.UUID, sa.ForeignKey("ffx_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer, server_default=sa.text("0"), nullable=False),
        _uuid_col("fixed_asset_id", "fixed_assets.id"),
        _uuid_col("funder_id", "funders.id"),
        sa.Column("currency", sa.CHAR(3)),
        sa.Column("description", sa.String, nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
    )
    op.create_index("ix_ffx_document_lines_doc", "ffx_document_lines", ["ffx_document_id"])
    for table in ("funders", "ffx_documents", "ffx_document_lines"):
        for stmt in enable_rls_sql(table):
            op.execute(stmt)

    op.add_column("fixed_assets", sa.Column("depreciation_rate", sa.Numeric(7, 4)))
    op.add_column("fixed_assets", sa.Column("funder_id", pg.UUID, sa.ForeignKey("funders.id")))
    op.add_column("fixed_assets", sa.Column("invest_account_id", pg.UUID, sa.ForeignKey("accounts.id")))
    op.add_column("fixed_assets", sa.Column("fund_managed", sa.Boolean, server_default=sa.text("false")))

    bind = op.get_bind()
    insert = sa.text(
        "INSERT INTO posting_rules (id, document_type, operation, conditions, debit_account, credit_account, "
        "analytics, source_ref, valid_from, version, change_reason) VALUES (:id, :doc, :op, NULL, :debit, :credit, "
        "NULL, :source, :valid_from, 1, :reason)"
    )
    for doc, operation, debit, credit in RULES:
        bind.execute(
            insert,
            {"id": uuid.uuid4(), "doc": doc, "op": operation, "debit": debit, "credit": credit, "source": REF,
             "valid_from": date(2015, 1, 1), "reason": REASON},
        )  # fmt: skip


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r").bindparams(r=REASON))
    for col in ("fund_managed", "invest_account_id", "funder_id", "depreciation_rate"):
        op.drop_column("fixed_assets", col)
    for table in ("ffx_document_lines", "ffx_documents", "funders"):
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
    op.drop_table("ffx_document_lines")
    op.drop_table("ffx_documents")
    op.drop_table("funders")
