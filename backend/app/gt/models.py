import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class GtMember(Base):
    """Membrul gospodăriei țărănești (de fermier), cu cota-parte la venit (Legea 171/2016)."""

    __tablename__ = "gt_members"
    __table_args__ = (Index("ix_gt_members_org", "organization_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    full_name: Mapped[str] = mapped_column(String)
    idnp: Mapped[str | None] = mapped_column(String(13))
    role: Mapped[str] = mapped_column(String, server_default=text("'member'"))
    share_percent: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    joined_on: Mapped[date] = mapped_column(Date)
    left_on: Mapped[date | None] = mapped_column(Date)
    iban: Mapped[str | None] = mapped_column(String)


class GtHarvest(Base):
    """Recolta / producția obținută (cultura, parcela, cantitatea)."""

    __tablename__ = "gt_harvests"
    __table_args__ = (Index("ix_gt_harvests_org_date", "organization_id", "harvest_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    harvest_date: Mapped[date] = mapped_column(Date)
    crop: Mapped[str] = mapped_column(String)
    plot: Mapped[str | None] = mapped_column(String)
    area_ha: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    quantity: Mapped[Decimal] = mapped_column(Numeric(15, 3))
    unit: Mapped[str] = mapped_column(String, server_default=text("'kg'"))
    note: Mapped[str | None] = mapped_column(String)
