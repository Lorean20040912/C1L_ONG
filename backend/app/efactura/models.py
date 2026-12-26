"""Mesajele e-Factura (SFS) legate de facturi."""

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class EfacturaMessage(Base):
    __tablename__ = "efactura_messages"
    __table_args__ = (UniqueConstraint("organization_id", "efactura_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    direction: Mapped[str] = mapped_column(String)  # received / sent
    efactura_id: Mapped[str] = mapped_column(String)
    status: Mapped[str | None] = mapped_column(String)  # draft / sent / signed / accepted / rejected
    payload_xml: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id"))  # clientul (la prestări multi-contrapartidă)
    synced_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class EfacturaApiSettings(Base):
    """Utilizatorul API e-Factura al organizației (parola criptată) și starea sincronizării zilnice."""

    __tablename__ = "efactura_api_settings"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    username: Mapped[str] = mapped_column(String)
    password_enc: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(String, server_default=text("'https://efactura-api.sfs.md/Service.svc'"))
    auto_sync: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    last_status: Mapped[str | None] = mapped_column(String)
    last_error: Mapped[str | None] = mapped_column(Text)
    synced_until: Mapped[date | None] = mapped_column(Date)
