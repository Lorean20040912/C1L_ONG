"""Variante salvate de raport (per utilizator) și marcajele „făcut” ale obligațiilor contabilului."""

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ReportVariant(Base):
    """Setările unui raport (perioadă, grupări, selecții...) salvate de un utilizator sub un nume."""

    __tablename__ = "l7_report_variants"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", "report_code", "name", name="uq_l7_report_variants_name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    report_code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    params: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class ObligationMark(Base):
    """Obligația fiscală (cod + început de perioadă) marcată de contabil ca îndeplinită."""

    __tablename__ = "obligation_marks"
    __table_args__ = (UniqueConstraint("organization_id", "code", "period_from", name="uq_obligation_marks"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    period_from: Mapped[date] = mapped_column(Date)
    done_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    note: Mapped[str | None] = mapped_column(String)
