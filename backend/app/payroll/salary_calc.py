"""Calculatorul brut – net – total (ca pe calculatoarele publice de salarii), pe o lună, fără cumul anual.

total = brut + CNAS angajator (24%) — „salariul total” din bugetele de granturi, cu fondul social inclus;
net = brut − CNAM (9%) − impozit 12% × (brut − CNAM − scutirile lunii). Cotele și scutirile se iau din
`tax_rates` la data dată; rezidenții IT Park: CNAS = CNAM = impozit = 0 (incluse în impozitul unic).
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.core.enums import ContractType
from app.payroll.calc import EXEMPTION_KINDS, money, rate_in_force

CENT = Decimal("0.01")


@dataclass
class SalaryCalc:
    gross: Decimal
    cnas: Decimal
    cnam: Decimal
    exemptions: Decimal
    taxable: Decimal
    income_tax: Decimal
    net: Decimal
    total: Decimal
    rates: dict


def gross_from_total(total: Decimal, cnas_pct: Decimal) -> Decimal:
    """Cel mai mare brut cu brut + CNAS(brut) ≤ total (CNAS rotunjit la ban)."""
    g = (Decimal(total) / (1 + cnas_pct / 100)).quantize(CENT, ROUND_HALF_UP)
    while g + money(g * cnas_pct / 100) > total:
        g -= CENT
    while g + CENT + money((g + CENT) * cnas_pct / 100) <= total:
        g += CENT
    return g


class _Rates:
    def __init__(self, db: Session, on: date, personal: bool, major: bool, dependents: int, it_park: bool):
        r = lambda code: Decimal(rate_in_force(db, code, ContractType.cim, on).value)  # noqa: E731
        self.cnas = Decimal(0) if it_park else r("CNAS_EMPLOYER")
        self.cnam = Decimal(0) if it_park else r("CNAM_EMPLOYEE")
        self.tax = Decimal(0) if it_park else r("INCOME_TAX")
        ex = Decimal(0)
        if not it_park:
            if personal or major:
                ex += money(r(EXEMPTION_KINDS["major_personal" if major else "personal"]) / 12)
            if dependents:
                ex += money(r(EXEMPTION_KINDS["dependents"]) / 12) * dependents
        self.exemption = ex

    def forward(self, gross: Decimal) -> SalaryCalc:
        cnam = money(gross * self.cnam / 100)
        cnas = money(gross * self.cnas / 100)
        taxable = max(Decimal(0), gross - cnam - self.exemption)
        tax = money(taxable * self.tax / 100)
        return SalaryCalc(gross, cnas, cnam, min(self.exemption, max(Decimal(0), gross - cnam)), taxable, tax,
                          gross - cnam - tax, gross + cnas,
                          {"CNAS": str(self.cnas), "CNAM": str(self.cnam), "impozit": str(self.tax),
                           "scutirea_lunii": str(self.exemption)})  # fmt: skip


def calculate(db: Session, *, amount: Decimal, basis: str, on: date, personal: bool = True, major: bool = False,
              dependents: int = 0, it_park: bool = False) -> SalaryCalc:  # fmt: skip
    rt = _Rates(db, on, personal, major, dependents, it_park)
    amount = Decimal(amount).quantize(CENT, ROUND_HALF_UP)
    if basis == "gross":
        return rt.forward(amount)
    if basis == "total":
        return rt.forward(gross_from_total(amount, rt.cnas))
    if basis != "net":
        raise ValueError("basis: net | gross | total")
    lo, hi = 0, int(amount * 300)  # netul e monoton în brut: căutare la ban
    while lo < hi:
        mid = (lo + hi) // 2
        if rt.forward(Decimal(mid) / 100).net < amount:
            lo = mid + 1
        else:
            hi = mid
    return rt.forward((Decimal(lo) / 100).quantize(CENT))
