"""Pontajul (tabelul de evidență a timpului de lucru), ca documentul „Табель учета рабочего времени” din 1C
și modelul „Time sheet” cerut de donatori (FMT Module 5).

Un document acoperă o perioadă (luna, prima sau a doua jumătate, ori un interval) și, opțional, un proiect
(subdiviziunea din 1C). Fiecare angajat are câte un rând pe proiect („Proiect 1 - G15352 din 24.02.2026 / funcția /
nivel de implicare 60%”), cu orele pe zile sau codul zilei (C — concediu, Cm — medical, Sn — sărbătoare...).
„Completează” umple rândurile din graficul de lucru al contractului × cota proiectului. „Validează” trece zilele
lucrate ale lunii (din toate pontajele validate) în calculul salariului.
"""

import calendar
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.enums import ContractType
from app.core.holidays import holidays, is_holiday
from app.grants.models import Grant
from app.l5.models import Absence
from app.payroll.calc import active_contracts
from app.payroll.models import Contract, PayrollInput, Timesheet
from app.payroll.schedule import contract_day_hours, schedule_days
from app.payroll.service import get_period

router = APIRouter(prefix="/organizations/{organization_id}/timesheets", tags=["pontaj"])

# codurile din modelul de pontaj (nota „cu titlu de recomandare”); orele lucrate se scriu ca număr (1–12)
CODES: dict[str, str] = {
    "R": "zile de repaus (odihnă)",
    "Sn": "zile de sărbătoare nelucrătoare",
    "Ls": "zile libere cu menținerea salariului",
    "A": "absențe",
    "C": "concediu anual plătit",
    "Cn": "concediu neplătit",
    "Cs": "concediu de studii",
    "Cm": "concediu medical",
    "Cc": "concediu de maternitate, concediu pentru îngrijirea copilului, concediu paternal",
    "D": "deplasare",
    "Dt": "detașare",
    "Sp": "perioada de suspendare a contractului individual de muncă",
    "Șt": "șomaj tehnic",
    "St": "staționare",
}
WORKED_CODES = {"D", "Dt"}  # deplasarea și detașarea se socotesc zile lucrate
LEGACY = {"Я": "", "К": "D", "В": "", "Б": "Cm", "ОТ": "C", "НН": "A", "ДО": "Cn", "Р": "Cc"}  # pontajele vechi (coduri 1C)
WEEKDAYS = ["Lu", "Ma", "Mi", "Jo", "Vi", "Sâ", "Du"]
PERIODS = {"month": "Luna curentă", "first_half": "Prima jumătate a lunii", "second_half": "A doua jumătate a lunii", "custom": "Perioadă arbitrară"}
FULL_DAY = Decimal(8)


def _h(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _s(v: Decimal) -> str:
    return format(v.normalize(), "f") if v else "0"


class Cell(BaseModel):
    c: str = Field(default="", max_length=3)
    h: Decimal | None = Field(default=None, ge=0, le=24, max_digits=4, decimal_places=2)


class RowIn(BaseModel):
    contract_id: uuid.UUID
    grant_id: uuid.UUID | None = None
    budget_line_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=400)
    share: Decimal = Field(default=Decimal(100), ge=0, le=100, max_digits=6, decimal_places=2)
    cells: list[Cell]


class TimesheetIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    period_kind: str = Field(default="month", pattern="^(month|first_half|second_half|custom)$")
    period_from: date | None = None
    period_to: date | None = None
    grant_id: uuid.UUID | None = None
    doc_number: str | None = Field(default=None, max_length=40)
    doc_date: date | None = None
    approver_name: str | None = Field(default=None, max_length=200)
    approver_position: str | None = Field(default=None, max_length=200)
    comment: str | None = Field(default=None, max_length=1000)
    rows: list[RowIn] = []


