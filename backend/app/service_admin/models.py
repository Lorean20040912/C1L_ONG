"""Lotul L8: informații despre organizație, parametri, setări personale și service/administrare (ghid 1C cap. 2, 3, 12)."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_UUID_PK = dict(primary_key=True, server_default=text("gen_random_uuid()"))
def _ORG():
    return ForeignKey("organizations.id")


class OrganizationProfile(Base):
    """Rechizitele organizației (1C 3.1): adrese, contacte, registrare, conturi bancare principale."""

    __tablename__ = "organization_profiles"

    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG(), primary_key=True)
    short_name: Mapped[str | None] = mapped_column(String)
    legal_address: Mapped[str | None] = mapped_column(String)
    actual_address: Mapped[str | None] = mapped_column(String)
    phone: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    website: Mapped[str | None] = mapped_column(String)
    registration_date: Mapped[date | None] = mapped_column(Date)
    registration_number: Mapped[str | None] = mapped_column(String)
    registration_authority: Mapped[str | None] = mapped_column(String)
    main_bank_account: Mapped[str | None] = mapped_column(String)
    logo_note: Mapped[str | None] = mapped_column(String)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class ContactInfoType(Base):
    """Tipurile informațiilor de contact (12.1.2)."""

    __tablename__ = "contact_info_types"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # address | phone | email | web | other
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class ContactInfo(Base):
    __tablename__ = "contact_infos"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    owner_kind: Mapped[str] = mapped_column(String)  # organization | counterparty | person
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID)
    type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contact_info_types.id"))
    value: Mapped[str] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(String)


class ExtraPropertyDef(Base):
    """Rechizite și informații suplimentare (12.1.3): proprietăți definite de utilizator."""

    __tablename__ = "extra_property_defs"
    __table_args__ = (UniqueConstraint("organization_id", "target", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    target: Mapped[str] = mapped_column(String)  # organization | counterparty | person | grant
    name: Mapped[str] = mapped_column(String)
    value_type: Mapped[str] = mapped_column(String, server_default=text("'text'"))  # text | number | date | bool
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class ExtraPropertyValue(Base):
    __tablename__ = "extra_property_values"
    __table_args__ = (UniqueConstraint("def_id", "owner_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    def_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("extra_property_defs.id", ondelete="CASCADE"))
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID)
    value: Mapped[str | None] = mapped_column(String)


class AccountingParams(Base):
    """Parametrii de contabilizare (3.3) și opțiunile on/off ale organizației."""

    __tablename__ = "accounting_params"

    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG(), primary_key=True)
    params: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    options: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class UserPref(Base):
    """Setări personale (3.8, 12.3.2): ordinea coloanelor, filtre salvate, valori implicite etc."""

    __tablename__ = "user_prefs"
    __table_args__ = (UniqueConstraint("user_id", "organization_id", "scope", "key", postgresql_nulls_not_distinct=True),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    organization_id: Mapped[uuid.UUID | None] = mapped_column(_ORG())
    scope: Mapped[str] = mapped_column(String)  # general | columns | filters | defaults
    key: Mapped[str] = mapped_column(String)
    value: Mapped[dict | list | str | int | bool | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class DirectoryItem(Base):
    """Directoare simple (3.6): unități de măsură, funcții, bănci, tipuri de documente etc."""

    __tablename__ = "directory_items"
    __table_args__ = (UniqueConstraint("organization_id", "directory", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    directory: Mapped[str] = mapped_column(String)
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    attrs: Mapped[dict | None] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class DeletionMark(Base):
    """Marcajul „de șters” al obiectelor din cataloage (12.2.1), fără a atinge tabelele lor."""

    __tablename__ = "deletion_marks"
    __table_args__ = (UniqueConstraint("organization_id", "entity_table", "entity_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    entity_table: Mapped[str] = mapped_column(String)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID)
    label: Mapped[str | None] = mapped_column(String)
    marked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    marked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class ModificationBan(Base):
    """Data interzicerii modificării datelor (12.2.4): pe organizație (user_id nul) sau pe utilizator."""

    __tablename__ = "modification_bans"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", postgresql_nulls_not_distinct=True),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    ban_date: Mapped[date | None] = mapped_column(Date)  # nul = fără interdicție (excepție pentru utilizator)
    note: Mapped[str | None] = mapped_column(String)
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    set_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class BackgroundJob(Base):
    """Sarcini de fundal (12.2.7): rulări înregistrate cu stare și rezultat."""

    __tablename__ = "background_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    kind: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"))  # pending|running|done|failed
    params: Mapped[dict | None] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class RoutineJob(Base):
    """Sarcini de reglementare: pornite / oprite pe organizație, cu interval."""

    __tablename__ = "routine_jobs"
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    code: Mapped[str] = mapped_column(String)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    interval_minutes: Mapped[int] = mapped_column(Integer, server_default=text("1440"))
    last_run_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    last_status: Mapped[str | None] = mapped_column(String)
    last_message: Mapped[str | None] = mapped_column(String)


class ActiveSession(Base):
    """Utilizatori activi (12.2.9)."""

    __tablename__ = "active_sessions"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", "session_key"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    session_key: Mapped[str] = mapped_column(String)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))
    last_seen_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))
    ip_address: Mapped[str | None] = mapped_column(String)
    user_agent: Mapped[str | None] = mapped_column(String)
    current_screen: Mapped[str | None] = mapped_column(String)
    ended_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class OrgLock(Base):
    """Blocarea activității utilizatorilor (12.2.10): accesul întrerupt pentru întreținere."""

    __tablename__ = "org_locks"

    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG(), primary_key=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    message: Mapped[str | None] = mapped_column(String)
    unlock_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    locked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    locked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)


class MemberBlock(Base):
    """Utilizator blocat în organizație (fără a-i șterge contul sau apartenența)."""

    __tablename__ = "member_blocks"
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    reason: Mapped[str | None] = mapped_column(String)
    blocked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    blocked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class AccessRight(Base):
    """Drepturile (12.3.1): suprascrieri ale matricei implicite, pe rol sau pe utilizator."""

    __tablename__ = "access_rights"
    __table_args__ = (UniqueConstraint("organization_id", "subject_kind", "subject", "permission"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    subject_kind: Mapped[str] = mapped_column(String)  # role | user
    subject: Mapped[str] = mapped_column(String)  # codul rolului sau id-ul utilizatorului
    permission: Mapped[str] = mapped_column(String)
    allowed: Mapped[bool] = mapped_column(Boolean)


class PrintTemplate(Base):
    """Machete ale formularelor de tipar (12.6.1)."""

    __tablename__ = "print_templates"
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    doc_type: Mapped[str] = mapped_column(String)
    body: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class ReportVariant(Base):
    """Variante de rapoarte (12.6.3): setări salvate, personale sau comune."""

    __tablename__ = "report_variants"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))  # nul = comună
    report_code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    settings: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class SyncNode(Base):
    """Setări de sincronizare a datelor (12.7): nod / plan de schimb."""

    __tablename__ = "sync_nodes"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # file_exchange | onec | api
    direction: Mapped[str] = mapped_column(String, server_default=text("'both'"))  # send | receive | both
    endpoint: Mapped[str | None] = mapped_column(String)
    object_filter: Mapped[dict | None] = mapped_column(JSONB)
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    last_sync_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    last_status: Mapped[str | None] = mapped_column(String)


class SyncLog(Base):
    __tablename__ = "sync_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sync_nodes.id", ondelete="CASCADE"))
    direction: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    stats: Mapped[dict | None] = mapped_column(JSONB)
    message: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class BaseBackup(Base):
    """Copia de rezervă a bazei organizației (12.2.5), păstrată comprimat."""

    __tablename__ = "base_backups"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    kind: Mapped[str] = mapped_column(String)  # manual | pre_restore | pre_convolution
    filename: Mapped[str] = mapped_column(String)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    tables_count: Mapped[int] = mapped_column(Integer)
    rows_count: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


class YearClosing(Base):
    """Convoluția bazei (12.5): anii închiși definitiv, cu soldurile reportate."""

    __tablename__ = "year_closings"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_UUID_PK)
    organization_id: Mapped[uuid.UUID] = mapped_column(_ORG())
    closed_up_to: Mapped[date] = mapped_column(Date)
    backup_id: Mapped[uuid.UUID | None] = mapped_column(UUID)
    stats: Mapped[dict | None] = mapped_column(JSONB)
    performed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    performed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, server_default=text("now()"))


_ = Decimal  # rezervat pentru câmpuri numerice viitoare
