"""Modelul ONG (instrucțiunea 1C NKO): cursul liniei bugetare, linii pe salarii, calcul surse țintă,
distribuirea cheltuielilor pe proiecte, închiderea contului 537, variante de raport, plăți pe proiect.

Revision ID: nko_0001
Revises: mrg_0011
Create Date: 2026-11-30
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "nko_0001"
down_revision = "mrg_0011"
branch_labels = None
depends_on = None

REASON = "NKO: calcul surse țintă, distribuirea cheltuielilor pe proiecte și închiderea contului 537"
GRANT = {"required": ["grant"], "activity_type": "special_purpose"}
RULES = [
    # (tip document, operațiune, condiții, Dt, Kt, analitică)
    ("nko.funding_accrual", "accrual", {"currency_kind": "mdl"}, "234.4", "425", {"required": ["grant"]}),
    ("nko.funding_accrual", "accrual", {"currency_kind": "fx"}, "{nko_debt_fx}", "425", {"required": ["grant"]}),
    ("nko.cost_distribution", "distribution", None, "716", "{nko_pool}", {**GRANT, "required": ["grant", "budget_line"]}),
    ("nko.cost_distribution", "income_recognition", None, "537", "616", {**GRANT, "budget_line": "drop"}),
    ("nko.closing_537", "close", None, "425", "537", {"required": ["grant"]}),
]
TABLES = (
    "nko_budget_line_rates",
    "nko_payroll_budget_lines",
    "nko_funding_accruals",
    "nko_funding_accrual_lines",
    "nko_cost_distributions",
    "nko_cost_distribution_lines",
    "nko_closings",
    "nko_closing_lines",
    "nko_report_variants",
)


def _id():
    return sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _org():
    return sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False)


def upgrade() -> None:
    op.add_column("budget_lines", sa.Column("income_kind", sa.String()))  # numerar / non_numerar (5-CON)
    op.create_check_constraint(
        "ck_budget_lines_income_kind", "budget_lines", "income_kind IS NULL OR income_kind IN ('cash', 'non_cash')"
    )
    op.add_column("payment_orders", sa.Column("nko_grant_id", pg.UUID, sa.ForeignKey("grants.id")))
    op.add_column("payment_orders", sa.Column("nko_budget_line_id", pg.UUID, sa.ForeignKey("budget_lines.id")))

    op.create_table(
        "nko_budget_line_rates",
        _id(), _org(),
        sa.Column("budget_line_id", pg.UUID, sa.ForeignKey("budget_lines.id", ondelete="CASCADE"), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("rate", sa.Numeric(12, 4), nullable=False),
        sa.UniqueConstraint("budget_line_id", "valid_from", name="uq_nko_line_rate"),
        sa.CheckConstraint("rate > 0", name="ck_nko_line_rate_positive"),
    )  # fmt: skip
    op.create_table(
        "nko_payroll_budget_lines",
        _id(), _org(),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("ref_key", sa.String(), nullable=False, server_default=sa.text("''")),
        sa.Column("budget_line_id", pg.UUID, sa.ForeignKey("budget_lines.id"), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.UniqueConstraint("organization_id", "scope", "ref_key", "valid_from", name="uq_nko_payroll_line"),
        sa.CheckConstraint(
            "scope IN ('income_type', 'person', 'department', 'organization', 'department_line')",
            name="ck_nko_payroll_line_scope",
        ),
    )  # fmt: skip
    op.create_table(
        "nko_funding_accruals",
        _id(), _org(),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id"), nullable=False),
        sa.Column("doc_date", sa.Date(), nullable=False),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )  # fmt: skip
    op.create_table(
        "nko_funding_accrual_lines",
        _id(), _org(),
        sa.Column("accrual_id", pg.UUID, sa.ForeignKey("nko_funding_accruals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("donor_id", pg.UUID, sa.ForeignKey("donors.id")),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("currency_amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("rate", sa.Numeric(12, 4), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
    )  # fmt: skip
    op.create_table(
        "nko_cost_distributions",
        _id(), _org(),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("cost_item_id", pg.UUID, sa.ForeignKey("cost_items.id"), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.UniqueConstraint("organization_id", "year", "month", "cost_item_id", name="uq_nko_distribution_period_item"),
        sa.CheckConstraint(
            "method IN ('equal_receipts_month', 'equal_receipts_cumulative', 'direct_expenses', 'direct_expenses_item')",
            name="ck_nko_distribution_method",
        ),
    )  # fmt: skip
    op.create_table(
        "nko_cost_distribution_lines",
        _id(), _org(),
        sa.Column("distribution_id", pg.UUID, sa.ForeignKey("nko_cost_distributions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id"), nullable=False),
        sa.Column("budget_line_id", pg.UUID, sa.ForeignKey("budget_lines.id"), nullable=False),
        sa.Column("base", sa.Numeric(15, 2), nullable=False),
        sa.Column("coefficient", sa.Numeric(12, 6), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
    )  # fmt: skip
    op.create_table(
        "nko_closings",
        _id(), _org(),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("total", sa.Numeric(15, 2), nullable=False),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.UniqueConstraint("organization_id", "year", "month", name="uq_nko_closing_period"),
    )  # fmt: skip
    op.create_table(
        "nko_closing_lines",
        _id(), _org(),
        sa.Column("closing_id", pg.UUID, sa.ForeignKey("nko_closings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id"), nullable=False),
        sa.Column("budget_line_id", pg.UUID, sa.ForeignKey("budget_lines.id")),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("currency", sa.CHAR(3)),
        sa.Column("currency_amount", sa.Numeric(15, 2)),
        sa.Column("rate", sa.Numeric(12, 4)),
    )  # fmt: skip
    op.create_table(
        "nko_report_variants",
        _id(), _org(),
        sa.Column("report", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("config", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.UniqueConstraint("organization_id", "report", "name", name="uq_nko_report_variant"),
    )  # fmt: skip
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
                "'NKO instrucțiunea 1C', :vf, 1, :why)"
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
    op.drop_column("payment_orders", "nko_budget_line_id")
    op.drop_column("payment_orders", "nko_grant_id")
    op.drop_constraint("ck_budget_lines_income_kind", "budget_lines")
    op.drop_column("budget_lines", "income_kind")
