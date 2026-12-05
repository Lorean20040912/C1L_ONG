"""Calculul salariului de la net la brut (1C: РасчетЗПОтОбратного.РасчетСуммыБрутто).

1C: ПН(cumulat) = (Neto cumulat − scutiri) / (100 − cota IV) × cota IV; CNAM = (Neto + ПН) / (100 − cota CNAM) × cota CNAM;
Brut = Neto + ПН + CNAM. Aici formula 1C dă punctul de pornire, iar brutul final se caută la ban astfel încât
calculul direct al aplicației (impozit cumulativ, scutiri, plafon, rotunjiri) să dea exact netul cerut.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.payroll.calc import (
    _ceiling, _claim_amounts, _percent, exemption_allowed, month_bounds, rate_in_force, ytd_before, ytd_step,
)  # fmt: skip
from app.payroll.models import Contract

CENT = Decimal("0.01")


@dataclass
class NetToGross:
    gross: Decimal
    cnam: Decimal
    income_tax: Decimal
    net: Decimal
    formula: str


def _forward(gross: Decimal, *, cnam_rate, tax_rate, state, monthly, ceiling, cumulative: bool) -> tuple[Decimal, Decimal, Decimal]:
    cnam = _percent(gross, cnam_rate)
    if cumulative:
        step = ytd_step(state, gross=gross, cnam=cnam, personal=monthly["personal"], spouse=monthly["spouse"],
                        dependents=monthly["dependents"], tax_rate=tax_rate, ceiling=ceiling)
        tax = step.to_withhold
    else:
        tax = _percent(max(Decimal(0), gross - cnam), tax_rate)
    return cnam, tax, gross - cnam - tax


def net_to_gross(db: Session, contract: Contract, year: int, month: int, net: Decimal) -> NetToGross:
    start, end = month_bounds(year, month)
    net = Decimal(net).quantize(CENT, ROUND_HALF_UP)
    cnam_rate = rate_in_force(db, "CNAM_EMPLOYEE", contract.type, end)
    tax_rate = rate_in_force(db, "INCOME_TAX", contract.type, end)
    cumulative = exemption_allowed(contract)
    state = ytd_before(db, contract, year, month, tax_rate) if cumulative else None
    monthly = _claim_amounts(db, contract, start, end, None) if cumulative else {"personal": Decimal(0), "spouse": Decimal(0), "dependents": Decimal(0)}
    ceiling = _ceiling(db, end) if cumulative else None
    kw = dict(cnam_rate=cnam_rate, tax_rate=tax_rate, state=state, monthly=monthly, ceiling=ceiling, cumulative=cumulative)

    # punctul de pornire — formula 1C
    t, m = Decimal(tax_rate.value), Decimal(cnam_rate.value)
    if cumulative:
        net_ytd = state.gross - state.cnam - state.withheld + net
        ded = state.personal + state.spouse + state.dependents + sum(monthly.values(), Decimal(0))
        tax_cum = max(Decimal(0), (net_ytd - ded) / (100 - t) * t)
        tax_now = max(Decimal(0), tax_cum - state.withheld)
    else:
        tax_now = net / (100 - t) * t
    cnam_now = (net + tax_now) / (100 - m) * m
    guess = (net + tax_now + cnam_now).quantize(CENT, ROUND_HALF_UP)

    # căutare la ban: netul e monoton în brut
    lo, hi = max(Decimal(0), guess - 1000), guess + 1000
    while _forward(hi, **kw)[2] < net:
        hi += 1000
    while lo > 0 and _forward(lo, **kw)[2] > net:
        lo = max(Decimal(0), lo - 1000)
    lo_c, hi_c = int(lo * 100), int(hi * 100)
    while lo_c < hi_c:
        mid = (lo_c + hi_c) // 2
        if _forward(Decimal(mid) / 100, **kw)[2] < net:
            lo_c = mid + 1
        else:
            hi_c = mid
    gross = Decimal(lo_c) / 100
    cnam, tax, got = _forward(gross, **kw)
    formula = (f"Formula 1C: impozit = (neto cumulat − scutiri) / (100 − {t}) × {t} = {tax_now.quantize(CENT)}; "
               f"CNAM = (neto + impozit) / (100 − {m}) × {m} = {cnam_now.quantize(CENT)}; brut ≈ {guess}. "
               f"Verificat cu calculul direct: brut {gross} − CNAM {cnam} − impozit {tax} = neto {got}")
    return NetToGross(gross=gross, cnam=cnam, income_tax=tax, net=got, formula=formula)
