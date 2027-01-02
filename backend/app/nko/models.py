import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class BudgetLineRate(Base):
    """Cursul istoric al liniei bugetare (MDL pentru o unitate de valută); valabil de la `valid_from`."""

    __tablename__ = "nko_budget_line_rates"
    __table_args__ = (UniqueConstraint("budget_line_id", "valid_from", name="uq_nko_line_rate"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    budget_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("budget_lines.id", ondelete="CASCADE"))
    valid_from: Mapped[date] = mapped_column(Date)
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4))


class PayrollBudgetLine(Base):
    """Linia bugetară a salariilor, istorică. scope: income_type (tip de calcul, ref_key = cod venit) /
    person / department / organization / department_line („Linii bugetare ale subdiviziunilor”)."""

    __tablename__ = "nko_payroll_budget_lines"
    __table_args__ = (UniqueConstraint("organization_id", "scope", "ref_key", "valid_from", name="uq_nko_payroll_line"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    scope: Mapped[str] = mapped_column(String)
    ref_key: Mapped[str] = mapped_column(String, server_default=text("''"))
    budget_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("budget_lines.id"))
    valid_from: Mapped[date] = mapped_column(Date)


class FundingAccrual(Base):
    """„Calcul surse țintă” (datoria de finanțare): Dt 234.4 / 234.4.1 — Kt contul proiectului."""

    __tablename__ = "nko_funding_accruals"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id"))
    doc_date: Mapped[date] = mapped_column(Date)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class FundingAccrualLine(Base):
    __tablename__ = "nko_funding_accrual_lines"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    accrual_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nko_funding_accruals.id", ondelete="CASCADE"))
    donor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("donors.id"))
    currency: Mapped[str] = mapped_column(CHAR(3))
    currency_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))


class CostDistribution(Base):
    """„Distribuirea cheltuielilor pe proiecte” pentru o lună și un articol de cheltuieli."""

    __tablename__ = "nko_cost_distributions"
    __table_args__ = (
        UniqueConstraint("organization_id", "year", "month", "cost_item_id", name="uq_nko_distribution_period_item"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    cost_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cost_items.id"))
    method: Mapped[str] = mapped_column(String)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class CostDistributionLine(Base):
    __tablename__ = "nko_cost_distribution_lines"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    distribution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nko_cost_distributions.id", ondelete="CASCADE"))
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id"))
    budget_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("budget_lines.id"))
    base: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    coefficient: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))


class Closing537(Base):
    """Regulamentul „Închiderea contului 537” al lunii."""

    __tablename__ = "nko_closings"
    __table_args__ = (UniqueConstraint("organization_id", "year", "month", name="uq_nko_closing_period"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    total: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class Closing537Line(Base):
    __tablename__ = "nko_closing_lines"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    closing_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nko_closings.id", ondelete="CASCADE"))
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    currency_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))


class ReportVariant(Base):
    """Varianta salvată a unui raport NKO (coloane, grupări, filtre)."""

    __tablename__ = "nko_report_variants"
    __table_args__ = (UniqueConstraint("organization_id", "report", "name", name="uq_nko_report_variant"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    report: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    config: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
