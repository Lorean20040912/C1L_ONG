"""Calculul impozitului pe bunuri imobiliare (clădiri, terenuri) din registrul organizației.

Ipoteze de confirmat de contabilul-șef (vezi docs/PUNCTE-DESCHISE.md):
- impozitul anual = valoarea impozabilă × cota; se proratează pe luni calendaristice de proprietate,
  luna dobândirii / înstrăinării se numără integral;
- plata în două rate, a doua ia restul rotunjirii; termenele ratelor sunt în `INSTALLMENT_DUE`.
"""

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.localtax.models import LocalTaxObject

ZERO = Decimal(0)
CENT = Decimal("0.01")
INSTALLMENT_DUE = ((7, 15), (10, 15))  # (lună, zi) — implicit de confirmat
KIND_LABELS = {"building": "Clădire", "land": "Teren"}


@dataclass
class TaxLine:
    obj: LocalTaxObject
    months: int
    annual_tax: Decimal
    tax: Decimal


def months_owned(owned_from: date, owned_to: date | None, year: int) -> int:
    n = 0
    for m in range(1, 13):
        start, end = date(year, m, 1), date(year, m, calendar.monthrange(year, m)[1])
        if owned_from <= end and (owned_to is None or owned_to >= start):
            n += 1
    return n


def calc_object(o: LocalTaxObject, year: int) -> TaxLine:
    months = months_owned(o.owned_from, o.owned_to, year)
    annual = (o.taxable_value * o.rate_pct / 100).quantize(CENT, ROUND_HALF_UP)
    if o.exempt or months == 0:
        return TaxLine(o, months, annual, Decimal("0.00"))
    return TaxLine(o, months, annual, (annual * months / 12).quantize(CENT, ROUND_HALF_UP))


def calc_year(db: Session, organization_id, year: int, kind: str | None = None) -> list[TaxLine]:
    stmt = select(LocalTaxObject).where(LocalTaxObject.organization_id == organization_id, LocalTaxObject.is_active.is_(True))
    if kind:
        stmt = stmt.where(LocalTaxObject.kind == kind)
    lines = [calc_object(o, year) for o in db.scalars(stmt.order_by(LocalTaxObject.kind, LocalTaxObject.name))]
    return [ln for ln in lines if ln.months > 0]


def installments(total: Decimal) -> tuple[Decimal, Decimal]:
    first = (total / 2).quantize(CENT, ROUND_HALF_UP)
    return first, total - first
