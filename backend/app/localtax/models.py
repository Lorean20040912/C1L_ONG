"""Registrul obiectelor impozabile pentru taxele locale (clădiri, terenuri).

Cotele nu sunt fixate în cod: le stabilește consiliul local și se introduc pe obiect.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, SmallInteger, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class LocalTaxObject(Base):
    __tablename__ = "local_tax_objects"
    __table_args__ = (
        Index("ix_local_tax_objects_org", "organization_id", "kind"),
        CheckConstraint("kind IN ('building','land')", name="ck_local_tax_objects_kind"),
        CheckConstraint("taxable_value >= 0 AND rate_pct >= 0", name="ck_local_tax_objects_nonneg"),
        CheckConstraint("bij_row IS NULL OR bij_row BETWEEN 1 AND 7", name="ck_local_tax_objects_bij_row"),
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
    bij_row: Mapped[int | None] = mapped_column(SmallInteger)  # rândul BIJ17 (1–7)
    bonitate: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    rate_per_ha: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # lei/ha, pentru terenuri (R1–R3)
    relief: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"), nullable=False)
    relief_code: Mapped[str | None] = mapped_column(String)
    exempt: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    exemption_note: Mapped[str | None] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(String)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class LocalTaxLevy(Base):
    """Linie a dării de seamă TL13: taxă locală pe trimestru (bază × cotă − înlesniri)."""

    __tablename__ = "local_tax_levies"
    __table_args__ = (
        Index("ix_local_tax_levies_org", "organization_id", "period_from"),
        CheckConstraint("base >= 0 AND rate >= 0 AND relief >= 0 AND local_part >= 0", name="ck_local_tax_levies_nonneg"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    period_from: Mapped[date] = mapped_column(Date)  # începutul trimestrului
    code: Mapped[str] = mapped_column(String)  # codul bugetar al taxei
    base: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    rate: Mapped[Decimal] = mapped_column(Numeric(15, 4))
    relief: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    local_part: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))  # col. 10: inclusiv autorități locale
    cuatm: Mapped[str | None] = mapped_column(String)
    subdivision: Mapped[str | None] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
