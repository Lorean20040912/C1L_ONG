"""Datele ordinelor de personal, ca formularele din 1C („Печать кадровых приказов”): ordinul de angajare (T-1),
de transferare (T-5), de acordare a concediului (T-6) și de încetare a contractului (T-8). Pagina le așază pe formular."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.catalogs.models import Department
from app.core.db import get_db
from app.l5.models import Absence, HrOrder
from app.payroll.models import Contract, Person, Timesheet
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/print/hr", tags=["formulare tipărite"])

LEAVE_KINDS = {"vacation": "Concediu de odihnă anual plătit", "unpaid": "Concediu fără menținerea salariului"}
CUMUL = {"baza": "loc de muncă de bază", "intern": "prin cumul intern", "extern": "prin cumul extern"}


def _org(db: Session, ctx: OrgContext) -> dict:
    o = db.get(Organization, ctx.organization_id)
    if o is None:
        raise HTTPException(404, "Organizația nu a fost găsită")
    # funcția conducătorului: din ultimul pontaj aprobat de el, altfel „Director”
    pos = None
    if o.director_name:
        pos = db.scalar(
            select(Timesheet.approver_position)
            .where(Timesheet.organization_id == o.id, Timesheet.approver_name == o.director_name, Timesheet.approver_position.is_not(None))
            .order_by(Timesheet.doc_date.desc())
            .limit(1)
        )
    return {"org_name": o.name, "idno": o.idno, "director_name": o.director_name or "", "director_position": pos or "Director", "chief_accountant": o.chief_accountant_name or ""}


def _contract(db: Session, ctx: OrgContext, cid: uuid.UUID | None) -> Contract | None:
    if cid is None:
        return None
    c = db.get(Contract, cid)
    if c is None or db.get(Person, c.person_id).organization_id != ctx.organization_id:
        raise HTTPException(404, "Contractul nu a fost găsit")
    return c


def _tab(db: Session, person_id) -> str:
    return db.get(Person, person_id).tab_number or ""


def _dept(db: Session, did) -> str:
    d = db.get(Department, did) if did else None
    return d.name if d else ""


def _money(v) -> dict:
    v = Decimal(v or 0).quantize(Decimal("0.01"))
    return {"amount": f"{v:.2f}", "lei": str(int(v)), "bani": f"{int((v - int(v)) * 100):02d}"}


def _job(db: Session, c: Contract | None) -> dict:
    if c is None:
        return {"department": "", "position": "", "salary": _money(0), "contract_number": "", "contract_date": None}
    rate = Decimal(c.work_rate or 1)
    return {
        "department": _dept(db, c.department_id), "position": c.position or "", "salary": _money(c.gross_amount),
        "contract_number": c.number or "", "contract_date": c.start_date.isoformat(), "end_date": c.end_date.isoformat() if c.end_date else None,
        "work_rate": f"{rate:.2f}", "cumul": CUMUL.get(c.cumul_kind or ("baza" if c.is_main_job else "extern"), ""),
        "parent_number": None,
    }  # fmt: skip


def _hire(db: Session, ctx: OrgContext, c: Contract, number: str | None, doc_date: date | None) -> dict:
    job = _job(db, c)
    conditions = [job["cumul"]]
    if Decimal(job["work_rate"]) != 1:
        conditions.append(f"{Decimal(job['work_rate']).normalize():f} normă")
    conditions.append("pe durată determinată" if c.end_date else "pe durată nedeterminată")
    if c.parent_contract_id:
        parent = db.get(Contract, c.parent_contract_id)
        job["parent_number"] = f"nr. {parent.number or ''} din {parent.start_date:%d.%m.%Y}" if parent else None
    return {
        **_org(db, ctx), "form": "T-1", "number": number or c.number or "", "doc_date": (doc_date or c.start_date).isoformat(),
        "person": db.get(Person, c.person_id).full_name, "tab_number": _tab(db, c.person_id), "start_date": c.start_date.isoformat(), **job,
        "conditions": ", ".join(x for x in conditions if x), "allowance": "", "probation_months": "",
    }  # fmt: skip


@router.get("/contract/{contract_id}")
def hire_from_contract(contract_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Ordinul de angajare (T-1) pentru un contract; numărul și data din ordinul de cadre, dacă există."""
    c = _contract(db, ctx, contract_id)
    o = db.scalar(select(HrOrder).where(HrOrder.organization_id == ctx.organization_id, HrOrder.kind == "hire", HrOrder.new_contract_id == c.id).limit(1))
    return _hire(db, ctx, c, o.number if o else None, o.order_date if o else None)


