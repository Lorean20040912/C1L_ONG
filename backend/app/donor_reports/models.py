"""Raportul către finanțator: antet, rânduri (plăți repartizate pe liniile de buget) și fișiere adăugate."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class DonorReport(Base):
    __tablename__ = "donor_reports"
    __table_args__ = (UniqueConstraint("grant_id", "number", name="uq_donor_reports_grant_number"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id"))
    number: Mapped[int] = mapped_column(Integer)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    report_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String, server_default=text("'draft'"))
    template: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    template_name: Mapped[str | None] = mapped_column(String)
    settings: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class DonorReportRow(Base):
    __tablename__ = "donor_report_rows"
    __table_args__ = (Index("ix_donor_report_rows_report", "report_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("donor_reports.id", ondelete="CASCADE"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    pay_date: Mapped[date | None] = mapped_column(Date)
    pay_doc: Mapped[str | None] = mapped_column(String)
    docs_text: Mapped[str | None] = mapped_column(Text)
    payee: Mapped[str | None] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(Text)
    amount_mdl: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    tranche_no: Mapped[int | None] = mapped_column(Integer)
    rate_mode: Mapped[str | None] = mapped_column(String)  # None = din tranșe (automat); "tranche" = tranșa aleasă; "rate" = curs scris
    kind: Mapped[str | None] = mapped_column(String)  # salary / income_tax / cnam / cnas / invoice / payment / manual
    source_key: Mapped[str | None] = mapped_column(String)
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    doc_ids: Mapped[list | None] = mapped_column(JSONB)  # documentele confirmative (factura, ordinul…)
    flags: Mapped[list | None] = mapped_column(JSONB)
    edited: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    excluded: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class DonorReportFile(Base):
    __tablename__ = "donor_report_files"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("donor_reports.id", ondelete="CASCADE"))
    row_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("donor_report_rows.id", ondelete="CASCADE"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    file_name: Mapped[str] = mapped_column(String)
    mime_type: Mapped[str | None] = mapped_column(String)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
