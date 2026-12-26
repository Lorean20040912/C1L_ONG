"""Registrul obiectelor impozabile pentru taxele locale (clădiri, terenuri).

Cotele nu sunt fixate în cod: le stabilește consiliul local și se introduc pe obiect.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy import Integer
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class LocalTaxObject(Base):
    __tablename__ = "local_tax_objects"
    __table_args__ = (
        Index("ix_local_tax_objects_org", "organization_id", "kind"),
        CheckConstraint("kind IN ('building','land')", name="ck_local_tax_objects_kind"),
        CheckConstraint("taxable_value >= 0 AND rate_pct >= 0", name="ck_local_tax_objects_nonneg"),
        CheckConstraint("owned_to IS NULL OR owned_to >= owned_from", name="ck_local_tax_objects_dates"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str] = mapped_column(String)  # building / land
    name: Mapped[str] = mapped_column(String)
    cadastral_no: Mapped[str | None] = mapped_column(String)
    address: Mapped[str | None] = mapped_column(String)
    cuatm: Mapped[str | None] = mapped_column(String)
    area_m2: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    taxable_value: Mapped[Decimal] = mapped_column(Numeric(15, 2))  # valoarea estimată / evaluată (baza impozabilă)
    rate_pct: Mapped[Decimal] = mapped_column(Numeric(7, 4))  # cota stabilită de consiliul local
    owned_from: Mapped[date] = mapped_column(Date)
    owned_to: Mapped[date | None] = mapped_column(Date)
    exempt: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    exemption_note: Mapped[str | None] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(String)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class LocalFeeDoc(Base):
    """Document „Taxe locale” (1C МестныеСборы): calculul taxelor pe semestru; alimentează declarația TL13."""

    __tablename__ = "local_fee_docs"
    __table_args__ = (
        Index("ix_local_fee_docs_org", "organization_id", "year", "semester"),
        CheckConstraint("semester IN (1,2)", name="ck_local_fee_docs_semester"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    year: Mapped[int] = mapped_column(Integer)
    semester: Mapped[int] = mapped_column(Integer)
    doc_date: Mapped[date] = mapped_column(Date)
    lines: Mapped[list] = mapped_column(JSONB)  # code, qty, rate, facilities, facilities_local, expense_account, tax_account
    total: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    posted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
