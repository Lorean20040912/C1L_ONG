"""Pontaj pe perioadă (lună / jumătate / interval) și pe proiect, cu aprobare; contractul: norma de lucru,
acordul adițional la CIM și contractul care poartă scutirile la cumul intern.

Revision ID: ts_0002
Revises: ts_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "ts_0002"
down_revision = "ts_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_schedules",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False, server_default=sa.text("'weekly'")),
        sa.Column("week_hours", sa.Numeric(5, 2), nullable=False, server_default=sa.text("40")),
        sa.Column("days_per_week", sa.Integer(), nullable=False, server_default=sa.text("5")),
        sa.Column("day_hours", pg.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("consider_holidays", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    for stmt in enable_rls_sql("work_schedules"):
        op.execute(stmt)
    op.add_column("contracts", sa.Column("schedule_id", pg.UUID, sa.ForeignKey("work_schedules.id")))
    op.add_column("contracts", sa.Column("work_rate", sa.Numeric(5, 4), server_default=sa.text("1"), nullable=False))
    op.add_column("contracts", sa.Column("parent_contract_id", pg.UUID, sa.ForeignKey("contracts.id")))
    op.add_column("contracts", sa.Column("exemption_carrier", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.drop_constraint("uq_timesheets_org_month", "timesheets", type_="unique")
    op.add_column("timesheets", sa.Column("period_kind", sa.String(), server_default=sa.text("'month'"), nullable=False))
    op.add_column("timesheets", sa.Column("period_from", sa.Date()))
    op.add_column("timesheets", sa.Column("period_to", sa.Date()))
    op.execute("UPDATE timesheets SET period_from = make_date(year, month, 1), period_to = (make_date(year, month, 1) + interval '1 month - 1 day')::date")
    op.alter_column("timesheets", "period_from", nullable=False)
    op.alter_column("timesheets", "period_to", nullable=False)
    op.add_column("timesheets", sa.Column("grant_id", pg.UUID, sa.ForeignKey("grants.id")))
    op.add_column("timesheets", sa.Column("approver_name", sa.String()))
    op.add_column("timesheets", sa.Column("approver_position", sa.String()))
    op.add_column("timesheets", sa.Column("comment", sa.String()))
    op.create_index("ix_timesheets_org_month", "timesheets", ["organization_id", "year", "month"])


def downgrade() -> None:
    op.drop_index("ix_timesheets_org_month", "timesheets")
    for col in ("comment", "approver_position", "approver_name", "grant_id", "period_to", "period_from", "period_kind"):
        op.drop_column("timesheets", col)
    op.create_unique_constraint("uq_timesheets_org_month", "timesheets", ["organization_id", "year", "month"])
    for col in ("exemption_carrier", "parent_contract_id", "work_rate", "schedule_id"):
        op.drop_column("contracts", col)
    for stmt in disable_rls_sql("work_schedules"):
        op.execute(stmt)
    op.drop_table("work_schedules")
