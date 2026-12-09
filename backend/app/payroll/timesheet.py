"""Pontajul lunii, ca documentul „Табель учета рабочего времени” din 1C.

Grila are câte o celulă pe zi pentru fiecare contract activ: codul timpului (Я — prezență, В — zi de odihnă,
Б — boală, ОТ — concediu...) și orele. „Completează” o umple din calendarul R. Moldova (zile lucrătoare,
weekend, sărbători) și perioada contractului. „Validează” trece zilele lucrate în datele lunii
(`payroll_inputs.worked_days`), iar calculul salariului se face „pe baza” pontajului.
"""

import calendar
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.enums import ContractType
from app.core.holidays import holidays, working_days
from app.payroll.calc import active_contracts
from app.payroll.models import Contract, PayrollInput, Timesheet
from app.payroll.service import get_period

router = APIRouter(prefix="/organizations/{organization_id}/timesheets", tags=["pontaj"])

# codurile din 1C (Moldova) cu explicația pentru legendă; WORK = zile lucrate pentru calculul salariului
CODES: dict[str, str] = {
    "Я": "Prezență (ore lucrate)",
    "К": "Deplasare în interes de serviciu",
    "В": "Zi de odihnă / sărbătoare",
    "Б": "Concediu medical (boală)",
    "ОТ": "Concediu anual de odihnă",
    "ДО": "Concediu neplătit (cu acordul patronului)",
    "Р": "Concediu de maternitate / îngrijire copil",
    "НН": "Absență nemotivată",
}
WORK = {"Я", "К"}
WEEKDAYS = ["Lu", "Ma", "Mi", "Jo", "Vi", "Sâ", "Du"]


class Cell(BaseModel):
    c: str = Field(default="", max_length=3)
    h: Decimal | None = Field(default=None, ge=0, le=24, max_digits=4, decimal_places=2)


class RowIn(BaseModel):
    contract_id: uuid.UUID
    hours_per_day: Decimal = Field(default=Decimal(8), gt=0, le=24, max_digits=4, decimal_places=2)
    cells: list[Cell]


class TimesheetIn(BaseModel):
    doc_number: str | None = None
    doc_date: date | None = None
    rows: list[RowIn]


def _bounds(year: int, month: int) -> tuple[date, date, int]:
    if not 1 <= month <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna trebuie să fie între 1 și 12")
    n = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, n), n


def _fill_cells(contract: Contract, year: int, month: int, hours: Decimal) -> list[dict]:
    """Zi lucrătoare în perioada contractului → Я cu orele zilei; weekend/sărbătoare → В; în afara contractului → gol."""
    _, _, n = _bounds(year, month)
    hol = holidays(year)
    out = []
    for d in range(1, n + 1):
        day = date(year, month, d)
        if day < contract.start_date or (contract.end_date and day > contract.end_date):
            out.append({"c": "", "h": None})
        elif day.weekday() >= 5 or day in hol:
            out.append({"c": "В", "h": None})
        else:
            out.append({"c": "Я", "h": str(hours)})
    return out


def _totals(cells: list[dict]) -> dict:
    by_code: dict[str, int] = {}
    hours = Decimal(0)
    for cell in cells:
        code = cell.get("c") or ""
        if code:
            by_code[code] = by_code.get(code, 0) + 1
        if code in WORK and cell.get("h") not in (None, ""):
            hours += Decimal(str(cell["h"]))
    return {
        "worked_days": sum(v for k, v in by_code.items() if k in WORK),
        "worked_hours": str(hours.normalize() if hours else Decimal(0)),
        "by_code": by_code,
    }


def _last_hours(db: Session, org: uuid.UUID, year: int, month: int) -> dict[str, str]:
    """Orele pe zi din pontajul precedent (ex. 4,8 la 0,6 normă), ca să nu se scrie în fiecare lună."""
    prev = db.scalar(
        select(Timesheet)
        .where(Timesheet.organization_id == org, (Timesheet.year * 12 + Timesheet.month) < year * 12 + month)
        .order_by(Timesheet.year.desc(), Timesheet.month.desc())
        .limit(1)
    )
    return {r["contract_id"]: r.get("hours_per_day", "8") for r in (prev.rows if prev else [])}


def _contracts(db: Session, org: uuid.UUID, year: int, month: int) -> list[Contract]:
    start, end, _ = _bounds(year, month)
    return [c for c in active_contracts(db, org, start, end) if c.type == ContractType.cim]


