import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class Funder(Base):
    """Finanțatorul (ALDA, ERIX, INGRES...): analitica conturilor 537 / 425 / 243 se deschide pe el."""

    __tablename__ = "funders"
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    donor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("donors.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class FfxDocument(Base):
    """Antetul documentelor lotului: intrare de finanțare, trecere/vânzare valută, reevaluare,
    act de dare în exploatare, formare fond, amortizare lunară (kind)."""

    __tablename__ = "ffx_documents"
    __table_args__ = (Index("ix_ffx_documents_org_kind", "organization_id", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    kind: Mapped[str] = mapped_column(String)
    doc_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String, server_default=text("'posted'"))  # posted / cancelled
    funder_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("funders.id"))
    fixed_asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fixed_assets.id"))
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("bank_accounts.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    currency_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))  # suma în MDL (valoarea / totalul documentului)
    received_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))  # vânzare: MDL încasați efectiv
    book_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))  # vânzare: valoarea contabilă a valutei
    source_account: Mapped[str | None] = mapped_column(String)  # 537 / 425
    period_year: Mapped[int | None] = mapped_column(Integer)
    period_month: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))

    lines: Mapped[list["FfxDocumentLine"]] = relationship(
        back_populates="doc", order_by="FfxDocumentLine.position", cascade="all, delete-orphan"
    )


class FfxDocumentLine(Base):
    """Rândurile documentelor cu mai multe obiecte / finanțatori (amortizarea lunară, reevaluarea)."""

    __tablename__ = "ffx_document_lines"
    __table_args__ = (Index("ix_ffx_document_lines_doc", "ffx_document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    ffx_document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ffx_documents.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    fixed_asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fixed_assets.id"))
    funder_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("funders.id"))
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    description: Mapped[str] = mapped_column(String)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))

    doc: Mapped[FfxDocument] = relationship(back_populates="lines")
