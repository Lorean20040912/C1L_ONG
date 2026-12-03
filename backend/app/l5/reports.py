"""Rapoarte de salarii L5 (9.10): stat de plată cu reținuți/plătit, fișa de salariu pe an, contribuții CNAS/CNAM,
cheltuiala pe proiecte / linii bugetare (inclusiv ONG), restanțe la plată."""

import uuid
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Department
from app.grants.models import BudgetLine, Grant
from app.l5.models import PaySheet, PaySheetLine
from app.payroll.models import Contract, PayrollEntry, PayrollPeriod, Person
from app.payroll.service import period_entries

Z = Decimal(0)


def _f(v) -> Decimal:
    return Decimal(v) if v is not None else Z


def _paid_by_person(db: Session, org: uuid.UUID, year: int, month: int) -> tuple[dict, dict, dict]:
    paid, garn, pending = defaultdict(lambda: Z), defaultdict(lambda: Z), defaultdict(lambda: Z)
    for ln in db.scalars(
        select(PaySheetLine).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
        .where(PaySheet.organization_id == org, PaySheet.year == year, PaySheet.month == month)
    ):
        if ln.status == "paid":
            paid[ln.person_id] += _f(ln.amount)
            garn[ln.person_id] += _f(ln.garnishment)
        else:
            pending[ln.person_id] += _f(ln.amount)
            garn[ln.person_id] += 0
    return paid, garn, pending


def statement(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    rows = period_entries(db, org, year, month)
    depts = dict(db.execute(select(Department.id, Department.name).where(Department.organization_id == org)).all())
    paid, garn, _ = _paid_by_person(db, org, year, month)
    people: dict[uuid.UUID, dict] = {}
    for r in rows:
        p = people.setdefault(r.person.id, {
            "person_id": str(r.person.id), "person_name": r.person.full_name,
            "department": depts.get(r.contract.department_id, "—"), "gross": Z, "cnam": Z, "income_tax": Z, "net": Z,
            "cnas_employer": Z,
        })
        e = r.entry
        p["gross"] += _f(e.gross); p["cnam"] += _f(e.cnam_employee); p["income_tax"] += _f(e.income_tax)  # noqa: E702
        p["net"] += _f(e.net); p["cnas_employer"] += _f(e.cnas_employer)  # noqa: E702
    out = []
    for pid, p in people.items():
        p["paid"] = paid.get(pid, Z)
        p["garnishment"] = garn.get(pid, Z)
        p["balance"] = p["net"] - p["paid"] - p["garnishment"] if pid in paid else p["net"]
        out.append({k: (str(v) if isinstance(v, Decimal) else v) for k, v in p.items()})
    out.sort(key=lambda x: (x["department"], x["person_name"]))
    keys = ("gross", "cnam", "income_tax", "net", "cnas_employer", "paid", "garnishment", "balance")
    by_dept: dict[str, dict] = {}
    for row in out:
        d = by_dept.setdefault(row["department"], {k: Z for k in keys})
        for k in keys:
            d[k] += Decimal(row[k])
    return {
        "year": year, "month": month, "rows": out,
        "by_department": [{"department": k, **{kk: str(v) for kk, v in d.items()}} for k, d in sorted(by_dept.items())],
        "totals": {k: str(sum((Decimal(r[k]) for r in out), Z)) for k in keys},
    }


def payslip(db: Session, org: uuid.UUID, person_id: uuid.UUID, year: int) -> dict:
    person = db.scalar(select(Person).where(Person.id == person_id, Person.organization_id == org))
    if person is None:
        raise LookupError("Angajatul nu a fost găsit")
    rows = db.execute(
        select(PayrollEntry, PayrollPeriod, Contract).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year, Contract.person_id == person_id)
    ).all()
    months: dict[int, dict] = {}
    for e, p, c in rows:
        m = months.setdefault(p.month, {"month": p.month, "gross": Z, "cnam": Z, "income_tax": Z, "net": Z, "cnas_employer": Z,
                                        "personal_exemption": Z, "dependents_exemption": Z})
        m["gross"] += _f(e.gross); m["cnam"] += _f(e.cnam_employee); m["income_tax"] += _f(e.income_tax)  # noqa: E702
        m["net"] += _f(e.net); m["cnas_employer"] += _f(e.cnas_employer)  # noqa: E702
        m["personal_exemption"] += _f(e.personal_exemption); m["dependents_exemption"] += _f(e.dependents_exemption)  # noqa: E702
    paid = defaultdict(lambda: Z)
    for ln, sh in db.execute(select(PaySheetLine, PaySheet).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
                             .where(PaySheet.organization_id == org, PaySheet.year == year, PaySheetLine.person_id == person_id,
                                    PaySheetLine.status == "paid")).all():
        paid[sh.month] += _f(ln.amount)
    out = []
    for mo in sorted(months):
        m = months[mo]
        out.append({k: str(v) if isinstance(v, Decimal) else v for k, v in {**m, "paid": paid.get(mo, Z)}.items()})
    keys = ("gross", "cnam", "income_tax", "net", "cnas_employer", "paid")
    return {"person_id": str(person.id), "person_name": person.full_name, "year": year, "months": out,
            "totals": {k: str(sum((Decimal(x[k]) for x in out), Z)) for k in keys}}


