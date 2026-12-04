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
from app.notifications.calendar_service import EventView, event_views, sync_events
from app.notifications.models import CalendarEventSubscription, NotificationLog, NotificationPreference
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


def _event_item(org: Organization, v: EventView, today: date, key: str) -> Item:
    ev = v.event
    where = f"{ev.link_title} (perioada {ev.period_from:%m.%Y})" if ev.link_title else ""
    subject, body = templates.event_reminder(
        org.name, ev.title, ev.period_from, ev.period_to, ev.due_date, v.effective, today, where,
        get_settings().app_base_url, ev.cumulative,
    )  # fmt: skip
    overdue = v.effective < today
    return Item(key, "calendar_overdue" if overdue else "calendar_due", subject, body,
                f"{ev.title} ({ev.period_from:%m.%Y}) — termen {v.effective:%d.%m.%Y}, {templates._when(v.effective, today)}")  # fmt: skip


def _items_for_user(
    db: Session, org: Organization, user_id: uuid.UUID, role, pref: NotificationPreference | None, today: date,
    events: list[EventView], subs: dict[uuid.UUID, CalendarEventSubscription],
) -> list[Item]:  # fmt: skip
    items: list[Item] = []
    # abonările pe eveniment („Amintește-mi”): un singur mesaj, când se ajunge la data amintirii; nu se repetă
    for v in events:
        sub = subs.get(v.event.id)
        if sub and v.state != "done" and today >= v.effective - timedelta(days=sub.days_before):
            items.append(_event_item(org, v, today, f"evsub:{v.event.id}:{user_id}"))
    if pref is not None and pref.salary_reminder and today.day >= pref.salary_day:
        py, pm = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)  # salariul lunii precedente
        subject, body = templates.salary_reminder(org.name, pm, py)
        items.append(Item(f"salary:{py}-{pm:02d}", "salary_reminder", subject, body, f"Ia-ți salariul pentru {templates.MONTHS[pm - 1]} {py}"))
    if pref is None or not pref.enabled:
        return items
    limit = today + timedelta(days=pref.days_before)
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
        for v in events:
            if v.state == "done" or v.event.id in subs or v.effective > limit:
                continue
            overdue = v.effective < today
            items.append(_event_item(org, v, today, f"cal:{v.event.id}:" + (f"overdue:{_week(today)}" if overdue else "soon")))
    return items


def scan_organization(db: Session, org: Organization, today: date) -> list[uuid.UUID]:
    """Pune în coadă mesajele scadente ale organizației; întoarce ID-urile mesajelor noi."""
    members = {
        uid: (email, role)
        for uid, email, role in db.execute(
            select(User.id, User.email, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == org.id, User.is_active.is_not(False))
        )
    }  # fmt: skip
    prefs = {p.user_id: p for p in db.scalars(select(NotificationPreference).where(NotificationPreference.organization_id == org.id))}
    subs_by_user: dict[uuid.UUID, dict[uuid.UUID, CalendarEventSubscription]] = {}
    for sub in db.scalars(select(CalendarEventSubscription).where(CalendarEventSubscription.organization_id == org.id)):
        subs_by_user.setdefault(sub.user_id, {})[sub.event_id] = sub
    users = [u for u in members if (prefs.get(u) and (prefs[u].enabled or prefs[u].salary_reminder)) or u in subs_by_user]
    if not users:
        return []
    sync_events(db, org, today)
    events = event_views(db, org.id, today)
    created: list[uuid.UUID] = []
    for uid in users:
        email, role = members[uid]
        pref = prefs.get(uid)
        items = _items_for_user(db, org, uid, role, pref, today, events, subs_by_user.get(uid, {}))
        if not items:
            continue
        if pref and pref.enabled and pref.daily_digest:
            subject, body = templates.digest(org.name, [i.line for i in items], today)
            batch = [(f"digest:{today}", "digest", subject, body)]
        else:
            batch = [(i.key, i.kind, i.subject, i.body) for i in items]
        for key, kind, subject, body in batch:
            log_id = queue_message(
                db, organization_id=org.id, user_id=uid, recipient=email, key=key, kind=kind, subject=subject, body=body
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
