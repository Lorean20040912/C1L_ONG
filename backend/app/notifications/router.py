"""API-ul notificărilor pe e-mail: preferințe proprii, jurnal, mesaj de test, rulare manuală, reîncercare."""

import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, OrgContext, get_org_context
from app.core.config import get_settings
from app.core.db import get_db
from app.notifications.mailer import sender_address, smtp_configured
from app.notifications.models import NotificationLog, NotificationPreference
from app.notifications.service import deliver, due_for_delivery, get_preference, scan_organization, send_test
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/notifications", tags=["notificări"])


class PreferenceIn(BaseModel):
    enabled: bool = False
    days_before: int = Field(default=3, ge=0, le=60)
    daily_digest: bool = False
    notify_tasks: bool = True
    notify_calendar: bool = True
    notify_assignment: bool = True
    salary_reminder: bool = False
    salary_day: int = Field(default=5, ge=1, le=28)


class PreferenceOut(PreferenceIn):
    email: str
    smtp_configured: bool
    sender: str


class LogOut(BaseModel):
    id: uuid.UUID
    recipient: str
    kind: str
    subject: str
    status: str
    attempts: int
    error: str | None
    created_at: datetime
    sent_at: datetime | None
    next_attempt_at: datetime | None


def _pref_out(ctx: OrgContext, p: NotificationPreference | None) -> PreferenceOut:
    base = PreferenceIn.model_validate(p, from_attributes=True) if p else PreferenceIn()
    return PreferenceOut(**base.model_dump(), email=ctx.user.email, smtp_configured=smtp_configured(), sender=sender_address())


def _log_out(r: NotificationLog) -> LogOut:
    return LogOut(
        id=r.id, recipient=r.recipient, kind=r.kind, subject=r.subject, status=r.status, attempts=r.attempts,
        error=r.error, created_at=r.created_at, sent_at=r.sent_at, next_attempt_at=r.next_attempt_at,
    )  # fmt: skip


def _org(db: Session, ctx: OrgContext) -> Organization:
    return db.get(Organization, ctx.organization_id)


@router.get("/preferences", response_model=PreferenceOut)
def get_preferences(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> PreferenceOut:
    return _pref_out(ctx, get_preference(db, ctx.organization_id, ctx.user.id))


@router.put("/preferences", response_model=PreferenceOut)
def put_preferences(body: PreferenceIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> PreferenceOut:
    p = get_preference(db, ctx.organization_id, ctx.user.id)
    old = PreferenceIn.model_validate(p, from_attributes=True).model_dump() if p else None
    if p is None:
        p = NotificationPreference(organization_id=ctx.organization_id, user_id=ctx.user.id)
        db.add(p)
    for field, value in body.model_dump().items():
        setattr(p, field, value)
    db.flush()
    write_audit(db, action="update" if old else "create", entity="notification_preferences", entity_id=p.id,
                organization_id=ctx.organization_id, user_id=ctx.user.id, old_values=old, new_values=body.model_dump())  # fmt: skip
    db.commit()
    return _pref_out(ctx, p)


@router.get("/log", response_model=list[LogOut])
def list_log(limit: int = 100, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[LogOut]:
    """Jurnalul trimiterilor: administratorii și contabilul-șef văd toată organizația, ceilalți doar mesajele proprii."""
    stmt = select(NotificationLog).where(NotificationLog.organization_id == ctx.organization_id)
    if ctx.role not in ADMIN_ROLES:
        stmt = stmt.where(NotificationLog.user_id == ctx.user.id)
    rows = db.scalars(stmt.order_by(NotificationLog.created_at.desc()).limit(max(1, min(limit, 500))))
    return [_log_out(r) for r in rows]


@router.post("/test", response_model=LogOut)
def test_message(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> LogOut:
    if not smtp_configured():
        raise HTTPException(status.HTTP_409_CONFLICT, "Serverul SMTP nu este configurat (variabilele SMTP_* din .env)")
    row = send_test(db, _org(db, ctx), ctx.user)
    write_audit(db, action="create", entity="notification_log", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"kind": "test", "status": row.status})  # fmt: skip
    db.commit()
    return _log_out(row)


@router.post("/run", response_model=dict)
def run_now(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Scanare imediată a organizației (ca rularea periodică): pune în coadă și trimite mesajele scadente."""
    ctx.require(ADMIN_ROLES)
    if not smtp_configured():
        raise HTTPException(status.HTTP_409_CONFLICT, "Serverul SMTP nu este configurat (variabilele SMTP_* din .env)")
    new_ids = scan_organization(db, _org(db, ctx), date.today())
    db.commit()
    own = set(
        db.scalars(select(NotificationLog.id).where(NotificationLog.organization_id == ctx.organization_id, NotificationLog.id.in_(due_for_delivery(db))))
    )  # fmt: skip
    sent = failed = 0
    for log_id in own:
        r = deliver(db, log_id)
        sent += r.status == "sent"
        failed += r.status in ("retry", "failed")
    write_audit(db, action="create", entity="notification_log", organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"run": "manual", "queued": len(new_ids), "sent": sent, "failed": failed})  # fmt: skip
    db.commit()
    return {"queued": len(new_ids), "sent": sent, "failed": failed}


@router.post("/log/{log_id}/retry", response_model=LogOut)
def retry(log_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> LogOut:
    """Reia un mesaj eșuat (numărătoarea încercărilor reîncepe)."""
    ctx.require(ADMIN_ROLES)
    row = db.scalar(
        select(NotificationLog).where(NotificationLog.id == log_id, NotificationLog.organization_id == ctx.organization_id).with_for_update()
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mesajul nu a fost găsit")
    if row.status not in ("failed", "retry"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Doar mesajele eșuate pot fi reluate")
    if not smtp_configured():
        raise HTTPException(status.HTTP_409_CONFLICT, "Serverul SMTP nu este configurat (variabilele SMTP_* din .env)")
    row.status, row.attempts, row.next_attempt_at = "queued", 0, None
    write_audit(db, action="update", entity="notification_log", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"retry": True})  # fmt: skip
    db.commit()
    return _log_out(deliver(db, row.id))
