"""Datele formularelor tipărite de salarii (ca în 1C): Fișa personală (Anexa nr. 8 la Regulamentul privind
reținerea impozitului pe venit din salariu) și fluturașii lunii (Расчетный листок). Pagina le așază pe formular."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.core import crypto
from app.core.db import get_db
from app.core.enums import ContractType
from app.l5.models import PaySheet, PaySheetLine
from app.month_close.depreciation import month_bounds
from app.payroll.models import Contract, ExemptionClaim, PayrollEntry, PayrollInput, PayrollPeriod, Person, Timesheet
from app.payroll.service import period_entries
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/print", tags=["formulare tipărite"])
Z = Decimal(0)

EXEMPTION_NAMES = {
    "personal": "Scutire personală", "personal_major": "Scutire personală majorată", "spouse": "Scutire pentru soț/soție",
    "dependents": "Scutire pentru persoane întreținute", "disabled_dependents": "Scutire pentru întreținuți cu dizabilități",
}  # fmt: skip


def _d(v) -> Decimal:
    return Decimal(v) if v is not None else Z


def _s(v: Decimal) -> str:
    return f"{v:.2f}"


def _org(db: Session, org: uuid.UUID) -> Organization:
    o = db.get(Organization, org)
    if o is None:
        raise HTTPException(404, "Organizația nu a fost găsită")
    return o


def _paid_dates(db: Session, org: uuid.UUID, year: int, person_id: uuid.UUID | None = None) -> dict:
    """Data plății salariului pe (persoană, lună), din borderourile achitate."""
    q = (
        select(PaySheetLine.person_id, PaySheet.month, PaySheetLine.paid_date, PaySheet.sheet_date, PaySheetLine.amount)
        .join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
        .where(PaySheet.organization_id == org, PaySheet.year == year, PaySheetLine.status == "paid")
    )
    if person_id:
        q = q.where(PaySheetLine.person_id == person_id)
    out: dict = {}
    for pid, month, paid, sheet_date, amount in db.execute(q):
        key = (pid, month)
        d = paid or sheet_date
        cur = out.setdefault(key, {"date": d, "amount": Z})
        cur["date"] = max(cur["date"], d) if cur["date"] and d else (cur["date"] or d)
        cur["amount"] += _d(amount)
    return out


@router.get("/personal-card/{person_id}/{year}")
def personal_card(person_id: uuid.UUID, year: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Fișa personală de evidență a veniturilor sub formă de salariu (Anexa nr. 8), pe anul fiscal."""
    org = ctx.organization_id
    person = db.scalar(select(Person).where(Person.id == person_id, Person.organization_id == org))
    if person is None:
        raise HTTPException(404, "Persoana nu a fost găsită")
    o = _org(db, org)
    contracts = list(db.scalars(select(Contract).where(Contract.person_id == person.id, Contract.type == ContractType.cim)))
    entries = db.execute(
        select(PayrollEntry, PayrollPeriod.month)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year, Contract.person_id == person.id,
               Contract.type == ContractType.cim)
    ).all()  # fmt: skip
    months: dict[int, dict] = defaultdict(lambda: {"gross": Z, "ex": Z, "cnam": Z, "taxable": Z, "tax": Z})
    for e, m in entries:
        x = months[m]
        x["gross"] += _d(e.gross)
        x["ex"] += _d(e.personal_exemption) + _d(e.dependents_exemption)
        x["cnam"] += _d(e.cnam_employee)
        x["taxable"] += _d(e.taxable_income)
        x["tax"] += _d(e.income_tax)
    paid = _paid_dates(db, org, year, person.id)
    rows, cum = [], {"gross": Z, "cnam_base": Z, "cnam": Z, "taxable": Z, "tax": Z}
    for i, m in enumerate(sorted(months), 1):
        x = months[m]
        for k, v in (("gross", x["gross"]), ("cnam_base", x["gross"]), ("cnam", x["cnam"]), ("taxable", x["taxable"]), ("tax", x["tax"])):
            cum[k] += v
        _, end = month_bounds(year, m)
        p = paid.get((person.id, m))
        rows.append({
            "month": m, "date": (p["date"] if p and p["date"] else end).isoformat(),
            "income": _s(x["gross"]), "income_cum": _s(cum["gross"]), "months": i, "exemptions": _s(x["ex"]),
            "cnam_base_cum": _s(cum["cnam_base"]), "cnam_cum": _s(cum["cnam"]), "taxable_cum": _s(cum["taxable"]),
            "tax_cum": _s(cum["tax"]), "tax": _s(x["tax"]),
        })  # fmt: skip
    claims = list(
        db.scalars(select(ExemptionClaim).where(ExemptionClaim.person_id == person.id).order_by(ExemptionClaim.valid_from))
    )
    year_start, year_end = date(year, 1, 1), date(year, 12, 31)
    claims = [c for c in claims if c.valid_from <= year_end and (c.valid_to is None or c.valid_to >= year_start)]
    starts = [c.start_date for c in contracts if c.start_date <= year_end]
    ends = [c.end_date for c in contracts if c.end_date and year_start <= c.end_date <= year_end]
    open_ = any(c.end_date is None or c.end_date > year_end for c in contracts)
    try:
        idnp = crypto.decrypt(person.idnp_enc)
    except Exception:  # noqa: BLE001 — cheie schimbată: formularul se tipărește fără IDNP
        idnp = ""
    return {
        "year": year,
        "employer": {"name": o.name, "idno": o.idno},
        "employee": {"name": person.full_name, "idnp": idnp, "hired": min(starts).isoformat() if starts else None,
                     "dismissed": max(ends).isoformat() if ends and not open_ else None},  # fmt: skip
        "claims": [{"date": c.valid_from.isoformat(), "kind": EXEMPTION_NAMES.get(c.kind, c.kind), "dependents": c.dependents_count or 0} for c in claims],
        "monthly_exemptions": [_s(months[m]["ex"]) if m in months else "" for m in range(1, 13)],
        "total_exemptions": _s(sum((x["ex"] for x in months.values()), Z)),
        "rows": rows,
    }


