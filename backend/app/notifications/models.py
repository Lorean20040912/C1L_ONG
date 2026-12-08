"""Notificări pe e-mail: preferințele fiecărui utilizator și jurnalul trimiterilor."""

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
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
    # amintire personală: „ia-ți salariul pentru luna X de la această firmă”, o dată pe lună, de la ziua `salary_day`
    salary_reminder: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    salary_day: Mapped[int] = mapped_column(Integer, server_default=text("5"), default=5)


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


# tipurile de evenimente din calendarul contabilului (în 1C: ВидыДействийКалендаря): depunere, plată, verificare, salariu
EVENT_KINDS = ("file", "pay", "check", "salary")
EVENT_PERIODICITIES = ("month", "quarter", "year")


class CalendarEventType(Base):
    """Tip de eveniment periodic. `organization_id` nul = tip standard (preîncărcat); un tip al organizației cu același
    `code` îl înlocuiește pe cel standard (inclusiv dezactivat)."""

    __tablename__ = "calendar_event_types"
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id"))
    code: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    periodicity: Mapped[str] = mapped_column(String)
    # formular din `report_forms` (ONG17, 5-CON, IPC21): termenele vin din calendarul raportărilor
    form_code: Mapped[str | None] = mapped_column(String)
    due_day: Mapped[int] = mapped_column(Integer, server_default=text("25"), default=25)
    # câte luni după sfârșitul perioadei cade termenul
    due_month_offset: Mapped[int] = mapped_column(Integer, server_default=text("1"), default=1)
    cumulative: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    # titlul ecranului din meniu care se deschide din eveniment (ex. „TVA12”, „Ordine de plată”)
    link_title: Mapped[str | None] = mapped_column(String)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    # regimurile fiscale cărora li se aplică (general, imm4, it_park; gol = tuturor)
    regimes: Mapped[str | None] = mapped_column(String)
    # termenul care cade în zi liberă se mută înapoi, pe ultima zi lucrătoare (situațiile financiare, MITP)
    shift_back: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)


class CalendarEvent(Base):
    __tablename__ = "calendar_events"
    __table_args__ = (
        UniqueConstraint("organization_id", "type_code", "period_from"),
        Index("ix_calendar_events_org_due", "organization_id", "due_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    type_code: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    periodicity: Mapped[str] = mapped_column(String)
    period_from: Mapped[date] = mapped_column(Date)
    period_to: Mapped[date] = mapped_column(Date)
    # termenul nominal; cel efectiv (mutat din zilele nelucrătoare) se calculează la citire
    due_date: Mapped[date] = mapped_column(Date)
    cumulative: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    form_code: Mapped[str | None] = mapped_column(String)
    link_title: Mapped[str | None] = mapped_column(String)
    calendar_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("reporting_calendar.id", ondelete="SET NULL"))
    done_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    shift_back: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)


class CalendarEventSubscription(Base):
    """„Amintește-mi”: abonarea unui utilizator la un eveniment (în 1C: registrul СобытияКалендаря)."""

    __tablename__ = "calendar_event_subscriptions"
    __table_args__ = (UniqueConstraint("event_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calendar_events.id", ondelete="CASCADE"))
    days_before: Mapped[int] = mapped_column(Integer, server_default=text("3"), default=3)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, server_default=text("now()"))


class Holiday(Base):
    """Zile nelucrătoare. `is_working = true` anulează o zi liberă (ex. sâmbătă lucrată în locul unei zile mutate)."""

    __tablename__ = "holidays"
    __table_args__ = (UniqueConstraint("organization_id", "day"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id"))
    day: Mapped[date] = mapped_column(Date)
    name: Mapped[str] = mapped_column(String)
    is_working: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
