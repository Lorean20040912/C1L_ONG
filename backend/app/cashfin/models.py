import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Currency(Base):
    """Nomenclatorul de valute al organizației (1C: Valute). Cursurile BNM stau în `exchange_rates`."""

    __tablename__ = "currencies"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_currencies_org_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(CHAR(3))
    numeric_code: Mapped[str | None] = mapped_column(String(3))
    name: Mapped[str] = mapped_column(String)
    symbol: Mapped[str | None] = mapped_column(String(8))
    nominal: Mapped[int] = mapped_column(Integer, server_default=text("1"))  # cursul BNM e dat pentru `nominal` unități
    is_main: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # valuta de reglementare (MDL)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class CashFlowItem(Base):
    """Articol de mișcare a mijloacelor financiare (1C: Статьи движения денежных средств)."""

    __tablename__ = "cash_flow_items"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_cash_flow_items_org_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    direction: Mapped[str] = mapped_column(String, server_default=text("'both'"))  # in / out / both
    section: Mapped[str] = mapped_column(String, server_default=text("'operating'"))  # operating / investing / financing
    is_target: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # încasare/plată din surse țintă (ONG)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class MoneyDocType(Base):
    """Nomenclatura documentelor bănești (bonuri valorice, timbre, abonamente, cupoane carburant ...)."""

    __tablename__ = "money_doc_types"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_money_doc_types_org_name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String)
    unit_value: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))  # valoarea nominală
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))  # contul de evidență (la alegerea contabilului)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class MoneyDocMovement(Base):
    """Intrarea / eliberarea documentelor bănești; se contabilizează doar dacă sunt alese conturile."""

    __tablename__ = "money_doc_movements"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("money_doc_types.id"))
    movement: Mapped[str] = mapped_column(String)  # in / out
    quantity: Mapped[int] = mapped_column(Integer)
    unit_value: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    series: Mapped[str | None] = mapped_column(String)  # seria / intervalul numerelor
    person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("persons.id"))
    counter_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))  # Kt la intrare (ex. 241), Dt la eliberare
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    note: Mapped[str | None] = mapped_column(String)


class FiscalRegister(Base):
    """Registrator fiscal (casă de marcat)."""

    __tablename__ = "fiscal_registers"
    __table_args__ = (UniqueConstraint("organization_id", "serial_no", name="uq_fiscal_registers_org_serial"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String)
    serial_no: Mapped[str] = mapped_column(String)
    location: Mapped[str | None] = mapped_column(String)
    revenue_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))  # contul Kt implicit al veniturilor
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("bank_accounts.id"))  # contul în care intră plățile cu cardul
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class FiscalReport(Base):
    """Raportul Z al registratorului fiscal: numerar și card se încasează, returnările se scad."""

    __tablename__ = "fiscal_reports"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    register_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fiscal_registers.id"))
    report_no: Mapped[str | None] = mapped_column(String)
    report_date: Mapped[date] = mapped_column(Date)
    cash_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    card_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    revenue_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    note: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