@router.get("/payslips/{year}/{month}")
def payslips(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Fluturașii lunii: pe fiecare angajat, zilele lucrate, calculat, reținut, de plată."""
    org = ctx.organization_id
    o = _org(db, org)
    start, end = month_bounds(year, month)
    inputs = {
        i.contract_id: i
        for i in db.scalars(select(PayrollInput).where(PayrollInput.year == year, PayrollInput.month == month))
    }
    ts = db.scalar(select(Timesheet).where(Timesheet.organization_id == org, Timesheet.year == year, Timesheet.month == month))
    hours = {}
    if ts:
        from app.payroll.timesheet import _totals

        hours = {r["contract_id"]: _totals(r["cells"]) for r in ts.rows}
    paid = _paid_dates(db, org, year)
    people: dict[uuid.UUID, dict] = {}
    for r in period_entries(db, org, year, month):
        e, c = r.entry, r.contract
        p = people.setdefault(r.person.id, {"person_id": str(r.person.id), "person_name": r.person.full_name, "lines": [],
                                            "gross": Z, "cnam": Z, "income_tax": Z, "exemptions": Z, "net": Z, "cnas_employer": Z})  # fmt: skip
        inp = inputs.get(c.id)
        t = hours.get(str(c.id), {})
        p["lines"].append({
            "contract": c.number or ("CIM" if c.type == ContractType.cim else "contract civil"), "position": c.position,
            "income_code": e.income_code, "period": f"{(e.period_start or start).isoformat()} – {(e.period_end or end).isoformat()}",
            "worked_days": t.get("worked_days", inp.worked_days if inp else None), "worked_hours": t.get("worked_hours"),
            "gross": _s(_d(e.gross)), "sick_benefit": _s(_d(e.sick_benefit)),
        })  # fmt: skip
        p["gross"] += _d(e.gross)
        p["cnam"] += _d(e.cnam_employee)
        p["income_tax"] += _d(e.income_tax)
        p["exemptions"] += _d(e.personal_exemption) + _d(e.dependents_exemption)
        p["net"] += _d(e.net)
        p["cnas_employer"] += _d(e.cnas_employer)
    out = []
    for pid, p in people.items():
        pd = paid.get((pid, month))
        p["paid"] = pd["amount"] if pd else Z
        p["to_pay"] = p["net"] - p["paid"]
        out.append({k: _s(v) if isinstance(v, Decimal) else v for k, v in p.items()})
    return {"year": year, "month": month, "employer": {"name": o.name, "idno": o.idno}, "people": out}