def month_days(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def period_bounds(year: int, month: int, kind: str, pfrom: date | None = None, pto: date | None = None) -> tuple[date, date]:
    n = month_days(year, month)
    first, last = date(year, month, 1), date(year, month, n)
    if kind == "first_half":
        return first, date(year, month, 15)
    if kind == "second_half":
        return date(year, month, 16), last
    if kind == "custom":
        a, b = pfrom or first, pto or last
        if a > b or a < first or b > last:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Perioada arbitrară trebuie să fie în luna pontajului (de la ≤ până la)")
        return a, b
    return first, last


def _norm(c: Contract, a: date, b: date) -> tuple[int, Decimal]:
    """Normă pentru normă întreagă în perioadă: zile lucrătoare (luni–vineri, fără sărbători) × 8 ore, în perioada contractului."""
    a, b = max(a, c.start_date), min(b, c.end_date) if c.end_date else b
    n, d = 0, a
    while d <= b:
        n += d.weekday() < 5 and not is_holiday(d)
        d += timedelta(days=1)
    return n, FULL_DAY * n


def norm_cells(cells: list[dict]) -> list[dict]:
    """Celulele salvate, aduse la forma curentă (codurile 1C vechi → codurile modelului de pontaj)."""
    out = []
    for x in cells:
        c, h = (x.get("c") or ""), x.get("h")
        if c in LEGACY:
            c = LEGACY[c]
            if c not in ("", "D"):
                h = None
        out.append({"c": c, "h": None if h in (None, "", "0", 0) else _s(_h(h))})
    return out


def worked_day(cell: dict) -> bool:
    return bool(cell.get("h")) and Decimal(str(cell["h"])) > 0 or cell.get("c") in WORKED_CODES


def row_totals(cells: list[dict]) -> dict:
    hours = sum((Decimal(str(x["h"])) for x in cells if x.get("h")), Decimal(0))
    by_code: dict[str, int] = {}
    for x in cells:
        if x.get("c"):
            by_code[x["c"]] = by_code.get(x["c"], 0) + 1
    return {"worked_hours": _s(hours), "worked_days": sum(1 for x in cells if worked_day(x)), "by_code": by_code}


ABSENCE_CODES = {"vacation": "C", "sick": "Cm", "unpaid": "Cn", "absenteeism": "A", "idle": "St"}  # documentele L5 → codul zilei


def _absence_days(db: Session, c: Contract, a: date, b: date) -> dict[date, str]:
    """Zilele contractului acoperite de concedii, foi de boală, absențe și staționare înregistrate (L5)."""
    rows = db.scalars(select(Absence).where(
        Absence.contract_id == c.id, Absence.kind.in_(ABSENCE_CODES), Absence.start_date <= b, Absence.end_date >= a,
    ))  # fmt: skip
    out: dict[date, str] = {}
    for ab in rows:
        d = max(a, ab.start_date)
        while d <= min(b, ab.end_date):
            out[d] = ABSENCE_CODES[ab.kind]
            d += timedelta(days=1)
    return out


def _fill(db: Session, c: Contract, share: Decimal, year: int, month: int, a: date, b: date) -> list[dict]:
    hol = holidays(year)
    away = _absence_days(db, c, a, b)
    out = []
    for d in range(1, month_days(year, month) + 1):
        day = date(year, month, d)
        if day < a or day > b or day < c.start_date or (c.end_date and day > c.end_date):
            out.append({"c": "", "h": None})
            continue
        hours = _h(contract_day_hours(db, c, day) * share / 100)
        if hours > 0 and day in away:
            out.append({"c": away[day], "h": None})  # zi de concediu / boală: nu e zi lucrată, plata vine din document
        elif hours > 0:
            out.append({"c": "", "h": _s(hours)})
        elif day in hol and day.weekday() < 5:
            out.append({"c": "Sn", "h": None})
        else:
            out.append({"c": "", "h": None})
    return out


def _grants(db: Session, org: uuid.UUID) -> dict[uuid.UUID, Grant]:
    return {g.id: g for g in db.scalars(select(Grant).where(Grant.organization_id == org))}


def _rate(db: Session, c: Contract) -> Decimal:
    """Norma de lucru: din grafic (ore pe săptămână / 40), altfel norma din contract."""
    from app.payroll.schedule import contract_schedule, schedule_hours

    s = contract_schedule(db, c)
    if s is None:
        return Decimal(c.work_rate or 1)
    week = sum((schedule_hours(s, date(2024, 3, 11) + timedelta(days=i)) for i in range(7)), Decimal(0))
    return week / 40


def _describe(db: Session, n: int, grant: Grant | None, c: Contract, share: Decimal) -> str:
    level = _h(_rate(db, c) * share).normalize()
    who = c.position or "angajat"
    if grant is None:
        return f"Activitatea statutară / {who} / nivel de implicare {format(level, 'f')}%, {c.person.full_name}"
    return f"Proiect {n} - {grant.code} din {grant.start_date:%d.%m.%Y} / {who} / nivel de implicare {format(level, 'f')}%, {c.person.full_name}"


def _contracts(db: Session, org: uuid.UUID, a: date, b: date) -> list[Contract]:
    return [c for c in active_contracts(db, org, a, b) if c.type == ContractType.cim]


def fill_rows(db: Session, org: uuid.UUID, year: int, month: int, a: date, b: date, grant_id: uuid.UUID | None) -> list[dict]:
    """Rândurile completate din contracte: câte unul pe proiectul (finanțarea) activ în perioadă."""
    grants = _grants(db, org)
    rows = []
    for c in sorted(_contracts(db, org, a, b), key=lambda x: (x.person.full_name, x.start_date)):
        funding = [f for f in c.funding if f.valid_from <= b and (f.valid_to is None or f.valid_to >= a)]
        if grant_id:
            funding = [f for f in funding if f.grant_id == grant_id]
            if not funding:
                continue
        parts = [(f.grant_id, f.budget_line_id, Decimal(f.share_percent)) for f in funding] or [(None, None, Decimal(100))]
        for i, (gid, line, share) in enumerate(parts, 1):
            rows.append({
                "contract_id": str(c.id), "grant_id": str(gid) if gid else None, "budget_line_id": str(line) if line else None,
                "share": _s(share), "description": _describe(db, i, grants.get(gid) if gid else None, c, share),
                "cells": _fill(db, c, share, year, month, a, b),
            })  # fmt: skip
    return rows


def _out(db: Session, org: uuid.UUID, ts: Timesheet | None, head: dict, rows: list[dict]) -> dict:
    year, month = head["year"], head["month"]
    a, b = head["period_from"], head["period_to"]
    hol = holidays(year)
    contracts = {
        c.id: c
        for c in db.scalars(
            select(Contract).where(Contract.id.in_([uuid.UUID(r["contract_id"]) for r in rows])).options(selectinload(Contract.person))
        )
    }
    grants = _grants(db, org)
    out_rows = []
    for r in rows:
        c = contracts.get(uuid.UUID(r["contract_id"]))
        if c is None:
            continue
        cells = norm_cells(r["cells"])
        norm_days, norm_hours = _norm(c, a, b)
        g = grants.get(uuid.UUID(r["grant_id"])) if r.get("grant_id") else None
        out_rows.append({
            **r, "cells": cells, "person_id": str(c.person_id), "person_name": c.person.full_name, "contract_number": c.number,
            "position": c.position, "grant_code": g.code if g else None, "norm_days": norm_days, "norm_hours": _s(norm_hours),
            "totals": row_totals(cells),
        })  # fmt: skip
    g = grants.get(head["grant_id"]) if head.get("grant_id") else None
    return {
        "id": str(ts.id) if ts else None, "exists": ts is not None, "status": ts.status if ts else "draft",
        "year": year, "month": month, "period_kind": head["period_kind"], "period_label": PERIODS[head["period_kind"]],
        "period_from": a.isoformat(), "period_to": b.isoformat(),
        "grant_id": str(head["grant_id"]) if head.get("grant_id") else None, "grant_code": g.code if g else None,
        "grant_title": g.title if g else None,
        "doc_number": head.get("doc_number"), "doc_date": (head.get("doc_date") or b).isoformat(),
        "approver_name": head.get("approver_name"), "approver_position": head.get("approver_position"), "comment": head.get("comment"),
        "days": [{"day": d, "weekday": WEEKDAYS[date(year, month, d).weekday()],
                  "rest": date(year, month, d).weekday() >= 5 or date(year, month, d) in hol,
                  "holiday": hol.get(date(year, month, d)), "in_period": a <= date(year, month, d) <= b}
                 for d in range(1, month_days(year, month) + 1)],  # fmt: skip
        "codes": [{"code": k, "label": v} for k, v in CODES.items()],
        "periods": [{"kind": k, "label": v} for k, v in PERIODS.items()],
        "rows": out_rows,
    }


def _head(ts: Timesheet) -> dict:
    return {
        "year": ts.year, "month": ts.month, "period_kind": ts.period_kind, "period_from": ts.period_from, "period_to": ts.period_to,
        "grant_id": ts.grant_id, "doc_number": ts.doc_number, "doc_date": ts.doc_date, "approver_name": ts.approver_name,
        "approver_position": ts.approver_position, "comment": ts.comment,
    }  # fmt: skip


def _last_approver(db: Session, org: uuid.UUID) -> tuple[str | None, str | None]:
    last = db.scalar(
        select(Timesheet).where(Timesheet.organization_id == org, Timesheet.approver_name.is_not(None)).order_by(Timesheet.doc_date.desc()).limit(1)
    )
    return (last.approver_name, last.approver_position) if last else (None, None)


def _get(db: Session, org: uuid.UUID, ts_id: uuid.UUID, lock: bool = False) -> Timesheet:
    q = select(Timesheet).where(Timesheet.id == ts_id, Timesheet.organization_id == org)
    ts = db.scalar(q.with_for_update() if lock else q)
    if ts is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pontajul nu a fost găsit")
    return ts


def _check_open(db: Session, org: uuid.UUID, year: int, month: int) -> None:
    period = get_period(db, org, year, month)
    if period is not None and period.is_closed:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Salariile pe {month:02d}.{year} sunt închise")


@router.get("")
def list_timesheets(year: int | None = None, month: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Timesheet).where(Timesheet.organization_id == ctx.organization_id)
    if year:
        q = q.where(Timesheet.year == year)
    if month:
        q = q.where(Timesheet.month == month)
    grants = _grants(db, ctx.organization_id)
    out = []
    for ts in db.scalars(q.order_by(Timesheet.year.desc(), Timesheet.month.desc(), Timesheet.period_from, Timesheet.doc_number)):
        people = {r["contract_id"] for r in ts.rows}
        hours = sum((Decimal(row_totals(norm_cells(r["cells"]))["worked_hours"]) for r in ts.rows), Decimal(0))
        g = grants.get(ts.grant_id) if ts.grant_id else None
        out.append({
            "id": str(ts.id), "doc_number": ts.doc_number, "doc_date": ts.doc_date.isoformat() if ts.doc_date else None,
            "year": ts.year, "month": ts.month, "period_kind": ts.period_kind, "period_label": PERIODS.get(ts.period_kind, ts.period_kind),
            "period_from": ts.period_from.isoformat(), "period_to": ts.period_to.isoformat(), "grant_code": g.code if g else None,
            "status": ts.status, "contracts": len(people), "hours": _s(hours),
        })  # fmt: skip
    return out


@router.get("/new")
def new_timesheet(
    year: int, month: int, period_kind: str = "month", period_from: date | None = None, period_to: date | None = None,
    grant_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db),
) -> dict:
    """Un pontaj nou, completat din grafice și contracte (nu se salvează)."""
    if period_kind not in PERIODS or not 1 <= month <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Perioadă necunoscută")
    a, b = period_bounds(year, month, period_kind, period_from, period_to)
    name, position = _last_approver(db, ctx.organization_id)
    head = {"year": year, "month": month, "period_kind": period_kind, "period_from": a, "period_to": b, "grant_id": grant_id,
            "doc_number": None, "doc_date": b, "approver_name": name, "approver_position": position, "comment": None}  # fmt: skip
    return _out(db, ctx.organization_id, None, head, fill_rows(db, ctx.organization_id, year, month, a, b, grant_id))


