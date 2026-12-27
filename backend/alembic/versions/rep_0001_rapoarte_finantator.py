"""Rapoarte către finanțator: raportul, rândurile (plăți pe linii de buget), fișierele adăugate;
planul pe perioade al liniilor de buget, perioadele grantului, cursul tranșei.

Revision ID: rep_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "rep_0001"
down_revision = "ent_0028"
branch_labels = None
depends_on = None

_ID = dict(primary_key=True, server_default=sa.text("gen_random_uuid()"))


def upgrade() -> None:
    op.add_column("budget_lines", sa.Column("period_plan", JSONB, nullable=True))
    op.add_column("budget_lines", sa.Column("note", sa.Text, nullable=True))
    op.add_column("grants", sa.Column("periods", JSONB, nullable=True))
    op.add_column("grant_tranches", sa.Column("exchange_rate", sa.Numeric(12, 4), nullable=True))
    op.add_column("grant_tranches", sa.Column("amount_mdl", sa.Numeric(15, 2), nullable=True))
    op.create_table(
        "donor_reports",
        sa.Column("id", UUID, **_ID),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("grant_id", UUID, sa.ForeignKey("grants.id"), nullable=False),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("period_start", sa.Date, nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("report_date", sa.Date, nullable=True),
        sa.Column("status", sa.String, server_default=sa.text("'draft'"), nullable=False),
        sa.Column("template", sa.LargeBinary, nullable=True),
        sa.Column("template_name", sa.String, nullable=True),
        sa.Column("settings", JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.UniqueConstraint("grant_id", "number", name="uq_donor_reports_grant_number"),
    )
    op.create_table(
        "donor_report_rows",
        sa.Column("id", UUID, **_ID),
        sa.Column("report_id", UUID, sa.ForeignKey("donor_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("budget_line_id", UUID, sa.ForeignKey("budget_lines.id"), nullable=True),
        sa.Column("position", sa.Integer, server_default=sa.text("0"), nullable=False),
        sa.Column("pay_date", sa.Date, nullable=True),
        sa.Column("pay_doc", sa.String, nullable=True),
        sa.Column("docs_text", sa.Text, nullable=True),
        sa.Column("payee", sa.String, nullable=True),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("amount_mdl", sa.Numeric(15, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("rate", sa.Numeric(12, 4), nullable=True),
        sa.Column("tranche_no", sa.Integer, nullable=True),
        sa.Column("kind", sa.String, nullable=True),
        sa.Column("source_key", sa.String, nullable=True),
        sa.Column("source_document_id", UUID, sa.ForeignKey("documents.id"), nullable=True),
        sa.Column("doc_ids", JSONB, nullable=True),
        sa.Column("flags", JSONB, nullable=True),
        sa.Column("edited", sa.Boolean, server_default=sa.text("false"), nullable=False),
        sa.Column("excluded", sa.Boolean, server_default=sa.text("false"), nullable=False),
    )
    op.create_index("ix_donor_report_rows_report", "donor_report_rows", ["report_id"])
    op.create_table(
        "donor_report_files",
        sa.Column("id", UUID, **_ID),
        sa.Column("report_id", UUID, sa.ForeignKey("donor_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("row_id", UUID, sa.ForeignKey("donor_report_rows.id", ondelete="CASCADE"), nullable=True),
        sa.Column("budget_line_id", UUID, sa.ForeignKey("budget_lines.id"), nullable=True),
        sa.Column("file_name", sa.String, nullable=False),
        sa.Column("mime_type", sa.String, nullable=True),
        sa.Column("content", sa.LargeBinary, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    for stmt in enable_rls_sql("donor_reports"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("donor_reports"):
        op.execute(stmt)
    op.drop_table("donor_report_files")
    op.drop_index("ix_donor_report_rows_report", "donor_report_rows")
    op.drop_table("donor_report_rows")
    op.drop_table("donor_reports")
    for t, c in (("grant_tranches", "amount_mdl"), ("grant_tranches", "exchange_rate"), ("grants", "periods"),
                 ("budget_lines", "note"), ("budget_lines", "period_plan")):
        op.drop_column(t, c)
