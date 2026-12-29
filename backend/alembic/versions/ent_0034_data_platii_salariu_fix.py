"""Data plății salariului lunii (payroll_periods.paid_on) — scutirile se dau o dată pe luna plății; contractul cu
salariu fix după buget (contracts.fixed_salary): concediul se plătește din salariul lunii, totalul rămâne același;
suma din actul lunii la contractele civile (payroll_inputs.act_amount).

Revision ID: ent_0034
Revises: ent_0033
"""

import sqlalchemy as sa

from alembic import op

revision = "ent_0034"
down_revision = "ent_0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payroll_periods", sa.Column("paid_on", sa.Date(), nullable=True))
    op.add_column("contracts", sa.Column("fixed_salary", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("payroll_inputs", sa.Column("act_amount", sa.Numeric(15, 2), nullable=True))


def downgrade() -> None:
    op.drop_column("payroll_inputs", "act_amount")
    op.drop_column("contracts", "fixed_salary")
    op.drop_column("payroll_periods", "paid_on")