@router.get("/{timesheet_id}")
def get_timesheet(timesheet_id: uuid.UUID, fresh: bool = False, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Pontajul salvat; `fresh` = „Completează”: rândurile refăcute din grafice (antetul rămâne)."""
    ts = _get(db, ctx.organization_id, timesheet_id)
    rows = fill_rows(db, ctx.organization_id, ts.year, ts.month, ts.period_from, ts.period_to, ts.grant_id) if fresh else ts.rows
    return _out(db, ctx.organization_id, ts, _head(ts), rows)


def _apply(db: Session, ctx: OrgContext, ts: Timesheet, body: TimesheetIn) -> None:
    a, b = period_bounds(body.year, body.month, body.period_kind, body.period_from, body.period_to)
    n = month_days(body.year, body.month)
    allowed = {c.id: c for c in _contracts(db, ctx.organization_id, a, b)}
    grants = _grants(db, ctx.organization_id)
    if body.grant_id and body.grant_id not in grants:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Proiectul nu aparține organizației")
    rows = []
    for r in body.rows:
        if r.contract_id not in allowed:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contractul nu este un CIM activ în perioada pontajului")
        if r.grant_id and r.grant_id not in grants:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Proiectul rândului nu aparține organizației")
        if len(r.cells) != n:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Luna are {n} zile; rândul are {len(r.cells)} celule")
        for i, cell in enumerate(r.cells, 1):
            if cell.c and cell.c not in CODES:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Cod necunoscut „{cell.c}” în ziua {i}")
            if (cell.c or cell.h) and not a <= date(body.year, body.month, i) <= b:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Ziua {i} e în afara perioadei pontajului")
        rows.append({
            "contract_id": str(r.contract_id), "grant_id": str(r.grant_id) if r.grant_id else None,
            "budget_line_id": str(r.budget_line_id) if r.budget_line_id else None, "share": _s(r.share),
            "description": r.description, "cells": [{"c": x.c, "h": _s(_h(x.h)) if x.h else None} for x in r.cells],
        })  # fmt: skip
    for c_id in {r.contract_id for r in body.rows}:
        per_day = [Decimal(0)] * n
        for r in body.rows:
            if r.contract_id == c_id:
                for i, x in enumerate(r.cells):
                    per_day[i] += x.h or 0
        over = next((i + 1 for i, h in enumerate(per_day) if h > 24), None)
        if over:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{allowed[c_id].person.full_name}: peste 24 de ore în ziua {over}")
    ts.year, ts.month, ts.period_kind, ts.period_from, ts.period_to = body.year, body.month, body.period_kind, a, b
    ts.grant_id, ts.doc_number, ts.doc_date = body.grant_id, (body.doc_number or "").strip() or None, body.doc_date or b
    ts.approver_name, ts.approver_position, ts.comment = body.approver_name, body.approver_position, body.comment
    ts.rows = rows


def _next_number(db: Session, org: uuid.UUID, year: int) -> str:
    nums = [t.doc_number for t in db.scalars(select(Timesheet).where(Timesheet.organization_id == org, Timesheet.year == year))]
    return str(max([int(x) for x in nums if x and x.isdigit()] or [0]) + 1)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_timesheet(body: TimesheetIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    _check_open(db, ctx.organization_id, body.year, body.month)
    ts = Timesheet(organization_id=ctx.organization_id, status="draft")
    _apply(db, ctx, ts, body)
    ts.doc_number = ts.doc_number or _next_number(db, ctx.organization_id, body.year)
    db.add(ts)
    db.flush()
    write_audit(db, action="create", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(db, ctx.organization_id, ts, _head(ts), ts.rows)


@router.put("/{timesheet_id}")
def update_timesheet(timesheet_id: uuid.UUID, body: TimesheetIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    ts = _get(db, ctx.organization_id, timesheet_id, lock=True)
    _check_open(db, ctx.organization_id, ts.year, ts.month)
    if ts.status == "validated":
        raise HTTPException(status.HTTP_409_CONFLICT, "Pontajul e validat; revocați validarea pentru a-l modifica")
    _check_open(db, ctx.organization_id, body.year, body.month)
    _apply(db, ctx, ts, body)
    write_audit(db, action="update", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(db, ctx.organization_id, ts, _head(ts), ts.rows)


@router.delete("/{timesheet_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_timesheet(timesheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    ts = _get(db, ctx.organization_id, timesheet_id, lock=True)
    if ts.status == "validated":
        raise HTTPException(status.HTTP_409_CONFLICT, "Pontajul e validat; revocați validarea înainte de ștergere")
    write_audit(db, action="delete", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.delete(ts)
    db.commit()


def sync_month(db: Session, org: uuid.UUID, year: int, month: int, contract_ids: set[str]) -> None:
    """Zilele lucrate ale lunii pe contract = zilele cu ore (sau deplasare) din toate pontajele validate ale lunii."""
    start, end = date(year, month, 1), date(year, month, month_days(year, month))
    validated = list(
        db.scalars(select(Timesheet).where(Timesheet.organization_id == org, Timesheet.year == year, Timesheet.month == month, Timesheet.status == "validated"))
    )
    for cid in contract_ids:
        days: set[int] = set()
        found = False
        for ts in validated:
            for r in ts.rows:
                if r["contract_id"] == cid:
                    found = True
                    days |= {i for i, x in enumerate(norm_cells(r["cells"])) if worked_day(x)}
        contract = db.get(Contract, uuid.UUID(cid))
        inp = db.scalar(select(PayrollInput).where(PayrollInput.contract_id == contract.id, PayrollInput.year == year, PayrollInput.month == month))
        if not found:
            if inp is not None:
                inp.worked_days = None  # fără pontaj validat: calculul ia toate zilele graficului
            continue
        a, b = max(start, contract.start_date), min(end, contract.end_date) if contract.end_date else end
        available = schedule_days(db, contract, a, b)
        if inp is None:
            inp = PayrollInput(contract_id=contract.id, year=year, month=month, sick_benefit=Decimal(0))
            db.add(inp)
        inp.worked_days = min(len(days), available)  # munca în zilele libere ale graficului se plătește separat


@router.post("/{timesheet_id}/validate")
def validate_timesheet(timesheet_id: uuid.UUID, body: TimesheetIn | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Salvează (dacă vine documentul) și validează: zilele lucrate trec în calculul salariului lunii."""
    ctx.require(POSTING_ROLES)
    ts = _get(db, ctx.organization_id, timesheet_id, lock=True)
    _check_open(db, ctx.organization_id, ts.year, ts.month)
    if body is not None and ts.status != "validated":
        _apply(db, ctx, ts, body)
    ts.status = "validated"
    db.flush()
    sync_month(db, ctx.organization_id, ts.year, ts.month, {r["contract_id"] for r in ts.rows})
    write_audit(db, action="validate", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(db, ctx.organization_id, ts, _head(ts), ts.rows)


@router.post("/{timesheet_id}/unvalidate")
def unvalidate_timesheet(timesheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    ts = _get(db, ctx.organization_id, timesheet_id, lock=True)
    _check_open(db, ctx.organization_id, ts.year, ts.month)
    ts.status = "draft"
    db.flush()
    sync_month(db, ctx.organization_id, ts.year, ts.month, {r["contract_id"] for r in ts.rows})
    write_audit(db, action="unvalidate", entity="timesheets", entity_id=ts.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _out(db, ctx.organization_id, ts, _head(ts), ts.rows)


def month_hours(db: Session, org: uuid.UUID, year: int, month: int) -> dict[str, dict]:
    """Zilele și orele lucrate pe contract în luna dată, din pontajele validate (pentru fluturași)."""
    out: dict[str, dict] = {}
    for ts in db.scalars(select(Timesheet).where(Timesheet.organization_id == org, Timesheet.year == year, Timesheet.month == month, Timesheet.status == "validated")):
        for r in ts.rows:
            cells = norm_cells(r["cells"])
            x = out.setdefault(r["contract_id"], {"days": set(), "hours": Decimal(0)})
            x["days"] |= {i for i, c in enumerate(cells) if worked_day(c)}
            x["hours"] += sum((Decimal(str(c["h"])) for c in cells if c.get("h")), Decimal(0))
    return {k: {"worked_days": len(v["days"]), "worked_hours": _s(v["hours"])} for k, v in out.items()}
