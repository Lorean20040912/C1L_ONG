"""API-ul calendarului termenelor: evenimente, „Amintește-mi”, tipuri de evenimente, zile nelucrătoare."""

import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.notifications.calendar_service import (
    event_views, holiday_map, is_working_day, missing_for, sync_events,
)
from app.notifications.models import (
    EVENT_KINDS,
    EVENT_PERIODICITIES,
    CalendarEvent,
    CalendarEventSubscription,
    CalendarEventType,
    Holiday,
)
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/calendar", tags=["calendarul termenelor"])


class EventOut(BaseModel):
    id: uuid.UUID
    type_code: str
    kind: str
    title: str
    periodicity: str
    period_from: date
    period_to: date
    due_date: date
    effective_due: date
    shifted: bool
    state: str
    cumulative: bool
    form_code: str | None
    link_title: str | None
    subscribed: bool
    days_before: int | None
    missing: list[str] = []
    manual_done: bool  # starea se schimbă manual (plăți, verificări); depunerile se închid prin raportul depus


class SubscribeIn(BaseModel):
    days_before: int = Field(default=3, ge=0, le=60)


class TypeIn(BaseModel):
    code: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_\-]+$")
    name: str = Field(min_length=1, max_length=200)
    kind: str
    periodicity: str
    form_code: str | None = None
    due_day: int = Field(default=25, ge=1, le=31)
    due_month_offset: int = Field(default=1, ge=0, le=12)
    cumulative: bool = False
    link_title: str | None = None
    is_active: bool = True


class TypeOut(TypeIn):
    id: uuid.UUID
    standard: bool


class HolidayIn(BaseModel):
    day: date
    name: str = Field(min_length=1, max_length=200)
    is_working: bool = False


class HolidayOut(HolidayIn):
    id: uuid.UUID
    standard: bool


def _validate_type(body: TypeIn) -> None:
    if body.kind not in EVENT_KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Tip de eveniment necunoscut (permise: {', '.join(EVENT_KINDS)})")
    if body.periodicity not in EVENT_PERIODICITIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Periodicitate permisă: month, quarter, year")


def _type_out(t: CalendarEventType) -> TypeOut:
    return TypeOut(
        id=t.id, code=t.code, name=t.name, kind=t.kind, periodicity=t.periodicity, form_code=t.form_code, due_day=t.due_day,
        due_month_offset=t.due_month_offset, cumulative=t.cumulative, link_title=t.link_title, is_active=t.is_active,
        standard=t.organization_id is None,
    )  # fmt: skip


def _audit(db: Session, ctx: OrgContext, action: str, entity: str, entity_id, old=None, new=None) -> None:
    write_audit(db, action=action, entity=entity, entity_id=entity_id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values=old, new_values=new)  # fmt: skip


def _event(db: Session, ctx: OrgContext, event_id: uuid.UUID) -> CalendarEvent:
    ev = db.scalar(select(CalendarEvent).where(CalendarEvent.id == event_id, CalendarEvent.organization_id == ctx.organization_id))
    if ev is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evenimentul nu a fost găsit")
    return ev


@router.get("/events", response_model=list[EventOut])
def list_events(
    date_from: date | None = None, date_to: date | None = None,
    ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db),
) -> list[EventOut]:  # fmt: skip
    """Evenimentele din fereastra apropiată, cu termenul efectiv (mutat din zilele nelucrătoare)."""
    today = date.today()
    if ctx.role in POSTING_ROLES:
        sync_events(db, db.get(Organization, ctx.organization_id), today)
        db.commit()
    subs = {
        s.event_id: s
        for s in db.scalars(
            select(CalendarEventSubscription).where(
                CalendarEventSubscription.organization_id == ctx.organization_id, CalendarEventSubscription.user_id == ctx.user.id
            )
        )
    }
    out, cache = [], {}
    for v in event_views(db, ctx.organization_id, today, date_from, date_to):
        e, sub = v.event, subs.get(v.event.id)
        out.append(EventOut(
            id=e.id, type_code=e.type_code, kind=e.kind, title=e.title, periodicity=e.periodicity, period_from=e.period_from,
            period_to=e.period_to, due_date=e.due_date, effective_due=v.effective, shifted=v.shifted, state=v.state,
            cumulative=e.cumulative, form_code=e.form_code, link_title=e.link_title, subscribed=sub is not None,
            days_before=sub.days_before if sub else None, manual_done=e.calendar_id is None,
            missing=[] if v.state == "done" or v.state == "upcoming" and e.period_to >= today else
            missing_for(db, ctx.organization_id, e.type_code, e.period_from, e.period_to, cache),
        ))  # fmt: skip
    return out


