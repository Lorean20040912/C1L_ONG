import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class OperationTemplate(Base):
    """Operațiune tipizată (șablon): rânduri {debit, credit, amount?, description?} cu coduri de conturi."""

    __tablename__ = "operation_templates"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(Text)
    lines: Mapped[list] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class ManualOperation(Base):
    """Jurnalul operațiunilor introduse manual: manual / șablon / stornare / TVA / certificat de decontare."""

    __tablename__ = "manual_operations"
    __table_args__ = (Index("ix_manual_operations_org_kind", "organization_id", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    kind: Mapped[str] = mapped_column(String)
    doc_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    status: Mapped[str] = mapped_column(String, server_default=text("'posted'"))  # posted / cancelled
    storno_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("manual_operations.id"))
    template_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operation_templates.id"))
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id"))
    basis: Mapped[str | None] = mapped_column(Text)  # temeiul certificatului de decontare
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class VatInvoice(Base):
    """Factura fiscală primită / emisă (registrul TVA): baza pentru cărțile de achiziții / vânzări."""

    __tablename__ = "vat_invoices"
    __table_args__ = (Index("ix_vat_invoices_org_date", "organization_id", "issue_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))  # documentul de înregistrare TVA
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))  # factura / vânzarea
    direction: Mapped[str] = mapped_column(String)  # received / issued
    kind: Mapped[str] = mapped_column(String)  # regular / advance / advance_applied / exempt
    series: Mapped[str | None] = mapped_column(String)
    number: Mapped[str] = mapped_column(String)
    issue_date: Mapped[date] = mapped_column(Date)
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id"))
    base: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), server_default=text("0"))
    vat_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    common_use: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # achiziție cu folosire mixtă
    tax_period: Mapped[date | None] = mapped_column(Date)  # prima zi a lunii declarației TVA12 (NULL = luna datei eliberării)
    status: Mapped[str] = mapped_column(String, server_default=text("'draft'"))  # draft / posted / cancelled
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class VatSettlement(Base):
    """Reglementarea TVA pe lună: sumele pentru declarație și ajustarea proporțională."""

    __tablename__ = "vat_settlements"
    __table_args__ = (UniqueConstraint("organization_id", "year", "month"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    status: Mapped[str] = mapped_column(String, server_default=text("'closed'"))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class WriteoffItem(Base):
    """Obiecte casate liniar lunar: OMVSD, anvelope/baterii, ANM, cheltuieli anticipate."""

    __tablename__ = "writeoff_items"
    __table_args__ = (Index("ix_writeoff_items_org_kind", "organization_id", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str] = mapped_column(String)  # omvsd / tire / anm / deferred
    name: Mapped[str] = mapped_column(String)
    cost: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    start_date: Mapped[date] = mapped_column(Date)
    months: Mapped[int] = mapped_column(Integer)
    asset_account: Mapped[str] = mapped_column(String)  # contul creditat (stoc / uzură / cheltuială anticipată)
    expense_account: Mapped[str] = mapped_column(String)
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    note: Mapped[str | None] = mapped_column(Text)


class YearCloseRun(Base):
    __tablename__ = "year_close_runs"
    __table_args__ = (UniqueConstraint("organization_id", "year"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    year: Mapped[int] = mapped_column(Integer)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    status: Mapped[str] = mapped_column(String, server_default=text("'done'"))  # done / reverted
    result: Mapped[dict | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
