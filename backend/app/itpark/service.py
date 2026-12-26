"""Impozitul unic al rezidenților IT Park (Legea nr. 77/2016): 7% din venitul din vânzări al lunii, dar nu mai puțin
de 30% din salariul mediu lunar pe economie prognozat × numărul de angajați. Impozitul unic include impozitul pe
venit din salarii, CNAS și CNAM (salariile rezidentului se calculează fără ele — `app.payroll.calc`).

Setările din Politica contabilă: `it_park_resident` (da/nu), `it_park_avg_salary` (salariul mediu prognozat al anului,
lei — aprobat de Guvern), conturile `it_park_revenue_accounts` (implicit 611), `it_park_expense_account`
(implicit 731) și `it_park_tax_account` (implicit 534). Declarația: IU17, până pe 25 a lunii următoare.
"""

import calendar
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.core.enums import ContractType
from app.documents.models import Document
from app.payroll.models import Contract, Person
from app.posting.engine import PostingError, post_document, unpost_document
from app.posting.models import EntryLine
from app.posting.rules import policy_in_force

RATE = Decimal("7")
MIN_SHARE = Decimal("0.30")
CENT = Decimal("0.01")


@dataclass
class ItParkMonth:
    year: int
    month: int
    revenue: Decimal
    employees: int
    avg_salary: Decimal
    tax_rate_part: Decimal  # 7% din venit
    minimum: Decimal  # 30% × salariul mediu × angajați
    tax: Decimal
    applied: str  # rate | minimum
    expense_account: str
    tax_account: str


def _settings(db: Session, org: uuid.UUID, on: date) -> dict:
    policy = policy_in_force(db, org, on)
    s = (policy.settings or {}) if policy else {}
    if not s.get("it_park_resident"):
        raise PostingError("Organizația nu este marcată rezident IT Park (Politica contabilă)")
    return s


def compute(db: Session, org: uuid.UUID, year: int, month: int) -> ItParkMonth:
    start, end = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    s = _settings(db, org, end)
    avg = s.get("it_park_avg_salary")
    if not avg:
        raise PostingError("Indicați salariul mediu lunar pe economie prognozat (Politica contabilă → IT Park)")
    avg = Decimal(str(avg))
    prefixes = s.get("it_park_revenue_accounts") or ["611"]
    rev_ids = [a for a, code in db.execute(select(Account.id, Account.code).where(Account.organization_id == org))
               if any(code == p or code.startswith(p + ".") or code.startswith(p) for p in prefixes)]  # fmt: skip
    revenue = Decimal(0)
    if rev_ids:
        credit = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
            EntryLine.organization_id == org, EntryLine.entry_date.between(start, end), EntryLine.credit_account_id.in_(rev_ids),
            EntryLine.debit_account_id.not_in(rev_ids)))  # fmt: skip
        returns = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).join(Account, Account.id == EntryLine.credit_account_id).where(
            EntryLine.organization_id == org, EntryLine.entry_date.between(start, end), EntryLine.debit_account_id.in_(rev_ids),
            ~Account.code.like("35%")))  # fmt: skip  — închiderea anului (Dt 611 Kt 351) nu e retur
        revenue = Decimal(credit) - Decimal(returns)
    employees = db.scalar(select(func.count(func.distinct(Contract.person_id))).join(Person, Person.id == Contract.person_id).where(
        Person.organization_id == org, Contract.type == ContractType.cim, Contract.start_date <= end,
        or_(Contract.end_date.is_(None), Contract.end_date >= start))) or 0  # fmt: skip
    part = (revenue * RATE / 100).quantize(CENT, ROUND_HALF_UP)
    minimum = (avg * MIN_SHARE * employees).quantize(CENT, ROUND_HALF_UP)
    tax = max(part, minimum)
    return ItParkMonth(year, month, revenue, employees, avg, part, minimum, tax, "rate" if part >= minimum else "minimum",
                       s.get("it_park_expense_account") or "731", s.get("it_park_tax_account") or "534")  # fmt: skip


def _number(year: int, month: int) -> str:
    return f"IU-{year}-{month:02d}"


def existing(db: Session, org: uuid.UUID, year: int, month: int) -> Document | None:
    return db.scalar(select(Document).where(Document.organization_id == org, Document.doc_number == _number(year, month),
                                            Document.deletion_mark.is_not(True)))  # fmt: skip


def post(db: Session, org: uuid.UUID, user_id, year: int, month: int) -> tuple[ItParkMonth, uuid.UUID]:
    """Dt cheltuiala (731) — Kt datoria față de buget (534); recalcularea înlocuiește documentul lunii."""
    from app.l6.service import LineSpec, line_inputs, new_document

    m = compute(db, org, year, month)
    if m.tax <= 0:
        raise PostingError("Impozitul unic al lunii este 0")
    old = existing(db, org, year, month)
    if old is not None:
        if old.is_posted:
            unpost_document(db, organization_id=org, document_id=old.id, user_id=user_id)
        old.deletion_mark = True
    end = date(year, month, calendar.monthrange(year, month)[1])
    note = "7% din venit" if m.applied == "rate" else f"minimul: 30% × {m.avg_salary} × {m.employees} angajați"
    spec = LineSpec(debit=m.expense_account, credit=m.tax_account, amount=m.tax,
                    description=f"Impozitul unic IT Park {month:02d}.{year} ({note})")  # fmt: skip
    doc = new_document(db, org, _number(year, month), end, user_id, None, m.tax)
    post_document(db, organization_id=org, document_id=doc.id, lines=line_inputs(db, org, [spec], end), user_id=user_id,
                  rule_refs=["itpark.single_tax"])  # fmt: skip
    return m, doc.id
