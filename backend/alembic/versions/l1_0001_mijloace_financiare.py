"""L1 — mijloace financiare: valute, articole de mișcare, documente bănești, registratoare fiscale; câmpuri noi în treasury_docs.

Revision ID: l1_0001
Revises: mrg_0011
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "l1_0001"
down_revision = "mrg_0011"
branch_labels = None
depends_on = None

KINDS_OLD = "('bank_receipt','bank_payment','cash_receipt','cash_payment','advance_report','service_act')"
KINDS_NEW = "('bank_receipt','bank_payment','cash_receipt','cash_payment','advance_report','service_act','bank_transfer')"
TABLES = ("currencies", "cash_flow_items", "money_doc_types", "money_doc_movements", "fiscal_registers", "fiscal_reports")


def _id():
    return sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _org():
    return sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "currencies", _id(), _org(),
        sa.Column("code", sa.CHAR(3), nullable=False),
        sa.Column("numeric_code", sa.String(3)),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(8)),
        sa.Column("nominal", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("is_main", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "code", name="uq_currencies_org_code"),
    )
    op.create_table(
        "cash_flow_items", _id(), _org(),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("direction", sa.String(), nullable=False, server_default=sa.text("'both'")),
        sa.Column("section", sa.String(), nullable=False, server_default=sa.text("'operating'")),
        sa.Column("is_target", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "code", name="uq_cash_flow_items_org_code"),
    )
    op.create_table(
        "money_doc_types", _id(), _org(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("unit_value", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "name", name="uq_money_doc_types_org_name"),
    )
    op.create_table(
        "money_doc_movements", _id(), _org(),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("type_id", pg.UUID, sa.ForeignKey("money_doc_types.id"), nullable=False),
        sa.Column("movement", sa.String(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_value", sa.Numeric(15, 2), nullable=False),
        sa.Column("series", sa.String()),
        sa.Column("person_id", pg.UUID, sa.ForeignKey("persons.id")),
        sa.Column("counter_account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")),
        sa.Column("note", sa.String()),
    )
    op.create_table(
        "fiscal_registers", _id(), _org(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("serial_no", sa.String(), nullable=False),
        sa.Column("location", sa.String()),
        sa.Column("revenue_account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("bank_account_id", pg.UUID, sa.ForeignKey("bank_accounts.id")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "serial_no", name="uq_fiscal_registers_org_serial"),
    )
    op.create_table(
        "fiscal_reports", _id(), _org(),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("register_id", pg.UUID, sa.ForeignKey("fiscal_registers.id"), nullable=False),
        sa.Column("report_no", sa.String()),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("cash_amount", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("card_amount", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("revenue_account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")),
        sa.Column("note", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.add_column("treasury_docs", sa.Column("cash_flow_item_id", pg.UUID, sa.ForeignKey("cash_flow_items.id")))
    op.add_column("treasury_docs", sa.Column("bank_account_to_id", pg.UUID, sa.ForeignKey("bank_accounts.id")))
    op.add_column("treasury_docs", sa.Column("amount_to", sa.Numeric(15, 2)))
    op.add_column("treasury_docs", sa.Column("exchange_rate_to", sa.Numeric(12, 4)))
    op.add_column("treasury_docs", sa.Column("payee_name", sa.String()))
    op.add_column("treasury_docs", sa.Column("payee_id_doc", sa.String()))
    op.drop_constraint("ck_treasury_docs_kind", "treasury_docs", type_="check")
    op.create_check_constraint("ck_treasury_docs_kind", "treasury_docs", "kind in " + KINDS_NEW)
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    op.execute("DELETE FROM treasury_docs WHERE kind = 'bank_transfer'")
    op.drop_constraint("ck_treasury_docs_kind", "treasury_docs", type_="check")
    op.create_check_constraint("ck_treasury_docs_kind", "treasury_docs", "kind in " + KINDS_OLD)
    for table in TABLES:
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
    for col in ("payee_id_doc", "payee_name", "exchange_rate_to", "amount_to", "bank_account_to_id", "cash_flow_item_id"):
        op.drop_column("treasury_docs", col)
    for table in reversed(TABLES):
        op.drop_table(table)
