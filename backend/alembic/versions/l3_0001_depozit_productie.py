"""Depozit și producție (L3): grupe, prețuri, depozite, acte, OMVSD / anvelope + reguli.

Revision ID: l3_0001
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
from app.depozit.rules_data import RULES

revision = "l3_0001"
down_revision = "mrg_0011"
branch_labels = None
depends_on = None

REASON = "Depozit și producție (L3): acte de depozit, OMVSD, transport, producție"
TABLES = ("dep_warehouses", "dep_item_groups", "dep_price_types", "dep_item_prices", "dep_assets", "dep_docs", "dep_lines", "dep_settings")
NEW_ITEM_COLUMNS = (
    ("group_id", sa.Column("group_id", pg.UUID, sa.ForeignKey("dep_item_groups.id"))),
    ("item_kind", sa.Column("item_kind", sa.String(), nullable=False, server_default=sa.text("'material'"))),
    ("barcode", sa.Column("barcode", sa.String())),
    ("vat_rate", sa.Column("vat_rate", sa.Numeric(5, 2))),
    ("expense_account_id", sa.Column("expense_account_id", pg.UUID, sa.ForeignKey("accounts.id"))),
    ("income_account_id", sa.Column("income_account_id", pg.UUID, sa.ForeignKey("accounts.id"))),
    ("min_stock", sa.Column("min_stock", sa.Numeric(15, 3))),
    ("description", sa.Column("description", sa.String())),
)


def _id():
    return sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _org():
    return sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False)


def _acc(name):
    return sa.Column(name, pg.UUID, sa.ForeignKey("accounts.id"))


def upgrade() -> None:
    op.create_table(
        "dep_warehouses", _id(), _org(),
        sa.Column("code", sa.String(), nullable=False), sa.Column("name", sa.String(), nullable=False),
        sa.Column("is_retail", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "code", name="uq_dep_warehouses_org_code"),
    )  # fmt: skip
    op.create_table(
        "dep_item_groups", _id(), _org(),
        sa.Column("code", sa.String(), nullable=False), sa.Column("name", sa.String(), nullable=False),
        sa.Column("parent_id", pg.UUID, sa.ForeignKey("dep_item_groups.id")),
        _acc("stock_account_id"), _acc("expense_account_id"), _acc("income_account_id"), _acc("markup_account_id"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "code", name="uq_dep_item_groups_org_code"),
    )  # fmt: skip
    for name, column in NEW_ITEM_COLUMNS:
        op.add_column("stock_items", column)
    op.create_table(
        "dep_price_types", _id(), _org(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("is_retail", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("includes_vat", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("organization_id", "name", name="uq_dep_price_types_org_name"),
    )  # fmt: skip
    op.create_table(
        "dep_item_prices", _id(), _org(),
        sa.Column("stock_item_id", pg.UUID, sa.ForeignKey("stock_items.id"), nullable=False),
        sa.Column("price_type_id", pg.UUID, sa.ForeignKey("dep_price_types.id"), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False), sa.Column("price", sa.Numeric(15, 4), nullable=False),
    )  # fmt: skip
    op.create_index("ix_dep_item_prices_item", "dep_item_prices", ["stock_item_id", "price_type_id", "valid_from"])
    op.create_table(
        "dep_assets", _id(), _org(),
        sa.Column("kind", sa.String(), nullable=False), sa.Column("inventory_no", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("stock_item_id", pg.UUID, sa.ForeignKey("stock_items.id")),
        sa.Column("cost", sa.Numeric(15, 2), nullable=False),
        sa.Column("method", sa.String(), nullable=False, server_default=sa.text("'full'")),
        sa.Column("norm_months", sa.Integer()), sa.Column("norm_km", sa.Numeric(12, 1)),
        sa.Column("used_km", sa.Numeric(12, 1), nullable=False, server_default=sa.text("0")),
        sa.Column("amortized", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'stock'")),
        sa.Column("in_use_date", sa.Date()), sa.Column("person_id", pg.UUID),
        sa.Column("department_id", pg.UUID, sa.ForeignKey("departments.id")),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")),
        sa.Column("vehicle", sa.String()), sa.Column("usage_purpose", sa.String()),
        sa.UniqueConstraint("organization_id", "inventory_no", name="uq_dep_assets_org_no"),
        sa.CheckConstraint("kind IN ('omvsd','tire','battery')", name="ck_dep_assets_kind"),
        sa.CheckConstraint("method IN ('full','linear')", name="ck_dep_assets_method"),
        sa.CheckConstraint("status IN ('stock','in_use','returned','retired')", name="ck_dep_assets_status"),
    )  # fmt: skip
    op.create_table(
        "dep_docs", _id(), _org(),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("warehouse_id", pg.UUID, sa.ForeignKey("dep_warehouses.id")),
        sa.Column("warehouse_to_id", pg.UUID, sa.ForeignKey("dep_warehouses.id")),
        sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")),
        sa.Column("department_id", pg.UUID, sa.ForeignKey("departments.id")),
        sa.Column("params", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("note", sa.String()),
        sa.Column("memo_posted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )  # fmt: skip
    op.create_index("ix_dep_docs_org_kind", "dep_docs", ["organization_id", "kind"])
    op.create_table(
        "dep_lines", _id(), _org(),
        sa.Column("dep_doc_id", pg.UUID, sa.ForeignKey("dep_docs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("stock_item_id", pg.UUID, sa.ForeignKey("stock_items.id")),
        sa.Column("asset_id", pg.UUID, sa.ForeignKey("dep_assets.id")),
        _acc("account_id"), _acc("account2_id"),
        sa.Column("quantity", sa.Numeric(15, 3)), sa.Column("price", sa.Numeric(15, 4)), sa.Column("price2", sa.Numeric(15, 4)),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("extra", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )  # fmt: skip
    op.create_index("ix_dep_lines_doc", "dep_lines", ["dep_doc_id"])
    op.create_table(
        "dep_settings", _id(),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False, unique=True),
        sa.Column("accounts", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )  # fmt: skip
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)
    conn = op.get_bind()
    for operation, dt, kt, analytics, why in RULES:
        conn.execute(
            sa.text(
                "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
                "credit_account, analytics, source_ref, valid_from, version, change_reason) "
                "VALUES (:id, NULL, 'dep_doc', :op, NULL, :d, :k, CAST(:an AS jsonb), 'OMF 119/2013; ghid 1C cap. 6-7', :vf, 1, :why)"
            ),
            {"id": uuid.uuid4(), "op": operation, "d": dt, "k": kt, "an": json.dumps(analytics), "vf": date(2015, 1, 1), "why": f"{REASON}: {why}"},
        )  # fmt: skip


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND document_type = 'dep_doc'"))
    for table in reversed(TABLES):
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
        op.drop_table(table)
    for name, _ in reversed(NEW_ITEM_COLUMNS):
        op.drop_column("stock_items", name)