@router.get("/order/{order_id}")
def hr_order(order_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    o = db.scalar(select(HrOrder).where(HrOrder.id == order_id, HrOrder.organization_id == ctx.organization_id))
    if o is None:
        raise HTTPException(404, "Ordinul nu a fost găsit")
    person = db.get(Person, o.person_id).full_name
    if o.kind == "hire":
        c = _contract(db, ctx, o.new_contract_id or o.contract_id)
        return _hire(db, ctx, c, o.number, o.order_date)
    old = _contract(db, ctx, o.contract_id)
    base = {**_org(db, ctx), "number": o.number or "", "doc_date": o.order_date.isoformat(), "person": person, "tab_number": _tab(db, o.person_id), "reason": o.reason or ""}
    if o.kind == "transfer":
        new = _contract(db, ctx, o.new_contract_id) or old
        before = _job(db, old)
        if new is old:  # transfer la aceeași dată cu începutul: contractul a fost modificat direct
            before = {**before, "position": before["position"] if not o.position else "", "department": before["department"]}
        return {**base, "form": "T-5", "start_date": o.order_date.isoformat(), "kind_label": "permanent" if new.end_date is None else "temporar",
                "old": before, "new": {**_job(db, new), "department": _dept(db, o.department_id) or _job(db, new)["department"],
                                       "position": o.position or new.position or ""},
                "salary": _money(o.gross_amount if o.gross_amount is not None else new.gross_amount), "allowance": ""}  # fmt: skip
    job = _job(db, old)
    return {**base, "form": "T-8", **job, "dismissal_date": o.order_date.isoformat(),
            "unused_leave_days": f"{Decimal(o.unused_leave_days or 0).normalize():f}" if o.unused_leave_days else "0"}  # fmt: skip


@router.get("/leave/{absence_id}")
def leave_order(absence_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Ordinul de acordare a concediului (T-6): perioada de muncă = anul de muncă (de la data angajării) în care începe concediul."""
    a = db.scalar(select(Absence).where(Absence.id == absence_id, Absence.organization_id == ctx.organization_id))
    if a is None or a.kind not in LEAVE_KINDS:
        raise HTTPException(404, "Concediul nu a fost găsit")
    c = _contract(db, ctx, a.contract_id)
    first = c.start_date
    while True:  # transferul începe un contract nou: vechimea curge de la angajarea inițială
        prev = db.scalar(select(Contract).where(Contract.person_id == c.person_id, Contract.type == c.type, Contract.is_main_job == c.is_main_job,
                                                Contract.end_date == first - timedelta(days=1)))  # fmt: skip
        if prev is None:
            break
        first = prev.start_date
    while True:
        try:
            nxt = first.replace(year=first.year + 1)
        except ValueError:  # 29 februarie
            nxt = first.replace(year=first.year + 1, day=28)
        if nxt > a.start_date:
            break
        first = nxt
    days = (a.end_date - a.start_date).days + 1
    main = a.kind == "vacation"
    leave = {"label": LEAVE_KINDS[a.kind], "days": days, "from": a.start_date.isoformat(), "to": a.end_date.isoformat()}
    return {
        **_org(db, ctx), "form": "T-6", "number": a.number or "", "doc_date": a.start_date.isoformat(), "person": db.get(Person, c.person_id).full_name,
        "tab_number": _tab(db, c.person_id), **_job(db, c), "work_from": first.isoformat(), "work_to": (nxt - timedelta(days=1)).isoformat(),
        "main": leave if main else None, "extra": None if main else leave, "total": leave, "reason": a.note or "",
    }  # fmt: skip


@router.get("/average/{absence_id}")
def average_note(absence_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """„Calculul salariului mediu” (ca în 1C la Concediu / Foaie de boală): lunile luate în calcul, zilele și formula."""
    import calendar as cal

    from app.core.holidays import holidays
    from app.l5 import service

    a = db.scalar(select(Absence).where(Absence.id == absence_id, Absence.organization_id == ctx.organization_id))
    if a is None or a.kind not in ("vacation", "sick"):
        raise HTTPException(404, "Documentul nu a fost găsit")
    c = _contract(db, ctx, a.contract_id)
    _, rows = service._past_entries(db, ctx.organization_id, c.person_id, a.start_date)
    months: dict = {}
    for e, p, _ in rows:
        m = months.setdefault((p.year, p.month), {"worked": Decimal(0), "norm": Decimal(0), "gross": Decimal(0)})
        wd = (e.calc_details or {}).get("working_days") or {}
        m["worked"] += Decimal(wd.get("worked") or 0)
        m["norm"] = max(m["norm"], Decimal(wd.get("month") or 0))
        m["gross"] += Decimal(e.gross)
    out = []
    onec = (a.details or {}).get("source") == "1C" and (a.details or {}).get("months")
    if onec:  # concediu adus din 1C: baza exact cum a calculat-o 1C
        months = {}
        out = [{"year": m["year"], "month": m["month"], "worked": str(m["worked"]), "norm": str(m["norm"]), "calendar": m["calendar"],
                "holidays": m["holidays"], "gross": f"{Decimal(m['gross']):.2f}"} for m in a.details["months"]]  # fmt: skip
    for (y, mo), m in sorted(months.items()):
        hol = sum(1 for d in holidays(y) if d.month == mo)
        out.append({"year": y, "month": mo, "worked": f"{m['worked']:g}", "norm": f"{m['norm']:g}", "calendar": cal.monthrange(y, mo)[1],
                    "holidays": hol, "gross": f"{m['gross']:.2f}"})  # fmt: skip
    hol_in = sum(1 for d in {d for y in range(a.start_date.year, a.end_date.year + 1) for d in holidays(y)} if a.start_date <= d <= a.end_date)
    days = (a.end_date - a.start_date).days + 1
    paid_days = days - hol_in
    if onec and a.details.get("paid_days"):  # zilele și sărbătorile cum le-a socotit 1C
        paid_days, hol_in = int(a.details["paid_days"]), int(a.details.get("holidays_in") or 0)
    return {
        **_org(db, ctx), "kind": a.kind, "number": a.number or "", "doc_date": a.start_date.isoformat(), "person": db.get(Person, c.person_id).full_name,
        "period_from": a.start_date.isoformat(), "period_to": a.end_date.isoformat(), "days": days, "holidays_in": hol_in, "paid_days": paid_days,
        "months": out, "source": (a.details or {}).get("source", "history"), "base_total": f"{Decimal(a.base_total or 0):.2f}",
        "base_days": f"{Decimal(a.base_days or 0).normalize():f}", "avg_daily": f"{Decimal(a.avg_daily or 0):.2f}", "percent": f"{Decimal(a.percent or 100):g}",
        "amount": f"{Decimal(a.amount):.2f}", "employer_amount": f"{Decimal(a.employer_amount):.2f}", "cnas_amount": f"{Decimal(a.cnas_amount):.2f}",
        "contract_gross": f"{Decimal(c.gross_amount):.2f}",
        # concediu din 1C împărțit pe mai multe locuri de muncă: totalul documentului 1C
        "split_1c": ({"avg": a.details.get("avg_daily_1c"), "total": a.details.get("total_1c")}
                     if onec and a.details.get("total_1c") and Decimal(a.details["total_1c"]) != Decimal(a.amount) else None),
    }  # fmt: skip


@router.get("/material-aid/{absence_id}")
def material_aid_order(absence_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """„Ordinul privind plata ajutorului material” (1C: ПриказОВыплатеМатериальнойПомощи)."""
    from app.cashfin.words import amount_words

    a = db.scalar(select(Absence).where(Absence.id == absence_id, Absence.organization_id == ctx.organization_id, Absence.kind == "material_aid"))
    if a is None:
        raise HTTPException(404, "Documentul nu a fost găsit")
    c = _contract(db, ctx, a.contract_id)
    job = _job(db, c)
    return {
        **_org(db, ctx), "form": "AM", "number": a.number or "", "doc_date": a.start_date.isoformat(), "person": db.get(Person, c.person_id).full_name,
        "tab_number": _tab(db, c.person_id), "department": job["department"], "position": job["position"],
        "amount": f"{Decimal(a.amount):.2f}", "amount_words": amount_words(Decimal(a.amount)), "reason": a.note or "",
    }  # fmt: skip


@router.get("/bonus/{absence_id}")
def bonus_order(absence_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """„Ordinul privind stimulentele angajaților” (T-11a): toate premiile cu același număr și aceeași dată intră în același ordin."""
    a = db.scalar(select(Absence).where(Absence.id == absence_id, Absence.organization_id == ctx.organization_id, Absence.kind == "bonus"))
    if a is None:
        raise HTTPException(404, "Documentul nu a fost găsit")
    q = select(Absence).where(Absence.organization_id == ctx.organization_id, Absence.kind == "bonus", Absence.start_date == a.start_date)
    same = list(db.scalars(q.where(Absence.number == a.number) if a.number else q.where(Absence.id == a.id)))
    rows = []
    for b in same:
        c = _contract(db, ctx, b.contract_id)
        job = _job(db, c)
        rows.append({"person": db.get(Person, c.person_id).full_name, "tab_number": _tab(db, c.person_id), "department": job["department"],
                     "position": job["position"], "amount": f"{Decimal(b.amount):.2f}"})  # fmt: skip
    rows.sort(key=lambda r: r["person"])
    reasons = sorted({b.note for b in same if b.note})
    return {
        **_org(db, ctx), "form": "T-11a", "number": a.number or "", "doc_date": a.start_date.isoformat(), "motive": "; ".join(reasons),
        "kind_label": "premiu", "rows": rows, "total": f"{sum((Decimal(r['amount']) for r in rows), Decimal(0)):.2f}", "reason": "",
    }  # fmt: skip
