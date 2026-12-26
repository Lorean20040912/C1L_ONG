"""Costul vânzărilor automat, membrii și recolta GȚ, corecturi la registrul-jurnal al partidei simple.

- rândurile facturii primite și ale facturii emise pot purta articolul de stoc (`stock_item_id`): intrarea pe
  217 / 211 cu analitica articolului, iar la vânzare (entități comerciale) costul la costul mediu ponderat
  (Dt 711 — Kt 217; stornarea invers);
- `simple_ledger_overrides`: categoria și deductibilitatea alese de utilizator pentru un rând automat;
- `gt_members` (membrii gospodăriei țărănești, cu cota-parte) și `gt_harvests` (recolta / producția);
- `counterparties.vat_payer`: plătitor de TVA (din registrul SFS sau marcat de utilizator) — codul TVA nu mai e
  obligatoriu pentru factura cu TVA; contrapartidele existente se completează din registru;
- funcționalitatea `gt_household` (ecranul „Gospodăria țărănească”), pornită pentru GȚ;
- cota impozitului pe venit al GȚ: 7% (Codul fiscal art. 15 lit. c), ca dată în `tax_rates`.

Revision ID: ent_0002
Revises: ent_0001
Create Date: 2026-12-16
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "ent_0002"
down_revision = "ent_0001"
branch_labels = None
depends_on = None

REASON = "Costul mărfurilor vândute la costul mediu ponderat (entități comerciale)"
RULES = [
    ("sales_invoice", "cost_of_sales", {"entity": "commercial"}, "711", "217"),
    ("sales_invoice", "cost_of_sales_storno", {"entity": "commercial"}, "217", "711"),
]
TABLES = ("simple_ledger_overrides", "gt_members", "gt_harvests")
GT_SCREEN = "Gospodăria țărănească"


def upgrade() -> None:
    for table in ("invoice_lines", "sales_invoice_lines"):
        op.add_column(table, sa.Column("stock_item_id", pg.UUID, sa.ForeignKey("stock_items.id")))
    op.add_column("counterparties", sa.Column("vat_payer", sa.Boolean()))
    op.execute(
        "UPDATE counterparties c SET vat_payer = true FROM registry_companies r WHERE r.idno = c.idno "
        "AND r.vat_registered_on IS NOT NULL AND r.vat_cancelled_on IS NULL"
    )
    op.create_table(
        "simple_ledger_overrides",
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), primary_key=True),
        sa.Column("entry_line_id", sa.BigInteger, primary_key=True),
        sa.Column("category", sa.String()),
        sa.Column("is_deductible", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_table(
        "gt_members",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("full_name", sa.String(), nullable=False),
        sa.Column("idnp", sa.String(13)),
        sa.Column("role", sa.String(), nullable=False, server_default=sa.text("'member'")),
        sa.Column("share_percent", sa.Numeric(6, 2), nullable=False),
        sa.Column("joined_on", sa.Date(), nullable=False),
        sa.Column("left_on", sa.Date()),
        sa.Column("iban", sa.String()),
        sa.CheckConstraint("role IN ('head', 'member')", name="ck_gt_members_role"),
        sa.CheckConstraint("share_percent > 0 AND share_percent <= 100", name="ck_gt_members_share"),
    )
    op.create_index("ix_gt_members_org", "gt_members", ["organization_id"])
    op.create_table(
        "gt_harvests",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("harvest_date", sa.Date(), nullable=False),
        sa.Column("crop", sa.String(), nullable=False),
        sa.Column("plot", sa.String()),
        sa.Column("area_ha", sa.Numeric(10, 4)),
        sa.Column("quantity", sa.Numeric(15, 3), nullable=False),
        sa.Column("unit", sa.String(), nullable=False, server_default=sa.text("'kg'")),
        sa.Column("note", sa.String()),
        sa.CheckConstraint("quantity > 0", name="ck_gt_harvests_quantity"),
    )
    op.create_index("ix_gt_harvests_org_date", "gt_harvests", ["organization_id", "harvest_date"])
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)
    conn = op.get_bind()
    for doc_type, operation, cond, dt, kt in RULES:
        conn.execute(
            sa.text(
                "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
                "credit_account, analytics, source_ref, valid_from, version, change_reason) "
                "VALUES (:id, NULL, :dt, :op, CAST(:cond AS jsonb), :d, :k, CAST('{}' AS jsonb), "
                "'Ordinul MF 119/2013; SNC „Stocuri”', :vf, 1, :why)"
            ),
            {"id": uuid.uuid4(), "dt": doc_type, "op": operation, "cond": json.dumps(cond), "d": dt, "k": kt,
             "vf": date(2015, 1, 1), "why": REASON},
        )  # fmt: skip
    conn.execute(
        sa.text(
            "INSERT INTO tax_rates (id, code, value, is_percent, valid_from, legal_basis) "
            "VALUES (:id, 'GT_INCOME_TAX', 7, true, :vf, 'Codul fiscal art. 15 lit. c) — gospodăria țărănească (de fermier)') "
            "ON CONFLICT ON CONSTRAINT uq_tax_rates_code_applies_valid DO NOTHING"
        ),
        {"id": uuid.uuid4(), "vf": date(2012, 1, 1)},
    )
    # ecranul GȚ (membri, recoltă, repartizarea venitului) — pornit pentru gospodăriile existente
    conn.execute(sa.text(
        "INSERT INTO features (code, name, modules, default_for) VALUES ('gt_household', 'Gospodăria țărănească: membri, recoltă', "
        "CAST(:m AS jsonb), CAST(:d AS jsonb))"
    ), {"m": json.dumps({"sections": [], "screens": [GT_SCREEN]}), "d": json.dumps({"entity_types": ["gt"]})})  # fmt: skip
    conn.execute(sa.text(
        "INSERT INTO organization_features (organization_id, feature_code, enabled_from) "
        "SELECT id, 'gt_household', DATE '2015-01-01' FROM organizations WHERE entity_type = 'gt'"
    ))  # fmt: skip


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DELETE FROM organization_features WHERE feature_code = 'gt_household'"))
    conn.execute(sa.text("DELETE FROM features WHERE code = 'gt_household'"))
    conn.execute(sa.text("DELETE FROM tax_rates WHERE code = 'GT_INCOME_TAX'"))
    conn.execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r"), {"r": REASON})
    for table in TABLES:
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
        op.drop_table(table)
    for table in ("invoice_lines", "sales_invoice_lines"):
        op.drop_column(table, "stock_item_id")
    op.drop_column("counterparties", "vat_payer")
