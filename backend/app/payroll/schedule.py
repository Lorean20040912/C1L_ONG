"""Graficele de lucru ale angajaților (ca „Графики работы сотрудников” din 1C) și orele pe zi ale unui contract.

Pontajul se completează din grafic, iar calculul salariului împarte salariul la zilele graficului din lună
(un angajat cu 3 zile pe săptămână care lucrează toate cele 3 zile primește salariul întreg).
"""

import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.holidays import is_holiday
from app.payroll.models import Contract, WorkSchedule

router = APIRouter(prefix="/organizations/{organization_id}/work-schedules", tags=["grafice de lucru"])
FULL_DAY = Decimal(8)
WEEKDAYS = ["luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"]


def _h(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def schedule_hours(s: WorkSchedule | None, d: date, rate: Decimal = Decimal(1)) -> Decimal:
    """Orele graficului în ziua `d` (0 = zi liberă). Fără grafic: luni–vineri, 8 × normă, sărbătorile libere."""
    w = d.weekday()
    if s is None:
        return Decimal(0) if w >= 5 or is_holiday(d) else _h(FULL_DAY * (rate or Decimal(1)))
    if s.consider_holidays and is_holiday(d):
        return Decimal(0)
    if s.mode == "manual":
        hours = (s.day_hours or [])[w] if w < len(s.day_hours or []) else 0
        return _h(hours)
    days = max(1, min(7, s.days_per_week or 5))
    return _h(Decimal(s.week_hours) / days) if w < days else Decimal(0)


def contract_schedule(db: Session, contract: Contract) -> WorkSchedule | None:
    return db.get(WorkSchedule, contract.schedule_id) if getattr(contract, "schedule_id", None) else None


def contract_day_hours(db: Session, contract: Contract, d: date) -> Decimal:
    if d < contract.start_date or (contract.end_date and d > contract.end_date):
        return Decimal(0)
    return schedule_hours(contract_schedule(db, contract), d, Decimal(contract.work_rate or 1))


def schedule_days(db: Session, contract: Contract, start: date, end: date) -> int:
    """Zilele de lucru ale graficului contractului între `start` și `end` (inclusiv)."""
    s = contract_schedule(db, contract)
    n, d = 0, start
    while d <= end:
        n += schedule_hours(s, d, Decimal(contract.work_rate or 1)) > 0
        d += timedelta(days=1)
    return n


class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mode: str = Field(default="weekly", pattern="^(weekly|manual)$")
    week_hours: Decimal = Field(default=Decimal(40), ge=0, le=168, max_digits=5, decimal_places=2)
    days_per_week: int = Field(default=5, ge=1, le=7)
    day_hours: list[Decimal] = Field(default_factory=lambda: [Decimal(8)] * 5 + [Decimal(0)] * 2)
    consider_holidays: bool = True
    is_active: bool = True

    @model_validator(mode="after")
    def check(self):
        if self.mode == "manual":
            if len(self.day_hours) != 7 or any(h < 0 or h > 24 for h in self.day_hours):
                raise ValueError("Graficul manual cere orele pentru fiecare din cele 7 zile (0–24)")
            if sum(self.day_hours) == 0:
                raise ValueError("Graficul nu are nicio zi de lucru")
        return self


def _out(s: WorkSchedule) -> dict:
    hours = [schedule_hours(s, date(2024, 3, 11) + timedelta(days=i)) for i in range(7)]  # 11–17 martie 2024: săptămână fără sărbători
    return {
        "id": str(s.id), "name": s.name, "mode": s.mode, "week_hours": str(s.week_hours), "days_per_week": s.days_per_week,
        "day_hours": [str(_h(x)) for x in (s.day_hours or [])], "consider_holidays": s.consider_holidays, "is_active": s.is_active,
        "week": [{"day": WEEKDAYS[i], "hours": str(_h(h))} for i, h in enumerate(hours)],
        "week_total": str(_h(sum(hours, Decimal(0)))),
    }  # fmt: skip


@router.get("")
def list_schedules(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    return [_out(s) for s in db.scalars(select(WorkSchedule).where(WorkSchedule.organization_id == ctx.organization_id).order_by(WorkSchedule.name))]


def _apply(s: WorkSchedule, body: ScheduleIn) -> None:
    s.name, s.mode, s.week_hours, s.days_per_week = body.name.strip(), body.mode, body.week_hours, body.days_per_week
    s.day_hours = [str(_h(x)) for x in body.day_hours] if body.mode == "manual" else []
    s.consider_holidays, s.is_active = body.consider_holidays, body.is_active


@router.post("", status_code=status.HTTP_201_CREATED)
def create_schedule(body: ScheduleIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    s = WorkSchedule(organization_id=ctx.organization_id)
    _apply(s, body)
    db.add(s)
    db.flush()
    write_audit(db, action="create", entity="work_schedules", entity_id=s.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(s)


def _get(db: Session, ctx: OrgContext, sid: uuid.UUID) -> WorkSchedule:
    s = db.scalar(select(WorkSchedule).where(WorkSchedule.id == sid, WorkSchedule.organization_id == ctx.organization_id))
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Graficul nu a fost găsit")
    return s


@router.put("/{schedule_id}")
def update_schedule(schedule_id: uuid.UUID, body: ScheduleIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    s = _get(db, ctx, schedule_id)
    _apply(s, body)
    write_audit(db, action="update", entity="work_schedules", entity_id=s.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(s)


@router.get("/{schedule_id}/month/{year}/{month}")
def schedule_month(schedule_id: uuid.UUID, year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Calendarul graficului pe lună: orele fiecărei zile, zilele și orele de lucru (pentru verificare și tipar)."""
    import calendar

    s = _get(db, ctx, schedule_id)
    if not 1 <= month <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna trebuie să fie între 1 și 12")
    n = calendar.monthrange(year, month)[1]
    days = [{"day": d, "weekday": date(year, month, d).weekday(), "hours": str(_h(schedule_hours(s, date(year, month, d)))),
             "holiday": is_holiday(date(year, month, d))} for d in range(1, n + 1)]  # fmt: skip
    return {**_out(s), "year": year, "month": month, "days": days,
            "work_days": sum(1 for x in days if Decimal(x["hours"]) > 0), "work_hours": str(_h(sum((Decimal(x["hours"]) for x in days), Decimal(0))))}  # fmt: skip
