"""Mijloace fixe și active nemateriale (lotul l4): documentele capitolului 8 din ghidul 1C.

`l4_documents` ține antetul oricărui document (intrare, acceptare, mișcare, modernizare, casare, inventariere,
operațiuni ANM); înregistrările contabile se scriu doar prin motor (`documents.id`), iar actele ffx
(dare în exploatare cu fond de imobilizări) sunt legate prin `ffx_document_id`.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class FaDocument(Base):
    __tablename__ = "l4_documents"
    __table_args__ = (
        Index("ix_l4_documents_org_kind", "organization_id", "kind"),
        Index("ix_l4_documents_asset", "fixed_asset_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str] = mapped_column(String)
    number: Mapped[str] = mapped_column(String)
    doc_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String, server_default=text("'posted'"))  # posted / cancelled / draft
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    ffx_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ffx_documents.id"))
    event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fixed_asset_events.id"))
    fixed_asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fixed_assets.id"))
    target_asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fixed_assets.id"))  # obiectul de construcție
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id"))
    funder_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("funders.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    department_from_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    department_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    person_from_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("persons.id"))
    person_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("persons.id"))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    credit_account: Mapped[str | None] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))

    lines: Mapped[list["FaDocumentLine"]] = relationship(
        back_populates="doc", order_by="FaDocumentLine.position", cascade="all, delete-orphan"
    )


class FaDocumentLine(Base):
    """Rândurile inventarierii (și ale actelor cu mai multe obiecte)."""

    __tablename__ = "l4_document_lines"
    __table_args__ = (Index("ix_l4_document_lines_doc", "l4_document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    l4_document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("l4_documents.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    fixed_asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fixed_assets.id"))
    description: Mapped[str] = mapped_column(String)
    book_cost: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    book_accumulated: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    found: Mapped[bool | None] = mapped_column(Boolean)  # NULL = necompletat, true = găsit, false = lipsă
    surplus: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # plus de inventar (fără fișă)
    surplus_value: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    actual_department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    actual_person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("persons.id"))
    actual_location: Mapped[str | None] = mapped_column(String)
    condition: Mapped[str | None] = mapped_column(String)  # bună / de reparat / uzată
    note: Mapped[str | None] = mapped_column(Text)

    doc: Mapped[FaDocument] = relationship(back_populates="lines")


class FaOutput(Base):
    """Volumul lunar de producție/utilizare pentru metoda proporțională cu volumul (unități de produs)."""

    __tablename__ = "l4_asset_output"
    __table_args__ = (UniqueConstraint("fixed_asset_id", "year", "month", name="uq_l4_asset_output"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    fixed_asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fixed_assets.id"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[Decimal] = mapped_column(Numeric(15, 3))


class FaCatalogGroup(Base):
    """Grupele din catalogul mijloacelor fixe, completate de entitate după textul oficial în vigoare (codul,
    denumirea, intervalul duratei de funcționare utilă în ani). Actul de dare în exploatare propune durata din grupă."""

    __tablename__ = "fa_catalog_groups"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_fa_catalog_groups_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    life_min_years: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    life_max_years: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    note: Mapped[str | None] = mapped_column(Text)
