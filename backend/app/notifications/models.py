"""Notificări pe e-mail: preferințele fiecărui utilizator și jurnalul trimiterilor."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

# stările jurnalului: în coadă → trimis | reîncercare (după o eroare, încă în limita încercărilor) | eșuat
LOG_STATUSES = ("queued", "sent", "retry", "failed")


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    days_before: Mapped[int] = mapped_column(Integer, server_default=text("3"), default=3)
    daily_digest: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    notify_tasks: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    notify_calendar: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    notify_assignment: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)


class NotificationLog(Base):
    __tablename__ = "notification_log"
    __table_args__ = (
        # deduplicare: același eveniment nu se trimite de două ori aceluiași destinatar
        UniqueConstraint("organization_id", "recipient", "event_key"),
        Index("ix_notification_log_status_next", "status", "next_attempt_at"),
        Index("ix_notification_log_org_created", "organization_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    recipient: Mapped[str] = mapped_column(String)
    event_key: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    subject: Mapped[str] = mapped_column(String)
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, server_default=text("'queued'"), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, server_default=text("now()"))
    sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    next_attempt_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