@router.post("/events/{event_id}/subscribe", response_model=SubscribeIn)
def subscribe(
    event_id: uuid.UUID, body: SubscribeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> SubscribeIn:
    """„Amintește-mi”: mesaj cu `days_before` zile înainte de termenul efectiv, o singură dată."""
    ev = _event(db, ctx, event_id)
    sub = db.scalar(select(CalendarEventSubscription).where(CalendarEventSubscription.event_id == ev.id, CalendarEventSubscription.user_id == ctx.user.id))
    if sub is None:
        sub = CalendarEventSubscription(organization_id=ctx.organization_id, user_id=ctx.user.id, event_id=ev.id)
        db.add(sub)
    sub.days_before = body.days_before
    db.flush()
    _audit(db, ctx, "create", "calendar_event_subscriptions", sub.id, new={"event": f"{ev.type_code} {ev.period_from}", "days_before": body.days_before})
    db.commit()
    return body


@router.delete("/events/{event_id}/subscribe", status_code=status.HTTP_204_NO_CONTENT)
def unsubscribe(event_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ev = _event(db, ctx, event_id)
    sub = db.scalar(select(CalendarEventSubscription).where(CalendarEventSubscription.event_id == ev.id, CalendarEventSubscription.user_id == ctx.user.id))
    if sub is not None:
        _audit(db, ctx, "delete", "calendar_event_subscriptions", sub.id, old={"event": f"{ev.type_code} {ev.period_from}"})
        db.delete(sub)
        db.commit()


def _mark(db: Session, ctx: OrgContext, event_id: uuid.UUID, done: bool) -> None:
    ctx.require(POSTING_ROLES)
    ev = _event(db, ctx, event_id)
    if ev.calendar_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Depunerea se închide singură când raportul este depus")
    ev.done_at = datetime.now() if done else None
    _audit(db, ctx, "update", "calendar_events", ev.id, new={"done": done, "event": f"{ev.type_code} {ev.period_from}"})
    db.commit()


@router.post("/events/{event_id}/done", status_code=status.HTTP_204_NO_CONTENT)
def event_done(event_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    _mark(db, ctx, event_id, True)


@router.post("/events/{event_id}/reopen", status_code=status.HTTP_204_NO_CONTENT)
def event_reopen(event_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    _mark(db, ctx, event_id, False)


# ───────────────────── tipuri de evenimente ─────────────────────


@router.get("/event-types", response_model=list[TypeOut])
def list_types(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[TypeOut]:
    """Tipurile standard și ale organizației (inclusiv cele dezactivate); un tip propriu îl înlocuiește pe cel standard."""
    rows = db.scalars(select(CalendarEventType).where((CalendarEventType.organization_id == ctx.organization_id) | CalendarEventType.organization_id.is_(None))).all()
    by_code: dict[str, CalendarEventType] = {}
    for t in sorted(rows, key=lambda t: t.organization_id is not None):
        by_code[t.code] = t
    return [_type_out(t) for _, t in sorted(by_code.items())]


@router.post("/event-types", response_model=TypeOut, status_code=status.HTTP_201_CREATED)
def create_type(body: TypeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> TypeOut:
    """Înregistrează un tip nou (ex. TL13, BIJ17) sau înlocuiește unul standard cu același cod."""
    ctx.require(ADMIN_ROLES)
    _validate_type(body)
    code = body.code.upper()
    if db.scalar(select(CalendarEventType.id).where(CalendarEventType.organization_id == ctx.organization_id, CalendarEventType.code == code)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja un tip cu acest cod")
    t = CalendarEventType(organization_id=ctx.organization_id, **{**body.model_dump(), "code": code})
    db.add(t)
    db.flush()
    _audit(db, ctx, "create", "calendar_event_types", t.id, new=body.model_dump())
    db.commit()
    return _type_out(t)


def _own_type(db: Session, ctx: OrgContext, type_id: uuid.UUID) -> CalendarEventType:
    t = db.scalar(select(CalendarEventType).where(CalendarEventType.id == type_id, CalendarEventType.organization_id == ctx.organization_id))
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tipul nu a fost găsit (cele standard se înlocuiesc printr-un tip propriu cu același cod)")
    return t


@router.put("/event-types/{type_id}", response_model=TypeOut)
def update_type(type_id: uuid.UUID, body: TypeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> TypeOut:
    ctx.require(ADMIN_ROLES)
    _validate_type(body)
    t = _own_type(db, ctx, type_id)
    old = _type_out(t).model_dump(mode="json")
    for k, v in {**body.model_dump(), "code": t.code}.items():
        setattr(t, k, v)
    _audit(db, ctx, "update", "calendar_event_types", t.id, old=old, new=body.model_dump())
    db.commit()
    return _type_out(t)


@router.delete("/event-types/{type_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_type(type_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    t = _own_type(db, ctx, type_id)
    _audit(db, ctx, "delete", "calendar_event_types", t.id, old={"code": t.code})
    db.delete(t)
    db.commit()


# ───────────────────── zile nelucrătoare ─────────────────────


@router.get("/holidays", response_model=list[HolidayOut])
def list_holidays(year: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[HolidayOut]:
    stmt = select(Holiday).where((Holiday.organization_id == ctx.organization_id) | Holiday.organization_id.is_(None)).order_by(Holiday.day)
    if year:
        stmt = stmt.where(Holiday.day >= date(year, 1, 1), Holiday.day <= date(year, 12, 31))
    return [HolidayOut(id=h.id, day=h.day, name=h.name, is_working=h.is_working, standard=h.organization_id is None) for h in db.scalars(stmt)]


@router.post("/holidays", response_model=HolidayOut, status_code=status.HTTP_201_CREATED)
def add_holiday(body: HolidayIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> HolidayOut:
    """Adaugă o zi liberă sau, cu `is_working`, anulează una (ex. sâmbătă lucrată în locul unei zile mutate prin hotărâre de guvern)."""
    ctx.require(ADMIN_ROLES)
    if db.scalar(select(Holiday.id).where(Holiday.organization_id == ctx.organization_id, Holiday.day == body.day)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Data există deja în calendarul organizației")
    h = Holiday(organization_id=ctx.organization_id, **body.model_dump())
    db.add(h)
    db.flush()
    _audit(db, ctx, "create", "holidays", h.id, new={"day": str(body.day), "name": body.name, "is_working": body.is_working})
    db.commit()
    return HolidayOut(id=h.id, day=h.day, name=h.name, is_working=h.is_working, standard=False)


@router.delete("/holidays/{holiday_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_holiday(holiday_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    h = db.scalar(select(Holiday).where(Holiday.id == holiday_id, Holiday.organization_id == ctx.organization_id))
    if h is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ziua nu a fost găsită (zilele standard se anulează adăugând o zi lucrătoare cu aceeași dată)")
    _audit(db, ctx, "delete", "holidays", h.id, old={"day": str(h.day), "name": h.name})
    db.delete(h)
    db.commit()


@router.get("/working-day")
def working_day(day: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Verificare rapidă: este ziua lucrătoare și care e termenul efectiv dacă ea e ultima zi a termenului."""
    from app.notifications.calendar_service import effective_due

    hm = holiday_map(db, ctx.organization_id)
    return {"day": day, "working": is_working_day(day, hm), "effective": effective_due(day, hm)}
