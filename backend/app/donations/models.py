import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class Donation(Base):
    """Donația primită. `document_id` = actul de primire (bunuri / voucher / servicii) sau, la bani, încasarea
    din bancă / casă (operațiunea „Donații”) care o înregistrează — așa banii nu se înregistrează de două ori."""

    __tablename__ = "donations"
    __table_args__ = (Index("ix_donations_org", "organization_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    kind: Mapped[str] = mapped_column(String)  # money / goods / voucher / services
    purpose: Mapped[str] = mapped_column(String)  # targeted (cu destinație) / general (fără destinație)
    donor_counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id"))
    donor_person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("persons.id"))
    donor_name: Mapped[str | None] = mapped_column(String)
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    debit_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    credit_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    description: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class DonationUse(Base):
    """Folosirea bunurilor / voucherului donat: Dt cheltuieli — Kt contul bunului, cu documentul ei."""

    __tablename__ = "donation_uses"
    __table_args__ = (Index("ix_donation_uses_donation", "donation_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    donation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("donations.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    use_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    expense_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    description: Mapped[str | None] = mapped_column(String)
