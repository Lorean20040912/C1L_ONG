"""Lotul L5: parametri contabilizare salarii, cadre, absențe, popriri, proiect salarial, borderouri, salariu în valută.

Revision ID: l5_0001
Revises: mrg_0012
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "l5_0001"
down_revision = "mrg_0012"
branch_labels = None
depends_on = None

RLS_TABLES = (
    "l5_accounting_params", "l5_hr_orders", "l5_absences", "l5_garnishments",
    "l5_salary_projects", "l5_person_accounts", "l5_pay_sheets",
)


def _id():
    return sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _fk(name, target, nullable=True, **kw):
    return sa.Column(name, pg.UUID, sa.ForeignKey(target, **kw), nullable=nullable)


def _org():
    return _fk("organization_id", "organizations.id", False)


def _n(name, p=15, s=2, default=None, nullable=True):
    return sa.Column(name, sa.Numeric(p, s), nullable=nullable, server_default=sa.text(default) if default else None)


def upgrade() -> None:
    op.add_column("contracts", sa.Column("salary_currency", sa.String(3)))
    op.add_column("contracts", sa.Column("salary_currency_amount", sa.Numeric(15, 2)))
    op.add_column("contracts", sa.Column("position", sa.String))

    op.create_table(
        "l5_accounting_params", _id(), _org(),
        sa.Column("scope", sa.String, nullable=False), sa.Column("ref_key", sa.String, nullable=False, server_default=sa.text("''")),
        sa.Column("valid_from", sa.Date, nullable=False), sa.Column("expense_account", sa.String, nullable=False),
        sa.Column("method", sa.String, nullable=False, server_default=sa.text("'accrual'")),
        _fk("cost_item_id", "cost_items.id"), _fk("budget_line_id", "budget_lines.id"), sa.Column("note", sa.String),
        sa.UniqueConstraint("organization_id", "scope", "ref_key", "valid_from", name="uq_l5_acc_param"),
    )
    op.create_table(
        "l5_hr_orders", _id(), _org(),
        sa.Column("kind", sa.String, nullable=False), sa.Column("number", sa.String), sa.Column("order_date", sa.Date, nullable=False),
        _fk("person_id", "persons.id", False), _fk("contract_id", "contracts.id"), _fk("new_contract_id", "contracts.id"),
        _fk("department_id", "departments.id"), sa.Column("position", sa.String), _n("gross_amount"),
        sa.Column("cumul_kind", sa.String), sa.Column("reason", sa.String), _n("unused_leave_days", 6, 2), _n("leave_compensation"),
        _fk("created_by", "users.id"), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_table(
        "l5_absences", _id(), _org(),
        sa.Column("kind", sa.String, nullable=False), sa.Column("number", sa.String), _fk("contract_id", "contracts.id", False),
        sa.Column("start_date", sa.Date, nullable=False), sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("calendar_days", sa.Integer, nullable=False, server_default=sa.text("0")),
        _n("base_total"), _n("base_days", 8, 2), _n("avg_daily", 15, 4), _n("percent", 5, 2),
        _n("amount", default="0", nullable=False), _n("employer_amount", default="0", nullable=False), _n("cnas_amount", default="0", nullable=False),
        sa.Column("details", pg.JSONB), sa.Column("note", sa.String),
        _fk("created_by", "users.id"), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_table(
        "l5_absence_months", _id(), _fk("absence_id", "l5_absences.id", False, ondelete="CASCADE"),
        _fk("contract_id", "contracts.id", False), sa.Column("year", sa.Integer, nullable=False), sa.Column("month", sa.Integer, nullable=False),
        sa.Column("working_days", sa.Integer, nullable=False, server_default=sa.text("0")),
        _n("extra_gross", default="0", nullable=False), _n("cnas_benefit", default="0", nullable=False),
        sa.UniqueConstraint("absence_id", "year", "month", name="uq_l5_absence_month"),
    )
    op.create_table(
        "l5_garnishments", _id(), _org(), _fk("person_id", "persons.id", False),
        sa.Column("number", sa.String), sa.Column("issuer", sa.String), sa.Column("kind", sa.String, nullable=False, server_default=sa.text("'debt'")),
        sa.Column("method", sa.String, nullable=False), _n("value", nullable=False), _n("max_percent", 5, 2, default="50", nullable=False),
        _n("total_limit"), _n("withheld", default="0", nullable=False),
        sa.Column("valid_from", sa.Date, nullable=False), sa.Column("valid_to", sa.Date),
        sa.Column("beneficiary_name", sa.String), sa.Column("beneficiary_iban", sa.String),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
    )
    op.create_table(
        "l5_salary_projects", _id(), _org(), sa.Column("name", sa.String, nullable=False),
        _fk("bank_account_id", "bank_accounts.id", False), sa.Column("agreement_number", sa.String), sa.Column("agreement_date", sa.Date),
        _n("commission_percent", 5, 2), sa.Column("file_format", sa.String, nullable=False, server_default=sa.text("'csv'")),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "name", name="uq_l5_salary_project"),
    )
    op.create_table(
        "l5_person_accounts", _id(), _org(), _fk("project_id", "l5_salary_projects.id", False, ondelete="CASCADE"),
        _fk("person_id", "persons.id", False), sa.Column("iban", sa.String, nullable=False), sa.Column("card_number", sa.String),
        sa.Column("opened_on", sa.Date), sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("project_id", "person_id", name="uq_l5_person_account"),
    )
    op.create_table(
        "l5_pay_sheets", _id(), _org(), sa.Column("kind", sa.String, nullable=False),
        sa.Column("year", sa.Integer, nullable=False), sa.Column("month", sa.Integer, nullable=False),
        sa.Column("number", sa.String), sa.Column("sheet_date", sa.Date, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'draft'")),
        _fk("project_id", "l5_salary_projects.id"), _fk("bank_account_id", "bank_accounts.id"), _fk("department_id", "departments.id"),
        _n("total", default="0", nullable=False), sa.Column("note", sa.String),
        _fk("created_by", "users.id"), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_table(
        "l5_pay_sheet_lines", _id(), _fk("sheet_id", "l5_pay_sheets.id", False, ondelete="CASCADE"), _fk("person_id", "persons.id", False),
        _n("net", nullable=False), _n("garnishment", default="0", nullable=False), _fk("garnishment_id", "l5_garnishments.id"),
        _n("amount", nullable=False), sa.Column("status", sa.String, nullable=False, server_default=sa.text("'pending'")),
        sa.Column("iban", sa.String), sa.Column("paid_date", sa.Date), _fk("payment_document_id", "documents.id"),
    )
    for table in RLS_TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in RLS_TABLES:
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
    for t in ("l5_pay_sheet_lines", "l5_pay_sheets", "l5_person_accounts", "l5_salary_projects", "l5_garnishments",
              "l5_absence_months", "l5_absences", "l5_hr_orders", "l5_accounting_params"):
        op.drop_table(t)
    for c in ("position", "salary_currency_amount", "salary_currency"):
        op.drop_column("contracts", c)
