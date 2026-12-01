"""Lotul L6: operațiuni manuale + șabloane, registrul facturilor fiscale TVA, reglementarea TVA,
obiecte casate liniar (OMVSD / anvelope / ANM / cheltuieli anticipate), închiderea anului.

Revision ID: l6_0001
Revises: mrg_0011
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import enable_rls_sql

revision = "l6_0001"
down_revision = "mrg_0011"
branch_labels = None
depends_on = None

TABLES = ("operation_templates", "manual_operations", "vat_invoices", "vat_settlements", "writeoff_items", "year_close_runs")


def _id():
    return sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _fk(name, target, nullable=True):
    return sa.Column(name, pg.UUID, sa.ForeignKey(target), nullable=nullable)


def _created():
    return [
        _fk("created_by", "users.id"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    ]


def upgrade() -> None:
    op.create_table(
        "operation_templates", _id(), _fk("organization_id", "organizations.id", False),
        sa.Column("name", sa.String, nullable=False), sa.Column("description", sa.Text),
        sa.Column("lines", pg.JSONB, nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.UniqueConstraint("organization_id", "name"),
    )
    op.create_table(
        "manual_operations", _id(), _fk("organization_id", "organizations.id", False),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("kind", sa.String, nullable=False), sa.Column("doc_date", sa.Date, nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'posted'")),
        _fk("storno_of_id", "manual_operations.id"), _fk("template_id", "operation_templates.id"),
        _fk("counterparty_id", "counterparties.id"),
        sa.Column("basis", sa.Text), sa.Column("note", sa.Text), *_created(),
    )
    op.create_index("ix_manual_operations_org_kind", "manual_operations", ["organization_id", "kind"])
    op.create_table(
        "vat_invoices", _id(), _fk("organization_id", "organizations.id", False),
        _fk("document_id", "documents.id"), _fk("source_document_id", "documents.id"),
        sa.Column("direction", sa.String, nullable=False), sa.Column("kind", sa.String, nullable=False),
        sa.Column("series", sa.String), sa.Column("number", sa.String, nullable=False),
        sa.Column("issue_date", sa.Date, nullable=False), _fk("counterparty_id", "counterparties.id"),
        sa.Column("base", sa.Numeric(15, 2), nullable=False),
        sa.Column("vat_rate", sa.Numeric(5, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("vat_amount", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("common_use", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'draft'")),
        sa.Column("note", sa.Text), *_created(),
    )
    op.create_index("ix_vat_invoices_org_date", "vat_invoices", ["organization_id", "issue_date"])
    op.create_table(
        "vat_settlements", _id(), _fk("organization_id", "organizations.id", False),
        sa.Column("year", sa.Integer, nullable=False), sa.Column("month", sa.Integer, nullable=False),
        _fk("document_id", "documents.id"),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'closed'")),
        sa.Column("snapshot", pg.JSONB, nullable=False), *_created(),
        sa.UniqueConstraint("organization_id", "year", "month"),
    )
    op.create_table(
        "writeoff_items", _id(), _fk("organization_id", "organizations.id", False),
        sa.Column("kind", sa.String, nullable=False), sa.Column("name", sa.String, nullable=False),
        sa.Column("cost", sa.Numeric(15, 2), nullable=False), sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("months", sa.Integer, nullable=False),
        sa.Column("asset_account", sa.String, nullable=False), sa.Column("expense_account", sa.String, nullable=False),
        _fk("grant_id", "grants.id"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("note", sa.Text),
    )
    op.create_index("ix_writeoff_items_org_kind", "writeoff_items", ["organization_id", "kind"])
    op.create_table(
        "year_close_runs", _id(), _fk("organization_id", "organizations.id", False),
        sa.Column("year", sa.Integer, nullable=False), _fk("document_id", "documents.id"),
        sa.Column("status", sa.String, nullable=False, server_default=sa.text("'done'")),
        sa.Column("result", pg.JSONB), *_created(),
        sa.UniqueConstraint("organization_id", "year"),
    )
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
