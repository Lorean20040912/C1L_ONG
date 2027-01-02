import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))
_NOW = dict(server_default=text("now()"))


class StorageConnection(Base):
    """Conexiunea de stocare a organizației (schema.dbml `storage_connections`; coloanele de după `last_sync_at` sunt adaosuri)."""

    __tablename__ = "storage_connections"
    __table_args__ = (CheckConstraint("provider IN ('local','google_drive')", name="ck_storage_connections_provider"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    provider: Mapped[str] = mapped_column(String)  # local / google_drive
    name: Mapped[str] = mapped_column(String)
    root_path: Mapped[str | None] = mapped_column(String)  # ID folder / unitate partajată Drive; subfolder local
    credentials_enc: Mapped[str | None] = mapped_column(Text)  # refresh token OAuth, criptat (app/core/crypto.py)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    is_default: Mapped[bool | None] = mapped_column(Boolean, server_default=text("false"))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auth_mode: Mapped[str | None] = mapped_column(String)  # service_account / oauth (doar Drive)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_check_message: Mapped[str | None] = mapped_column(Text)
    layout: Mapped[str | None] = mapped_column(String)  # gol = pe lună (ca până acum); project = proiect / linie, an / fel


class StoredFile(Base):
    """Legătura document / extras → fișierul din stocarea externă (stare: pending / uploaded / error)."""

    __tablename__ = "stored_files"
    __table_args__ = (
        CheckConstraint("status IN ('pending','uploaded','error')", name="ck_stored_files_status"),
        CheckConstraint("document_id IS NOT NULL OR bank_import_id IS NOT NULL", name="ck_stored_files_target"),
        Index("ix_stored_files_org_status", "organization_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    connection_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("storage_connections.id", ondelete="SET NULL"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"), unique=True)
    bank_import_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("bank_imports.id"), unique=True)
    file_name: Mapped[str | None] = mapped_column(String)
    mime_type: Mapped[str | None] = mapped_column(String)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    content: Mapped[bytes | None] = mapped_column(LargeBinary)  # păstrat până la încărcare, apoi șters
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    remote_id: Mapped[str | None] = mapped_column(String)
    remote_url: Mapped[str | None] = mapped_column(String)
    remote_path: Mapped[str | None] = mapped_column(Text)  # unde se află acum în stocare
    desired_path: Mapped[str | None] = mapped_column(Text)  # unde trebuie să fie (grant / linie / lună actuale)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), **_NOW)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), **_NOW)
