"""Rezerva de concedii (1C: НачислениеОценочныхОбязательствПоОтпускам, CommonModules.РезервОтпусков).

Două metode, ca în 1C:
- metoda obligațiilor: rezerva necesară = media zilnică × zilele de concediu rămase; contribuțiile = rezerva × cota CNAS;
  se înregistrează diferența față de soldul existent al contului de rezervă (pozitivă — se constituie, negativă — se diminuează);
- metoda normativă: rezerva lunii = fondul de salarii al lunii × normativul %; contribuțiile = CNAS-ul lunii × normativul %.
Conturi (planul 1C): 538.1.1 rezerva pentru remunerații, 538.1.2 rezerva pentru contribuții; Dt contul cheltuielii.
"""

import calendar
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.core.enums import ContractType
from app.l6.service import LineSpec, line_inputs, new_document
from app.payroll.models import Contract, Person
from app.posting.engine import PostingError, post_document
from app.posting.models import EntryLine

CENT = Decimal("0.01")
RESERVE = "538.1.1"
RESERVE_CONTRIB = "538.1.2"


@dataclass
class ReserveRow:
    person_id: uuid.UUID
    name: str
    remaining_days: Decimal = Decimal(0)
    avg_daily: Decimal = Decimal(0)
    reserve: Decimal = Decimal(0)
    contributions: Decimal = Decimal(0)


@dataclass
class ReservePlan:
    method: str
    rows: list[ReserveRow] = field(default_factory=list)
    required: Decimal = Decimal(0)  # metoda obligațiilor: rezerva necesară la sfârșitul lunii; normativ: suma lunii
    required_contrib: Decimal = Decimal(0)
    balance: Decimal = Decimal(0)  # soldul creditor existent al contului de rezervă
    balance_contrib: Decimal = Decimal(0)
    charge: Decimal = Decimal(0)  # de înregistrat (negativ = diminuare)
    charge_contrib: Decimal = Decimal(0)


def _codes(db: Session, org: uuid.UUID) -> set[str]:
    return {c for c, in db.execute(select(Account.code).where(Account.organization_id == org, Account.is_group.is_not(True)))}


def _resolve(codes: set[str], code: str) -> str:
    while code not in codes and "." in code:
        code = code.rsplit(".", 1)[0]
    return code


def _credit_balance(db: Session, org: uuid.UUID, code: str, on: date) -> Decimal:
    acc = db.scalar(select(Account.id).where(Account.organization_id == org, Account.code == code))
    if acc is None:
        return Decimal(0)
    from app.catalogs.subaccounts import family_of

    ids = family_of(db, acc)
    k = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(EntryLine.organization_id == org, EntryLine.credit_account_id.in_(ids), EntryLine.entry_date <= on))
    d = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(EntryLine.organization_id == org, EntryLine.debit_account_id.in_(ids), EntryLine.entry_date <= on))
    return Decimal(k) - Decimal(d)


