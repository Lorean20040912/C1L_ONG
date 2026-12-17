"""Lotul l4: mijloace fixe și active nemateriale (capitolul 8 din ghidul 1C).

- `fixed_assets`: tipul (mf / anm), stadiul (obiect / echipament / construcție), codul, persoana responsabilă,
  amplasarea, seria, anul fabricației, data achiziției, furnizorul, modernizările, volumul total (metoda pe unități),
  obiectul în care s-a montat echipamentul;
- `l4_documents` + `l4_document_lines`: documentele (intrări, acceptare, mișcare, modernizare, casare, inventariere, ANM);
- `l4_asset_output`: volumul lunar pentru amortizarea proporțională cu volumul.

Revision ID: l4_0001
Revises: mrg_0011
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "l4_0001"
down_revision = "mrg_0011"
branch_labels = None
depends_on = None

TABLES = ("l4_documents", "l4_document_lines", "l4_asset_output")


def _fk(name: str, target: str, **kw) -> sa.Column:
    return sa.Column(name, pg.UUID, sa.ForeignKey(target, **kw))


def upgrade() -> None:
    fa = "fixed_assets"
    op.add_column(fa, sa.Column("asset_kind", sa.String(), server_default=sa.text("'mf'")))
    op.add_column(fa, sa.Column("asset_stage", sa.String(), server_default=sa.text("'asset'")))
    op.add_column(fa, sa.Column("asset_code", sa.String()))
    op.add_column(fa, _fk("responsible_person_id", "persons.id"))
    op.add_column(fa, sa.Column("location", sa.String()))
    op.add_column(fa, sa.Column("serial_no", sa.String()))
    op.add_column(fa, sa.Column("manufacture_year", sa.Integer()))
    op.add_column(fa, sa.Column("acquired_date", sa.Date()))
    op.add_column(fa, _fk("supplier_id", "counterparties.id"))
    op.add_column(fa, sa.Column("modernization_total", sa.Numeric(15, 2), server_default=sa.text("0")))
    op.add_column(fa, sa.Column("total_output", sa.Numeric(15, 3)))
    op.add_column(fa, sa.Column("output_unit", sa.String()))
    op.add_column(fa, _fk("installed_into_id", "fixed_assets.id"))

    op.create_table(
        "l4_documents",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("doc_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'posted'")),
        _fk("document_id", "documents.id"),
        _fk("ffx_document_id", "ffx_documents.id"),
        _fk("event_id", "fixed_asset_events.id"),
        _fk("fixed_asset_id", "fixed_assets.id"),
        _fk("target_asset_id", "fixed_assets.id"),
        _fk("counterparty_id", "counterparties.id"),
        _fk("funder_id", "funders.id"),
        _fk("grant_id", "grants.id"),
        _fk("department_from_id", "departments.id"),
        _fk("department_to_id", "departments.id"),
        _fk("person_from_id", "persons.id"),
        _fk("person_to_id", "persons.id"),
        sa.Column("amount", sa.Numeric(15, 2)),
        sa.Column("credit_account", sa.String()),
        sa.Column("note", sa.Text()),
        sa.Column("payload", pg.JSONB),
        _fk("created_by", "users.id"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_l4_documents_org_kind", "l4_documents", ["organization_id", "kind"])
    op.create_index("ix_l4_documents_asset", "l4_documents", ["fixed_asset_id"])
    op.create_table(
        "l4_document_lines",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("l4_document_id", pg.UUID, sa.ForeignKey("l4_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        _fk("fixed_asset_id", "fixed_assets.id"),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("book_cost", sa.Numeric(15, 2)),
        sa.Column("book_accumulated", sa.Numeric(15, 2)),
        sa.Column("found", sa.Boolean()),
        sa.Column("surplus", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("surplus_value", sa.Numeric(15, 2)),
        _fk("actual_department_id", "departments.id"),
        _fk("actual_person_id", "persons.id"),
        sa.Column("actual_location", sa.String()),
        sa.Column("condition", sa.String()),
        sa.Column("note", sa.Text()),
    )
    op.create_index("ix_l4_document_lines_doc", "l4_document_lines", ["l4_document_id"])
    op.create_table(
        "l4_asset_output",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("fixed_asset_id", pg.UUID, sa.ForeignKey("fixed_assets.id"), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Numeric(15, 3), nullable=False),
        sa.UniqueConstraint("fixed_asset_id", "year", "month", name="uq_l4_asset_output"),
    )
    for table in TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in TABLES:
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
    op.drop_table("l4_asset_output")
    op.drop_table("l4_document_lines")
    op.drop_table("l4_documents")
    for col in (
        "installed_into_id", "output_unit", "total_output", "modernization_total", "supplier_id", "acquired_date",
        "manufacture_year", "serial_no", "location", "responsible_person_id", "asset_code", "asset_stage", "asset_kind",
    ):
        op.drop_column("fixed_assets", col)
