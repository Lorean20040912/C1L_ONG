"""Salariul meu (memento personal): pe fiecare firmă la care sunt membru, luna curentă și cele precedente — luat sau
neluat. Datele sunt ale utilizatorului autentificat; nici administratorul organizației nu le vede."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.auth.models import OrganizationMember, User
from app.core.db import get_db
from app.personal.models import SalaryMark, SalaryWatch
from app.workspaces.models import Organization

router = APIRouter(prefix="/me/salary", tags=["personal"])


class WatchIn(BaseModel):
    organization_id: uuid.UUID
    active: bool = True
    amount: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    pay_day: int | None = Field(default=None, ge=1, le=31)


class MarkIn(BaseModel):
    organization_id: uuid.UUID
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    taken: bool = True
    amount: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    taken_on: date | None = None
    note: str | None = Field(default=None, max_length=300)


class MonthOut(BaseModel):
    year: int
    month: int
    taken: bool
    amount: Decimal | None = None
    taken_on: date | None = None
    note: str | None = None


class FirmOut(BaseModel):
    organization_id: uuid.UUID
    name: str
    watched: bool
    amount: Decimal | None = None
    pay_day: int | None = None
    months: list[MonthOut]


def _member_orgs(db: Session, user: User) -> list[Organization]:
    return list(db.scalars(
        select(Organization).join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == user.id).order_by(Organization.name)
    ).all())  # fmt: skip


def _check_member(db: Session, user: User, organization_id: uuid.UUID) -> None:
    ok = db.scalar(select(OrganizationMember.id).where(
        OrganizationMember.user_id == user.id, OrganizationMember.organization_id == organization_id))  # fmt: skip
    if ok is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organizația nu a fost găsită")


def _last_months(today: date, n: int) -> list[tuple[int, int]]:
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out


@router.get("", response_model=list[FirmOut])
def my_salary(
    months: int = 4,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Firmele mele cu starea salariului pe ultimele luni (luna curentă prima)."""
    months = max(1, min(months, 24))
    span = _last_months(date.today(), months)
    watches = {
        w.organization_id: w
        for w in db.scalars(select(SalaryWatch).where(SalaryWatch.user_id == user.id))
    }
    marks = {(m.organization_id, m.year, m.month): m for m in db.scalars(select(SalaryMark).where(
        SalaryMark.user_id == user.id, SalaryMark.year >= span[-1][0] - 1))}  # fmt: skip
    out = []
    for org in _member_orgs(db, user):
        w = watches.get(org.id)
        rows = []
        for y, m in span:
            mk = marks.get((org.id, y, m))
            rows.append(MonthOut(year=y, month=m, taken=bool(mk and mk.taken), amount=mk.amount if mk else None,
                                 taken_on=mk.taken_on if mk else None, note=mk.note if mk else None))  # fmt: skip
        out.append(FirmOut(organization_id=org.id, name=org.name, watched=bool(w and w.active),
                           amount=w.amount if w else None, pay_day=w.pay_day if w else None, months=rows))  # fmt: skip
    return out


@router.put("/watch", status_code=204)
def set_watch(
    body: WatchIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Pornesc / opresc mementoul pentru o firmă, cu suma obișnuită și ziua de plată."""
    _check_member(db, user, body.organization_id)
    w = db.scalar(select(SalaryWatch).where(SalaryWatch.user_id == user.id,
                                            SalaryWatch.organization_id == body.organization_id))  # fmt: skip
    if w is None:
        w = SalaryWatch(user_id=user.id, organization_id=body.organization_id)
        db.add(w)
    w.active, w.amount, w.pay_day = body.active, body.amount, body.pay_day
    db.commit()


@router.put("/mark", response_model=MonthOut)
def set_mark(
    body: MarkIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Marchez salariul lunii ca luat (cu suma și data) sau îl readuc la „neluat”."""
    _check_member(db, user, body.organization_id)
    mk = db.scalar(select(SalaryMark).where(
        SalaryMark.user_id == user.id, SalaryMark.organization_id == body.organization_id,
        SalaryMark.year == body.year, SalaryMark.month == body.month))  # fmt: skip
    if mk is None:
        mk = SalaryMark(
            user_id=user.id,
            organization_id=body.organization_id,
            year=body.year,
            month=body.month,
        )
        db.add(mk)
    mk.taken = body.taken
    mk.amount = body.amount if body.taken else None
    mk.taken_on = (body.taken_on or date.today()) if body.taken else None
    mk.note = body.note
    db.commit()
    return MonthOut(
        year=mk.year,
        month=mk.month,
        taken=mk.taken,
        amount=mk.amount,
        taken_on=mk.taken_on,
        note=mk.note,
    )
