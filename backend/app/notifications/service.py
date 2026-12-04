"""Notificări pe e-mail: evenimente (sarcini, termene de raportare, atribuiri), coadă, deduplicare, reîncercări."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth.deps import POSTING_ROLES
from app.auth.models import OrganizationMember, User
from app.core.config import get_settings
from app.notifications import templates
from app.notifications.mailer import MailError, send_email, smtp_configured
from app.notifications.models import NotificationLog, NotificationPreference
from app.regulated.models import ReportForm, ReportingCalendar, TaxReport
from app.regulated.service import calendar_status, sync_calendar
from app.tasks.models import Task
from app.workspaces.models import Organization

# termenele de raportare restante mai vechi de atât nu se mai notifică (ca fereastra sarcinilor din calendar)
OVERDUE_HORIZON_DAYS = 60
BACKOFF_MINUTES = 5  # după eșecul n: 5 · 4^(n-1) minute (5, 20, 80, ...)


@dataclass
class Item:
    key: str  # cheia de deduplicare a evenimentului
    kind: str
    subject: str
    body: str
    line: str  # rândul din rezumatul zilnic


def get_preference(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID) -> NotificationPreference | None:
    return db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.organization_id == organization_id, NotificationPreference.user_id == user_id
        )
    )


def queue_message(
    db: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID | None, recipient: str, key: str, kind: str,
    subject: str, body: str,
) -> uuid.UUID | None:  # fmt: skip
    """Adaugă mesajul în jurnal (stare `queued`); întoarce None dacă același eveniment a fost deja pus în coadă."""
    stmt = (
        insert(NotificationLog)
        .values(
            organization_id=organization_id, user_id=user_id, recipient=recipient, event_key=key, kind=kind,
            subject=subject[:300], body=body, status="queued", attempts=0,
        )  # fmt: skip
        .on_conflict_do_nothing(index_elements=["organization_id", "recipient", "event_key"])
        .returning(NotificationLog.id)
    )
    return db.scalar(stmt)


def _week(today: date) -> str:
    iso = today.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _items_for_user(
    db: Session, org: Organization, user_id: uuid.UUID, role, pref: NotificationPreference, today: date,
    calendar_rows: list,
) -> list[Item]:  # fmt: skip
    limit = today + timedelta(days=pref.days_before)
    items: list[Item] = []
    if pref.notify_tasks:
        tasks = db.scalars(
            select(Task).where(
                Task.organization_id == org.id, Task.owner_user_id == user_id, Task.status.in_(("open", "overdue")),
                Task.calendar_id.is_(None), Task.due_date <= limit,
            ).order_by(Task.due_date)
        )  # fmt: skip
        for t in tasks:
            overdue = t.due_date < today
            key = f"task:{t.id}:{t.due_date}:" + (f"overdue:{_week(today)}" if overdue else "soon")
            subject, body = templates.task_reminder(org.name, t.title, t.due_date, today)
            items.append(Item(key, "task_overdue" if overdue else "task_due", subject, body,
                              f"{t.title} — termen {t.due_date:%d.%m.%Y}, {templates._when(t.due_date, today)}"))  # fmt: skip
    if pref.notify_calendar and role in POSTING_ROLES:
        for row, form in calendar_rows:
            if row.due_date > limit:
                continue
            overdue = row.due_date < today
            key = f"cal:{row.id}:" + (f"overdue:{_week(today)}" if overdue else "soon")
            subject, body = templates.calendar_reminder(org.name, form.code, row.period_from, row.period_to, row.due_date, today)
            items.append(Item(key, "calendar_overdue" if overdue else "calendar_due", subject, body,
                              f"{form.code} pentru {row.period_from:%m.%Y} — termen {row.due_date:%d.%m.%Y}, {templates._when(row.due_date, today)}"))  # fmt: skip
    return items


def scan_organization(db: Session, org: Organization, today: date) -> list[uuid.UUID]:
    """Pune în coadă mesajele scadente ale organizației; întoarce ID-urile mesajelor noi."""
    prefs = db.execute(
        select(NotificationPreference, OrganizationMember.role, User.email)
        .join(OrganizationMember, (OrganizationMember.user_id == NotificationPreference.user_id) & (OrganizationMember.organization_id == org.id))
        .join(User, User.id == NotificationPreference.user_id)
        .where(NotificationPreference.organization_id == org.id, NotificationPreference.enabled.is_(True), User.is_active.is_not(False))
    ).all()  # fmt: skip
    if not prefs:
        return []
    sync_calendar(db, org, today)
    calendar_rows = [
        (row, form)
        for row, form, report_status in db.execute(
            select(ReportingCalendar, ReportForm, TaxReport.status)
            .join(ReportForm, ReportForm.id == ReportingCalendar.form_id)
            .outerjoin(TaxReport, TaxReport.id == ReportingCalendar.tax_report_id)
            .where(ReportingCalendar.organization_id == org.id, ReportingCalendar.due_date >= today - timedelta(days=OVERDUE_HORIZON_DAYS))
        )
        if calendar_status(row, report_status, today) != "submitted"
    ]  # fmt: skip
    created: list[uuid.UUID] = []
    for pref, role, email in prefs:
        items = _items_for_user(db, org, pref.user_id, role, pref, today, calendar_rows)
        if not items:
            continue
        if pref.daily_digest:
            subject, body = templates.digest(org.name, [i.line for i in items], today)
            batch = [(f"digest:{today}", "digest", subject, body)]
        else:
            batch = [(i.key, i.kind, i.subject, i.body) for i in items]
        for key, kind, subject, body in batch:
            log_id = queue_message(
                db, organization_id=org.id, user_id=pref.user_id, recipient=email, key=key, kind=kind, subject=subject, body=body
            )  # fmt: skip
            if log_id:
                created.append(log_id)
    db.flush()
    return created


def due_for_delivery(db: Session, now: datetime | None = None) -> list[uuid.UUID]:
    now = now or datetime.now()
    return list(
        db.scalars(
            select(NotificationLog.id)
            .where(
                NotificationLog.status.in_(("queued", "retry")),
                (NotificationLog.next_attempt_at.is_(None)) | (NotificationLog.next_attempt_at <= now),
            )
            .order_by(NotificationLog.created_at)
        )
    )


def deliver(db: Session, log_id: uuid.UUID, now: datetime | None = None) -> NotificationLog | None:
    """O încercare de trimitere. Succes → `sent`; eroare → `retry` cu pauză crescătoare, apoi `failed`
    după `notifications_max_attempts` încercări. Un mesaj deja trimis/eșuat nu se mai atinge."""
    now = now or datetime.now()
    row = db.scalar(select(NotificationLog).where(NotificationLog.id == log_id).with_for_update(skip_locked=True))
    if row is None or row.status not in ("queued", "retry"):
        return row
    if row.next_attempt_at is not None and row.next_attempt_at > now:
        return row
    row.attempts += 1
    try:
        send_email(row.recipient, row.subject, row.body)
    except MailError as exc:
        row.error = str(exc)
        if row.attempts >= get_settings().notifications_max_attempts:
            row.status, row.next_attempt_at = "failed", None
        else:
            row.status = "retry"
            row.next_attempt_at = now + timedelta(minutes=BACKOFF_MINUTES * 4 ** (row.attempts - 1))
    else:
        row.status, row.error, row.sent_at, row.next_attempt_at = "sent", None, now, None
    db.commit()
    return row


def send_test(db: Session, org: Organization, user: User) -> NotificationLog:
    """Mesaj de test către adresa utilizatorului, trimis imediat (pentru ca rezultatul să se vadă pe ecran)."""
    subject, body = templates.test_message(org.name, user.full_name)
    log_id = queue_message(
        db, organization_id=org.id, user_id=user.id, recipient=user.email, key=f"test:{uuid.uuid4()}", kind="test",
        subject=subject, body=body,
    )  # fmt: skip
    db.commit()
    return deliver(db, log_id)


def notify_assignment(db: Session, org: Organization, task: Task, assignee: User, by: User) -> uuid.UUID | None:
    """Mesaj la atribuirea sarcinii, dacă destinatarul are notificările active; întoarce ID-ul de pus în coadă."""
    if not smtp_configured():
        return None
    pref = get_preference(db, org.id, assignee.id)
    if pref is None or not pref.enabled or not pref.notify_assignment or assignee.id == by.id:
        return None
    subject, body = templates.assignment(org.name, task.title, task.due_date, by.full_name)
    return queue_message(
        db, organization_id=org.id, user_id=assignee.id, recipient=assignee.email,
        key=f"assign:{task.id}:{assignee.id}:{datetime.now():%Y%m%d%H%M%S}", kind="assignment", subject=subject, body=body,
    )  # fmt: skip
