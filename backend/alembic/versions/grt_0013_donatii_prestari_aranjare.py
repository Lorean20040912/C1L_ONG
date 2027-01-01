"""Donații simple, contractele de prestări servicii (calea „plată pentru servicii”) și aranjarea documentelor pe proiecte.

- `donations`: donația primită (bani / bunuri / voucher / servicii), cu sau fără destinație; documentul ei (actul de
  primire) sau, la bani, încasarea din bancă / casă care o înregistrează.
- `donation_uses`: folosirea bunurilor / voucherului donat (cheltuiala), fiecare cu documentul ei.
- `contracts.services_from`: de la această dată contractul civil se plătește ca „plată pentru servicii” (doar impozitul
  reținut, documentul „Plată către persoană fizică”), nu prin calculul salariului.
- `individual_payments.contract_id`: contractul de prestări servicii al plății.
- `storage_connections.layout`: cum se aranjează originalele în stocare (gol = ca până acum, pe lună; `project` =
  proiect / linie de buget, fără proiect: an / fel).

Revision ID: grt_0013
Revises: grt_0012
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "grt_0013"
down_revision = "grt_0012"
branch_labels = None
depends_on = None

UUID = postgresql.UUID()
ID = dict(primary_key=True, server_default=sa.text("gen_random_uuid()"))


def upgrade() -> None:
    op.create_table(
        "donations",
        sa.Column("id", UUID, **ID),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("kind", sa.String(), nullable=False),  # money / goods / voucher / services
        sa.Column("purpose", sa.String(), nullable=False),  # targeted / general
        sa.Column("donor_counterparty_id", UUID, sa.ForeignKey("counterparties.id")),
        sa.Column("donor_person_id", UUID, sa.ForeignKey("persons.id")),
        sa.Column("donor_name", sa.String()),
        sa.Column("grant_id", UUID, sa.ForeignKey("grants.id")),
        sa.Column("budget_line_id", UUID, sa.ForeignKey("budget_lines.id")),
        sa.Column("debit_account_id", UUID, sa.ForeignKey("accounts.id")),
        sa.Column("credit_account_id", UUID, sa.ForeignKey("accounts.id")),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("description", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_donations_org", "donations", ["organization_id"])
    op.create_table(
        "donation_uses",
        sa.Column("id", UUID, **ID),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("donation_id", UUID, sa.ForeignKey("donations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        sa.Column("use_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("expense_account_id", UUID, sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("budget_line_id", UUID, sa.ForeignKey("budget_lines.id")),
        sa.Column("description", sa.String()),
    )
    op.create_index("ix_donation_uses_donation", "donation_uses", ["donation_id"])
    for table in ("donations", "donation_uses"):
        for stmt in enable_rls_sql(table):
            op.execute(stmt)
    op.add_column("contracts", sa.Column("services_from", sa.Date()))
    op.add_column("individual_payments", sa.Column("contract_id", UUID, sa.ForeignKey("contracts.id")))
    op.add_column("storage_connections", sa.Column("layout", sa.String()))


def downgrade() -> None:
    op.drop_column("storage_connections", "layout")
    op.drop_column("individual_payments", "contract_id")
    op.drop_column("contracts", "services_from")
    for table in ("donation_uses", "donations"):
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
        op.drop_table(table)
