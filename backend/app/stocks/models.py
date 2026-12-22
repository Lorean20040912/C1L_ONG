"""Stocuri pe material: nomenclatorul, documentele de intrare / casare și rândurile lor."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


class StockItem(Base):
    """Materialul / bunul (analitica contului 21x: subconto `item`)."""

    __tablename__ = "stock_items"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_stock_items_org_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    unit: Mapped[str] = mapped_column(String, server_default=text("'buc'"))
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))  # contul 21x implicit
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # nomenclatorul extins (lotul L3, 6.1.1)
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dep_item_groups.id"))
    item_kind: Mapped[str] = mapped_column(String, server_default=text("'material'"))
    barcode: Mapped[str | None] = mapped_column(String)
    vat_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    expense_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    income_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    min_stock: Mapped[Decimal | None] = mapped_column(Numeric(15, 3))
    description: Mapped[str | None] = mapped_column(String)


class ItemMatchRule(Base):
    """Potrivirea confirmată: denumirea de pe factura furnizorului → bunul din nomenclator (și câte unități de evidență
    are o unitate a furnizorului, ex. 1 bax = 12 buc). La facturile următoare ale aceluiași furnizor se aplică singură."""

    __tablename__ = "item_match_rules"
    __table_args__ = (UniqueConstraint("organization_id", "counterparty_key", "source_key", name="uq_item_match_rules"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    # furnizorul (id-ul ca text) sau „*” pentru orice furnizor — un singur rând pe pereche, fără NULL în unicitate
    counterparty_key: Mapped[str] = mapped_column(String(40))
    source_key: Mapped[str] = mapped_column(String(300))  # denumirea de pe factură, normalizată
    stock_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_items.id"))
    factor: Mapped[Decimal] = mapped_column(Numeric(14, 4), server_default=text("1"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class StockDoc(Base):
    """Antetul actului de intrare (`intake`) sau de casare / decontare (`writeoff`); numărul, data, suma — în `documents`."""

    __tablename__ = "stock_docs"
    __table_args__ = (Index("ix_stock_docs_org_kind", "organization_id", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    kind: Mapped[str] = mapped_column(String)
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    invoice_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    unused_in_month: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    note: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))

    lines: Mapped[list["StockDocLine"]] = relationship(
        back_populates="doc", order_by="StockDocLine.position", cascade="all, delete-orphan"
    )


class StockDocLine(Base):
    __tablename__ = "stock_doc_lines"
    __table_args__ = (Index("ix_stock_doc_lines_doc", "stock_doc_id"), Index("ix_stock_doc_lines_item", "stock_item_id"))

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    stock_doc_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_docs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    stock_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_items.id"))
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(15, 3))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    deferred_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))

    doc: Mapped[StockDoc] = relationship(back_populates="lines")


class VerificationSettings(Base):
    """Pragurile și conturile verificărilor contabile (Setări); câmpurile lipsă din `accounts` iau valorile implicite."""

    __tablename__ = "verification_settings"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), unique=True)
    fixed_asset_threshold: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("12000"))
    stale_receivable_days: Mapped[int] = mapped_column(Integer, server_default=text("90"))
    stale_stock_days: Mapped[int] = mapped_column(Integer, server_default=text("90"))
    tolerance: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0.01"))
    accounts: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