def _out(db: Session, org: uuid.UUID, year: int, month: int, ts: Timesheet | None, fresh: bool = False) -> dict:
    start, end, n = _bounds(year, month)
    hol = holidays(year)
    contracts = _contracts(db, org, year, month)
    saved = {r["contract_id"]: r for r in (ts.rows if ts and not fresh else [])}
    hours_prev = {r["contract_id"]: r.get("hours_per_day") for r in (ts.rows if ts else [])} or _last_hours(db, org, year, month)
    rows = []
    for c in sorted(contracts, key=lambda x: x.person.full_name):
        key = str(c.id)
        hours = Decimal(str(hours_prev.get(key) or "8"))
        cells = saved[key]["cells"] if key in saved else _fill_cells(c, year, month, hours)
        rows.append({
            "contract_id": key, "person_id": str(c.person_id), "person_name": c.person.full_name,
            "contract_number": c.number, "position": c.position, "hours_per_day": str(hours),
            "cells": cells, "totals": _totals(cells), "saved": key in saved,
        })  # fmt: skip
    return {
        "year": year, "month": month, "exists": ts is not None, "id": str(ts.id) if ts else None,
        "doc_number": ts.doc_number if ts else None, "doc_date": (ts.doc_date or end).isoformat() if ts else end.isoformat(),
        "status": ts.status if ts else "draft",
        "days": [{"day": d, "weekday": WEEKDAYS[date(year, month, d).weekday()],
                  "rest": date(year, month, d).weekday() >= 5 or date(year, month, d) in hol,
                  "holiday": hol.get(date(year, month, d))} for d in range(1, n + 1)],  # fmt: skip
        "codes": [{"code": k, "label": v, "work": k in WORK} for k, v in CODES.items()],
        "rows": rows,
    }


def _get(db: Session, org: uuid.UUID, year: int, month: int, lock: bool = False) -> Timesheet | None:
    q = select(Timesheet).where(Timesheet.organization_id == org, Timesheet.year == year, Timesheet.month == month)
    return db.scalar(q.with_for_update() if lock else q)


def _check_open(db: Session, org: uuid.UUID, year: int, month: int) -> None:
    period = get_period(db, org, year, month)
    if period is not None and period.is_closed:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Salariile pe {month:02d}.{year} sunt închise")


@router.get("/{year}/{month}")
def get_timesheet(year: int, month: int, fresh: bool = False, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Pontajul salvat; dacă nu există (sau `fresh` = „Completează”), grila umplută din calendar."""
    return _out(db, ctx.organization_id, year, month, _get(db, ctx.organization_id, year, month), fresh)


def _save(db: Session, ctx: OrgContext, year: int, month: int, body: TimesheetIn) -> Timesheet:
    _, _, n = _bounds(year, month)
    allowed = {str(c.id) for c in _contracts(db, ctx.organization_id, year, month)}
    rows = []
    for r in body.rows:
        if str(r.contract_id) not in allowed:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contractul nu este un CIM activ în luna aleasă")
        if len(r.cells) != n:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Luna are {n} zile; rândul are {len(r.cells)} celule")
        for i, cell in enumerate(r.cells, 1):
            if cell.c and cell.c not in CODES:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Cod necunoscut „{cell.c}” în ziua {i}")
        rows.append({
            "contract_id": str(r.contract_id), "hours_per_day": str(r.hours_per_day),
            "cells": [{"c": x.c, "h": str(x.h) if x.h is not None else None} for x in r.cells],
        })  # fmt: skip
    ts = _get(db, ctx.organization_id, year, month, lock=True)
    if ts is None:
        ts = Timesheet(organization_id=ctx.organization_id, year=year, month=month)
        db.add(ts)
    ts.doc_number, ts.doc_date, ts.rows = body.doc_number, body.doc_date, rows
    db.flush()
    return ts


@router.put("/{year}/{month}")
def put_timesheet(year: int, month: int, body: TimesheetIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    _check_open(db, ctx.organization_id, year, month)
    ts = _get(db, ctx.organization_id, year, month)
    if ts is not None and ts.status == "validated":
        raise HTTPException(status.HTTP_409_CONFLICT, "Pontajul e validat; revocați validarea pentru a-l modifica")
    ts = _save(db, ctx, year, month, body)
    write_audit(db, action="update", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(db, ctx.organization_id, year, month, ts)


@router.post("/{year}/{month}/validate")
def validate_timesheet(year: int, month: int, body: TimesheetIn | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Salvează (dacă vine grila) și trece zilele lucrate în datele lunii; calculul salariului le folosește."""
    ctx.require(POSTING_ROLES)
    _check_open(db, ctx.organization_id, year, month)
    ts = _save(db, ctx, year, month, body) if body is not None else _get(db, ctx.organization_id, year, month, lock=True)
    if ts is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pontajul lunii nu a fost salvat")
    start, end, _ = _bounds(year, month)
    for r in ts.rows:
        cid = uuid.UUID(r["contract_id"])
        contract = db.get(Contract, cid)
        available = working_days(max(start, contract.start_date), min(end, contract.end_date) if contract.end_date else end)
        worked = min(_totals(r["cells"])["worked_days"], available)  # munca în zi de odihnă se plătește separat
        inp = db.scalar(select(PayrollInput).where(PayrollInput.contract_id == cid, PayrollInput.year == year, PayrollInput.month == month))
        if inp is None:
            inp = PayrollInput(contract_id=cid, year=year, month=month, sick_benefit=Decimal(0))
            db.add(inp)
        inp.worked_days = worked
    ts.status = "validated"
    write_audit(db, action="validate", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(db, ctx.organization_id, year, month, ts)


@router.post("/{year}/{month}/unvalidate")
def unvalidate_timesheet(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    _check_open(db, ctx.organization_id, year, month)
    ts = _get(db, ctx.organization_id, year, month, lock=True)
    if ts is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pontajul lunii nu a fost salvat")
    ts.status = "draft"
    write_audit(db, action="unvalidate", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(db, ctx.organization_id, year, month, ts)