def plan(db: Session, org: uuid.UUID, year: int, month: int, *, method: str = "obligations", normative_pct: Decimal | None = None,
         days_per_year: int = 28) -> ReservePlan:
    from app.l5 import reports
    from app.l5.service import average_daily
    from app.payroll.calc import rate_in_force

    if method not in ("obligations", "normative"):
        raise PostingError("Metoda: obligații sau normativă")
    end = date(year, month, calendar.monthrange(year, month)[1])
    codes = _codes(db, org)
    p = ReservePlan(method=method)
    cnas = Decimal(rate_in_force(db, "CNAS_EMPLOYER", ContractType.cim, end).value)
    if method == "normative":
        from app.payroll.service import period_entries

        if normative_pct is None or normative_pct <= 0:
            raise PostingError("Indicați normativul de constituire a rezervei, %")
        by: dict[uuid.UUID, ReserveRow] = {}
        for r in period_entries(db, org, year, month):
            if r.contract.type != ContractType.cim:
                continue
            row = by.setdefault(r.person.id, ReserveRow(r.person.id, r.person.full_name))
            row.reserve += (Decimal(r.entry.gross) * normative_pct / 100).quantize(CENT, ROUND_HALF_UP)
            row.contributions += (Decimal(r.entry.cnas_employer or 0) * normative_pct / 100).quantize(CENT, ROUND_HALF_UP)
        p.rows = sorted(by.values(), key=lambda x: x.name)
        p.charge = p.required = sum((r.reserve for r in p.rows), Decimal(0))
        p.charge_contrib = p.required_contrib = sum((r.contributions for r in p.rows), Decimal(0))
        return p
    bal = {r["person_name"]: Decimal(r["balance"]) for r in reports.leave_balance(db, org, year, month, days_per_year)["rows"]}
    seen: dict[uuid.UUID, ReserveRow] = {}
    contracts = db.execute(select(Contract, Person).join(Person, Person.id == Contract.person_id).where(
        Person.organization_id == org, Contract.type == ContractType.cim, Contract.start_date <= end,
        (Contract.end_date.is_(None)) | (Contract.end_date > end)).order_by(Person.full_name)).all()
    for c, person in contracts:
        if person.id in seen:
            continue
        days = max(Decimal(0), bal.get(person.full_name, Decimal(0)))
        avg = Decimal(average_daily(db, org, c, end + timedelta(days=1), calendar_basis=True, months=3)["avg_daily"]).quantize(CENT, ROUND_HALF_UP)
        reserve = (avg * days).quantize(CENT, ROUND_HALF_UP)
        seen[person.id] = ReserveRow(person.id, person.full_name, days, avg.quantize(Decimal("0.0001")), reserve,
                                     (reserve * cnas / 100).quantize(CENT, ROUND_HALF_UP))
    p.rows = list(seen.values())
    p.required = sum((r.reserve for r in p.rows), Decimal(0))
    p.required_contrib = sum((r.contributions for r in p.rows), Decimal(0))
    p.balance = _credit_balance(db, org, _resolve(codes, RESERVE), end)
    p.balance_contrib = _credit_balance(db, org, _resolve(codes, RESERVE_CONTRIB), end) if _resolve(codes, RESERVE_CONTRIB) != _resolve(codes, RESERVE) else Decimal(0)
    if _resolve(codes, RESERVE_CONTRIB) == _resolve(codes, RESERVE):  # același cont sintetic: soldul acoperă ambele
        p.charge = p.required + p.required_contrib - p.balance
        p.charge_contrib = Decimal(0)
    else:
        p.charge = p.required - p.balance
        p.charge_contrib = p.required_contrib - p.balance_contrib
    return p


def post(db: Session, org: uuid.UUID, user_id, year: int, month: int, p: ReservePlan, expense_account: str = "713",
         grant_id: uuid.UUID | None = None) -> uuid.UUID:
    end = date(year, month, calendar.monthrange(year, month)[1])
    codes = _codes(db, org)
    exp, res, resc = _resolve(codes, expense_account), _resolve(codes, RESERVE), _resolve(codes, RESERVE_CONTRIB)
    specs: list[LineSpec] = []
    for amount, acc, what in ((p.charge, res, "remunerații"), (p.charge_contrib, resc, "contribuții")):
        if amount > 0:
            specs.append(LineSpec(debit=exp, credit=acc, amount=amount, grant_id=grant_id, description=f"Rezerva de concedii {month:02d}.{year} — {what}"))
        elif amount < 0:
            specs.append(LineSpec(debit=acc, credit=exp, amount=-amount, grant_id=grant_id, description=f"Diminuarea rezervei de concedii {month:02d}.{year} — {what}"))
    if not specs:
        raise PostingError("Rezerva nu se modifică în această lună")
    doc = new_document(db, org, f"RC-{year}-{month:02d}", end, user_id, None, sum((s.amount for s in specs), Decimal(0)))
    post_document(db, organization_id=org, document_id=doc.id, lines=line_inputs(db, org, specs, end), user_id=user_id, rule_refs=["l5.vacation_reserve"])
    return doc.id
