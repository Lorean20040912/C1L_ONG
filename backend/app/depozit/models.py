"""Depozit și producție (lotul L3): grupe de nomenclator, prețuri, depozite, acte de depozit, OMVSD / anvelope."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


class Warehouse(Base):
    __tablename__ = "dep_warehouses"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_dep_warehouses_org_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    is_retail: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # depozit în amănunt (preț de vânzare)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class ItemGroup(Base):
    """Grupa de nomenclator, cu conturile contabile ale grupei (moștenite de articole)."""

    __tablename__ = "dep_item_groups"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_dep_item_groups_org_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dep_item_groups.id"))
    stock_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    expense_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    income_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    markup_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class PriceType(Base):
    __tablename__ = "dep_price_types"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_dep_price_types_org_name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String)
    is_retail: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    includes_vat: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class ItemPrice(Base):
    __tablename__ = "dep_item_prices"
    __table_args__ = (Index("ix_dep_item_prices_item", "stock_item_id", "price_type_id", "valid_from"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    stock_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_items.id"))
    price_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dep_price_types.id"))
    valid_from: Mapped[date] = mapped_column(Date)
    price: Mapped[Decimal] = mapped_column(Numeric(15, 4))


class DepAsset(Base):
    """Obiect în exploatare: OMVSD, anvelopă sau baterie (6.5, 6.6)."""

    __tablename__ = "dep_assets"
    __table_args__ = (UniqueConstraint("organization_id", "inventory_no", name="uq_dep_assets_org_no"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str] = mapped_column(String)  # omvsd | tire | battery
    inventory_no: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    stock_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stock_items.id"))
    cost: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    method: Mapped[str] = mapped_column(String, server_default=text("'full'"))  # full (100% la dare în exploatare) | linear
    norm_months: Mapped[int | None] = mapped_column(Integer)  # linear: durata de rambursare
    norm_km: Mapped[Decimal | None] = mapped_column(Numeric(12, 1))  # anvelope / baterii: norma de parcurs
    used_km: Mapped[Decimal] = mapped_column(Numeric(12, 1), server_default=text("0"))
    amortized: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    status: Mapped[str] = mapped_column(String, server_default=text("'stock'"))  # stock | in_use | returned | retired
    in_use_date: Mapped[date | None] = mapped_column(Date)
    person_id: Mapped[uuid.UUID | None] = mapped_column(UUID)  # persoana responsabilă (personal)
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    vehicle: Mapped[str | None] = mapped_column(String)  # nr. auto (anvelope / baterii)
    usage_purpose: Mapped[str | None] = mapped_column(String)  # destinația de utilizare (6.5.1)


class DepDoc(Base):
    """Antetul actului de depozit / producție; numărul, data, suma — în `documents`."""

    __tablename__ = "dep_docs"
    __table_args__ = (Index("ix_dep_docs_org_kind", "organization_id", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    kind: Mapped[str] = mapped_column(String)
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dep_warehouses.id"))
    warehouse_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dep_warehouses.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    params: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    note: Mapped[str | None] = mapped_column(String)
    memo_posted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # înregistrat fără note contabile
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))

    lines: Mapped[list["DepLine"]] = relationship(back_populates="doc", order_by="DepLine.position", cascade="all, delete-orphan")


class DepLine(Base):
    __tablename__ = "dep_lines"
    __table_args__ = (Index("ix_dep_lines_doc", "dep_doc_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    dep_doc_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dep_docs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    stock_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stock_items.id"))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dep_assets.id"))
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))  # contul bunului (sursă)
    account2_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))  # contul de destinație / cheltuială
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(15, 3))
    price: Mapped[Decimal | None] = mapped_column(Numeric(15, 4))
    price2: Mapped[Decimal | None] = mapped_column(Numeric(15, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    extra: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))

    doc: Mapped[DepDoc] = relationship(back_populates="lines")


class Settings(Base):
    """Conturile implicite ale actelor de depozit (suprascriu valorile din `rules_data.DEFAULT_ACCOUNTS`)."""

    __tablename__ = "dep_settings"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), unique=True)
    accounts: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
