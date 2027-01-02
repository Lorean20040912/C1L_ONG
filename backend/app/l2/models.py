"""Lotul L2: conturi bancare ale contrapartidelor, acorduri, setări de decontare, documente de achiziții / vânzări."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


class CounterpartyBankAccount(Base):
    __tablename__ = "counterparty_bank_accounts"
    __table_args__ = (Index("ix_cp_bank_accounts_cp", "counterparty_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    counterparty_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("counterparties.id", ondelete="CASCADE"))
    iban: Mapped[str] = mapped_column(String(34))
    bank_name: Mapped[str | None] = mapped_column(String)
    bank_code: Mapped[str | None] = mapped_column(String)
    currency: Mapped[str] = mapped_column(String(3), server_default=text("'MDL'"))
    is_main: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    purpose: Mapped[str | None] = mapped_column(String)  # destinația: „Impozit pe venit — Trezoreria Centru”
    tax_kind: Mapped[str | None] = mapped_column(String)  # income_tax / cnas / cnam / net_salary — alegere automată


class CounterpartyAgreement(Base):
    """Acordul / contractul cu contrapartida: valută, unități convenționale, conturi de decontare proprii."""

    __tablename__ = "counterparty_agreements"
    __table_args__ = (Index("ix_cp_agreements_cp", "counterparty_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    counterparty_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("counterparties.id", ondelete="CASCADE"))
    number: Mapped[str] = mapped_column(String)
    name: Mapped[str | None] = mapped_column(String)
    agreement_date: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String, server_default=text("'supplier'"))
    currency: Mapped[str] = mapped_column(String(3), server_default=text("'MDL'"))
    conventional_units: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    uc_rate_basis: Mapped[str] = mapped_column(String, server_default=text("'payment_date'"))
    uc_reference_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    vat_included: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    accounts: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    notes: Mapped[str | None] = mapped_column(Text)


class L2Settings(Base):
    __tablename__ = "l2_settings"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), unique=True)
    settlement_accounts: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class L2Document(Base):
    """Document L2 (achiziții / vânzări / decontări); nr., data, contrapartida, suma — în `documents`."""

    __tablename__ = "l2_documents"
    __table_args__ = (Index("ix_l2_documents_org_kind", "organization_id", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    kind: Mapped[str] = mapped_column(String)
    agreement_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparty_agreements.id"))
    related_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    exchange_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    status: Mapped[str] = mapped_column(String, server_default=text("'draft'"))
    payload: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))

    lines: Mapped[list["L2DocumentLine"]] = relationship(
        back_populates="doc", order_by="L2DocumentLine.position", cascade="all, delete-orphan"
    )


class L2DocumentLine(Base):
    __tablename__ = "l2_document_lines"
    __table_args__ = (Index("ix_l2_document_lines_doc", "l2_document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    l2_document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("l2_documents.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    description: Mapped[str] = mapped_column(String)
    unit: Mapped[str | None] = mapped_column(String)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(15, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))  # fără TVA, în valuta documentului (poate fi negativ la ajustări)
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), server_default=text("0"))
    vat_deductible: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    vat_regime: Mapped[str] = mapped_column(String, server_default=text("'taxable'"))  # vânzări: taxable | zero | exempt
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    cost_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cost_items.id"))
    revenue_type: Mapped[str | None] = mapped_column(String)
    extra: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))

    doc: Mapped[L2Document] = relationship(back_populates="lines")


__all__ = ["CounterpartyAgreement", "CounterpartyBankAccount", "L2Document", "L2DocumentLine", "L2Settings"]