def contributions(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    rows = period_entries(db, org, year, month)
    people: dict[uuid.UUID, dict] = {}
    for r in rows:
        p = people.setdefault(r.person.id, {"person_name": r.person.full_name, "cpas": r.person.cpas, "cnas_base": Z, "cnas_employer": Z,
                                            "cnam_employee": Z, "income_tax": Z})
        e = r.entry
        p["cnas_base"] += _f(e.cnas_base if e.cnas_base is not None else e.gross)
        p["cnas_employer"] += _f(e.cnas_employer); p["cnam_employee"] += _f(e.cnam_employee); p["income_tax"] += _f(e.income_tax)  # noqa: E702
    out = [{k: str(v) if isinstance(v, Decimal) else v for k, v in p.items()} for p in sorted(people.values(), key=lambda x: x["person_name"])]
    keys = ("cnas_base", "cnas_employer", "cnam_employee", "income_tax")
    return {"year": year, "month": month, "rows": out, "totals": {k: str(sum((Decimal(x[k]) for x in out), Z)) for k in keys}}


def cost_by_project(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    """Cheltuiala cu salariile pe proiect / linie bugetară (brut + CNAS), din repartizarea înghețată a calculului."""
    rows = period_entries(db, org, year, month)
    lines = {str(b.id): f"{b.code} {b.name}" for b in db.scalars(select(BudgetLine).join(Grant, Grant.id == BudgetLine.grant_id).where(Grant.organization_id == org))}
    grants = {str(g.id): g.code for g in db.scalars(select(Grant).where(Grant.organization_id == org))}
    acc: dict[tuple, dict] = {}
    for r in rows:
        for part in (r.entry.calc_details or {}).get("funding", []):
            key = (part["grant_id"], part.get("budget_line_id"))
            a = acc.setdefault(key, {"grant": grants.get(part["grant_id"], part.get("grant_code")),
                                     "budget_line": lines.get(part.get("budget_line_id") or "", "—"), "gross": Z, "cnas": Z, "total": Z})
            a["gross"] += Decimal(part["gross"]); a["cnas"] += Decimal(part["cnas"])  # noqa: E702
            a["total"] = a["gross"] + a["cnas"]
    out = [{k: str(v) if isinstance(v, Decimal) else v for k, v in a.items()} for a in sorted(acc.values(), key=lambda x: (x["grant"] or "", x["budget_line"]))]
    return {"year": year, "month": month, "rows": out, "totals": {k: str(sum((Decimal(x[k]) for x in out), Z)) for k in ("gross", "cnas", "total")}}


def unpaid(db: Session, org: uuid.UUID) -> list[dict]:
    out = []
    for ln, sh, p in db.execute(
        select(PaySheetLine, PaySheet, Person).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
        .join(Person, Person.id == PaySheetLine.person_id)
        .where(PaySheet.organization_id == org, PaySheetLine.status.in_(("pending", "deposited")), PaySheet.status != "draft")
        .order_by(PaySheet.year, PaySheet.month, Person.full_name)
    ).all():
        out.append({"sheet_id": str(sh.id), "kind": sh.kind, "year": sh.year, "month": sh.month, "number": sh.number,
                    "person_name": p.full_name, "amount": str(ln.amount), "status": ln.status})
    return out
