"""Reguli de înregistrare pe contrapartidă (din corecturi) și istoricul deciziilor cu motivul („De ce”).

Revision ID: ap_0001
Revises: fa_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "ap_0001"
down_revision = "fa_0001"
branch_labels = None
depends_on = None

_UUID = sa.text("gen_random_uuid()")


def upgrade() -> None:
    op.create_table(
        "ap_posting_rules",
        sa.Column("id", pg.UUID, primary_key=True, server_default=_UUID),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("counterparty_id", pg.UUID, sa.ForeignKey("counterparties.id"), nullable=False),
        sa.Column("keyword", sa.String()),
        sa.Column("account_id", pg.UUID, sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("budget_line_id", pg.UUID, sa.ForeignKey("budget_lines.id")),
        sa.Column("cost_item_id", pg.UUID, sa.ForeignKey("cost_items.id")),
        sa.Column("note", sa.Text()),
        sa.Column("source_document_id", pg.UUID, sa.ForeignKey("documents.id")),
        sa.Column("hits", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_used_at", sa.DateTime()),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()")),
    )
    op.create_index("ix_ap_posting_rules_cp", "ap_posting_rules", ["organization_id", "counterparty_id"])
    op.create_table(
        "ap_posting_decisions",
        sa.Column("id", pg.UUID, primary_key=True, server_default=_UUID),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("line_position", sa.Integer()),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("previous_account_id", pg.UUID, sa.ForeignKey("accounts.id")),
        sa.Column("rule_id", pg.UUID, sa.ForeignKey("ap_posting_rules.id")),
        sa.Column("confidence", sa.String(), server_default=sa.text("'low'"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("needs_review", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sampled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("reviewed_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("reviewed_at", sa.DateTime()),
        sa.Column("created_by", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()")),
    )
    op.create_index("ix_ap_posting_decisions_doc", "ap_posting_decisions", ["organization_id", "document_id"])
    op.create_index("ix_ap_posting_decisions_review", "ap_posting_decisions", ["organization_id", "needs_review"])
    for table in ("ap_posting_rules", "ap_posting_decisions"):
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in ("ap_posting_decisions", "ap_posting_rules"):
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
        op.drop_table(table)
