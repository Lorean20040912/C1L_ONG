"""Lotul L2 — achiziții și vânzări: fișa contrapartidei, conturi bancare, acorduri, setări, documente L2.

Revision ID: l2_0001
Revises: mrg_0011
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "l2_0001"
down_revision = "mrg_0011"
branch_labels = None
depends_on = None

TABLES = ["counterparty_bank_accounts", "counterparty_agreements", "l2_settings", "l2_documents", "l2_document_lines"]


def _id():
    return sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _org():
    return sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False)


def upgrade() -> None:
    op.add_column("counterparties", sa.Column("kind", sa.String, server_default=sa.text("'both'")))
    for name in ("director", "accountant", "phone", "email", "group_name"):
        op.add_column("counterparties", sa.Column(name, sa.String))
    op.add_column("counterparties", sa.Column("is_resident", sa.Boolean, server_default=sa.text("true")))
    op.add_column("counterparties", sa.Column("country", sa.String(2)))
    op.add_column("counterparties", sa.Column("notes", sa.Text))
    op.add_column("counterparties", sa.Column("is_active", sa.Boolean, server_default=sa.text("true")))

    op.create_table(
        "counterparty_bank_accounts", _id(), _org(),
        sa.Column("counterparty_id", pg.UUID, sa.ForeignKey("counterparties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("iban", sa.String(34), nullable=False),
        sa.Column("bank_name", sa.String), sa.Column("bank_code", sa.String),
        sa.Column("currency", sa.String(3), nullable=False, server_default=sa.text("'MDL'")),
        sa.Column("is_main", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
    )  # fmt: skip
    op.create_index("ix_cp_bank_accounts_cp", "counterparty_bank_accounts", ["counterparty_id"])
    op.create_table(
        "counterparty_agreements", _id(), _org(),
        sa.Column("counterparty_id", pg.UUID, sa.ForeignKey("counterparties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.String, nullable=False), sa.Column("name", sa.String),
        sa.Column("agreement_date", sa.Date), sa.Column("valid_until", sa.Date),
        sa.Column("kind", sa.String, nullable=False, server_default=sa.text("'supplier'")),
        sa.Column("currency", sa.String(3), nullable=False, server_default=sa.text("'MDL'")),
        sa.Column("conventional_units", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("uc_rate_basis", sa.String, nullable=False, server_default=sa.text("'payment_date'")),
        sa.Column("uc_reference_rate", sa.Numeric(12, 4)),
        sa.Column("vat_included", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")),
        sa.Column("accounts", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("is_default", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("notes", sa.Text),
        sa.CheckConstraint("kind in ('supplier','customer','commission_agent','commission_principal','other')",
                           name="ck_cp_agreements_kind"),
        sa.CheckConstraint("uc_rate_basis in ('payment_date','document_date')", name="ck_cp_agreements_uc_basis"),
    )  # fmt: skip
    op.create_index("ix_cp_agreements_cp", "counterparty_agreements", ["counterparty_id"])
    op.create_table(
        "l2_settings", _id(), _org(),
        sa.Column("settlement_accounts", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.UniqueConstraint("organization_id"),
    )  # fmt: skip
    op.create_table(
        "l2_documents", _id(), _org(),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("agreement_id", pg.UUID, sa.ForeignKey("counterparty_agreements.id")),
        sa.Column("related_document_id", pg.UUID, sa.ForeignKey("documents.id")),
        sa.Column("exchange_rate", sa.Numeric(12, 4)),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'draft'")),
        sa.Column("payload", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("notes", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )  # fmt: skip
    op.create_index("ix_l2_documents_org_kind", "l2_documents", ["organization_id", "kind"])
    op.create_table(
        "l2_document_lines", _id(), _org(),
        sa.Column("l2_document_id", pg.UUID, sa.ForeignKey("l2_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("description", sa.String, nullable=False),
        sa.Column("unit", sa.String), sa.Column("quantity", sa.Numeric(12, 3)), sa.Column("unit_price", sa.Numeric(15, 4)),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("vat_rate", sa.Numeric(5, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("vat_deductible", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("counterparty_id", pg.UUID, sa.ForeignKey("counterparties.id")),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")),
        sa.Column("budget_line_id", pg.UUID, sa.ForeignKey("budget_lines.id")),
        sa.Column("cost_item_id", pg.UUID, sa.ForeignKey("cost_items.id")),
        sa.Column("revenue_type", sa.String),
        sa.Column("extra", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )  # fmt: skip
    op.create_index("ix_l2_document_lines_doc", "l2_document_lines", ["l2_document_id"])
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
        op.drop_table(table)
    for name in ("kind", "director", "accountant", "phone", "email", "group_name", "is_resident", "country", "notes", "is_active"):
        op.drop_column("counterparties", name)
