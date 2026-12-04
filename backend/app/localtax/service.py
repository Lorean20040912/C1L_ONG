"""Calculul impozitului pe bunuri imobiliare (clădiri, terenuri) din registrul organizației.

Ipoteze de confirmat de contabilul-șef (vezi docs/PUNCTE-DESCHISE.md):
- impozitul anual = valoarea impozabilă × cota; se proratează pe luni calendaristice de proprietate,
  luna dobândirii / înstrăinării se numără integral;
- BIJ17 (forma 2021): de plătit = calculat − înlesniri; termen 25 septembrie anul curent sau 25 martie anul următor.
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
KIND_LABELS = {"building": "Clădire", "land": "Teren"}


@dataclass
class TaxLine:
    obj: LocalTaxObject
    months: int
    annual_tax: Decimal
    tax: Decimal  # calculat pe perioada de proprietate

    @property
    def due(self) -> Decimal:
        return max(self.tax - (self.obj.relief or ZERO), ZERO) if not self.obj.exempt else ZERO


def months_owned(owned_from: date, owned_to: date | None, year: int) -> int:
    n = 0
    for m in range(1, 13):
        start, end = date(year, m, 1), date(year, m, calendar.monthrange(year, m)[1])
        if owned_from <= end and (owned_to is None or owned_to >= start):
            n += 1
    return n


def annual_tax(o: LocalTaxObject) -> Decimal:
    """Terenurile BIJ17 R1–R3 cu cotă pe hectar: ha × lei/ha × bonitate; altfel valoare × cotă %."""
    if o.bij_row in (1, 2, 3) and o.rate_per_ha is not None and o.area_m2 is not None:
        return (o.area_m2 / 10000 * o.rate_per_ha * (o.bonitate if o.bonitate is not None else 1)).quantize(CENT, ROUND_HALF_UP)
    return (o.taxable_value * o.rate_pct / 100).quantize(CENT, ROUND_HALF_UP)


def calc_object(o: LocalTaxObject, year: int) -> TaxLine:
    months = months_owned(o.owned_from, o.owned_to, year)
    annual = annual_tax(o)
    if o.exempt or months == 0:
        return TaxLine(o, months, annual, Decimal("0.00"))
    return TaxLine(o, months, annual, (annual * months / 12).quantize(CENT, ROUND_HALF_UP))


def calc_year(db: Session, organization_id, year: int, kind: str | None = None) -> list[TaxLine]:
    stmt = select(LocalTaxObject).where(LocalTaxObject.organization_id == organization_id, LocalTaxObject.is_active.is_(True))
    if kind:
        stmt = stmt.where(LocalTaxObject.kind == kind)
    lines = [calc_object(o, year) for o in db.scalars(stmt.order_by(LocalTaxObject.kind, LocalTaxObject.name))]
    return [ln for ln in lines if ln.months > 0]
