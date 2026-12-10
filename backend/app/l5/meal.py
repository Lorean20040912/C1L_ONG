"""Tichete de masă (1C: РасчетТалоновНаПитание / ТалоныНаПитание).

Ca în 1C: numărul de tichete = zilele lucrate (> 4 ore) din luna calculată; la graficul pe ore: ore / 8, rotunjit.
Suma = nominal × număr; contribuția (dacă organizația aplică o cotă) = suma × cotă / 100.
Calculul: Dt cheltuială — Kt 532.2.1 „Obligații față de personal privind tichetele de masă”;
cumpărarea și eliberarea tichetelor merg prin „Documente bănești” (246.1).
"""

import uuid
from dataclasses import dataclass

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.core.enums import ContractType
from app.core.holidays import working_days
from app.l6.service import LineSpec, line_inputs, new_document
from app.month_close.depreciation import month_bounds
from app.posting.engine import PostingError, post_document

CENT = Decimal("0.01")
LIABILITY = "532.2.1"


@dataclass
class MealRow:
    person_id: uuid.UUID
    name: str
    days: int
    tickets: int
    amount: Decimal
    contribution: Decimal


def _days(entry, contract, year: int, month: int) -> int:
    wd = (entry.calc_details or {}).get("working_days") or {}
    if "worked" in wd:
        return int(wd["worked"])
    start, end = month_bounds(year, month)
    s, e = max(start, contract.start_date), min(end, contract.end_date) if contract.end_date else end
    return working_days(s, e) if s <= e else 0


def calc(db: Session, org: uuid.UUID, year: int, month: int, nominal: Decimal, contribution_rate: Decimal = Decimal(0),
         hours_per_day: dict[uuid.UUID, Decimal] | None = None) -> list[MealRow]:
    from app.payroll.service import period_entries

    if nominal <= 0:
        raise PostingError("Valoarea nominală a tichetului trebuie să fie pozitivă")
    rows: dict[uuid.UUID, MealRow] = {}
    for r in period_entries(db, org, year, month):
        if r.contract.type != ContractType.cim:
            continue
        days = _days(r.entry, r.contract, year, month)
        hpd = (hours_per_day or {}).get(r.person.id)
        tickets = int((Decimal(days) * hpd / 8).quantize(Decimal(1), ROUND_HALF_UP)) if hpd is not None else days
        row = rows.setdefault(r.person.id, MealRow(r.person.id, r.person.full_name, 0, 0, Decimal(0), Decimal(0)))
        row.days, row.tickets = max(row.days, days), max(row.tickets, tickets)  # un singur rând pe persoană (ca în 1C)
    if not rows:
        raise PostingError(f"Nu există calculul salariului pe {month:02d}.{year}")
    for row in rows.values():
        row.amount = (nominal * row.tickets).quantize(CENT, ROUND_HALF_UP)
        row.contribution = (row.amount * contribution_rate / 100).quantize(CENT, ROUND_HALF_UP)
    return sorted(rows.values(), key=lambda x: x.name)


def _resolve(db: Session, org: uuid.UUID, code: str) -> str:
    codes = {c for c, in db.execute(select(Account.code).where(Account.organization_id == org, Account.is_group.is_not(True)))}
    while code not in codes and "." in code:
        code = code.rsplit(".", 1)[0]
    return code


def post(db: Session, org: uuid.UUID, user_id, year: int, month: int, rows: list[MealRow], expense_account: str,
         contribution_account: str = "533", grant_id: uuid.UUID | None = None) -> uuid.UUID:
    end = month_bounds(year, month)[1]
    liab, exp = _resolve(db, org, LIABILITY), _resolve(db, org, expense_account)
    specs = [LineSpec(debit=exp, credit=liab, amount=r.amount, grant_id=grant_id,
                      description=f"Calcularea tichetelor de masă {month:02d}.{year} — {r.name} ({r.tickets} tichete)") for r in rows if r.amount > 0]
    specs += [LineSpec(debit=exp, credit=_resolve(db, org, contribution_account), amount=r.contribution, grant_id=grant_id,
                       description=f"Contribuții pe tichetele de masă {month:02d}.{year} — {r.name}") for r in rows if r.contribution > 0]
    if not specs:
        raise PostingError("Nicio sumă de înregistrat")
    total = sum((r.amount + r.contribution for r in rows), Decimal(0))
    doc = new_document(db, org, f"TM-{year}-{month:02d}", end, user_id, None, total)
    post_document(db, organization_id=org, document_id=doc.id, lines=line_inputs(db, org, specs, end), user_id=user_id, rule_refs=["l5.meal_tickets"])
    return doc.id



