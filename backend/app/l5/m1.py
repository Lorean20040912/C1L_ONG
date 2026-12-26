"""Raportul statistic trimestrial M1 „Câștigurile salariale și locurile de muncă vacante” (BNS, Ordinul nr.26 din 31.03.2026).

Cap. I: 10 — efectivul la sfârșitul trimestrului (fără contractele suspendate și cumularzii externi); 20 — cu contract suspendat
(concediu fără plată, medical) în ultima zi; 30 — numărul mediu în echivalent timp complet = Σ mediile lunare / 3; 31 — din care
cadre didactice/medici; 40 — numărul mediu al cumularzilor externi; 50 = 51 + 52 — timpul efectiv lucrat (inclusiv cumularzii
externi), în program normal / suplimentar, mii ore-om; 70 — sumele brute calculate (fără indemnizațiile de boală plătite de
angajator și ajutorul material), mii lei; 71 — pentru timpul nelucrat (concedii, staționare); 72 — în natură; 73 — cumularzilor
externi; 74 — cadrelor didactice/medicilor; 120 = ((70 − 73) / 30) / 3 × 1000; 200 — locurile de muncă vacante.
Cap. II (doar trimestrul III): salariații în timp complet care au lucrat întreaga lună septembrie, pe tranșe ale salariului calculat.
"""

import calendar
import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.l5.m3 import HOURS, Z, _cim, monthly_avg, rate, suspended_days
from app.l5.models import Absence, AbsenceMonth
from app.payroll.models import PayrollEntry, PayrollPeriod

K = Decimal(1000)
# Cap. II: (rândul, denumirea, limita de jos exclusivă, limita de sus inclusivă)
BANDS = [
    ("20", "până la 6300,00 lei", None, Decimal("6299.99")),
    ("30", "6300,00", Decimal("6299.99"), Decimal("6300.00")),
    ("40", "6300,01 – 7000,00", Decimal("6300.00"), Decimal("7000.00")),
    ("50", "7000,01 – 8000,00", Decimal("7000.00"), Decimal("8000.00")),
    ("60", "8000,01 – 10000,00", Decimal("8000.00"), Decimal("10000.00")),
    ("70", "10000,01 – 15000,00", Decimal("10000.00"), Decimal("15000.00")),
    ("80", "15000,01 – 20000,00", Decimal("15000.00"), Decimal("20000.00")),
    ("90", "20000,01 – 25000,00", Decimal("20000.00"), Decimal("25000.00")),
    ("100", "25000,01 – 30000,00", Decimal("25000.00"), Decimal("30000.00")),
    ("110", "peste 30000,01", Decimal("30000.00"), None),
]


def _r(v: Decimal, q: str = "0.1") -> Decimal:
    return Decimal(v).quantize(Decimal(q), ROUND_HALF_UP)


def build(db: Session, org: uuid.UUID, year: int, quarter: int, vacancies: int = 0, overtime_hours: Decimal = Z) -> dict:
    months = [3 * (quarter - 1) + i for i in (1, 2, 3)]
    a, b = date(year, months[0], 1), date(year, months[-1], calendar.monthrange(year, months[-1])[1])
    allc = _cim(db, org, a, b)
    own = [c for c in allc if c.cumul_kind != "extern"]
    ext = [c for c in allc if c.cumul_kind == "extern"]
    susp = suspended_days(db, org, a, b)
    at_end = [c for c in own if c.start_date <= b and (c.end_date is None or c.end_date >= b)]
    suspended = {c.person_id for c in at_end if b in susp.get(c.id, ())}
    r10 = len({c.person_id for c in at_end} - suspended)
    r20 = len(suspended)
    r30 = sum((monthly_avg(own, susp, year, m) for m in months), Z) / 3
    r40 = sum((monthly_avg(ext, susp, year, m) for m in months), Z) / 3

    by_id = {c.id: c for c in allc}
    ext_ids = {c.id for c in ext}
    entries = db.execute(select(PayrollEntry, PayrollPeriod.month).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                         .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year, PayrollPeriod.month.in_(months),
                                PayrollEntry.contract_id.in_(list(by_id) or [uuid.uuid4()]))).all()  # fmt: skip
    ab = db.execute(select(Absence.kind, Absence.contract_id, AbsenceMonth.month, AbsenceMonth.extra_gross)
                    .join(Absence, Absence.id == AbsenceMonth.absence_id)
                    .where(Absence.organization_id == org, AbsenceMonth.year == year, AbsenceMonth.month.in_(months))).all()  # fmt: skip
    excl: dict[uuid.UUID, Decimal] = {}  # boala plătită de angajator și ajutorul material, pe contract și lună
    unworked = Z
    for kind, cid, m, x in ab:
        if cid not in by_id:
            continue
        if kind in ("sick", "material_aid"):
            excl[(cid, m)] = excl.get((cid, m), Z) + Decimal(x or 0)
        elif kind in ("vacation", "idle"):
            unworked += Decimal(x or 0)
    worked_h = sum((Decimal(int(((e.calc_details or {}).get("working_days") or {}).get("worked") or 0) * HOURS) * rate(by_id[e.contract_id])
                    for e, _ in entries), Z)  # fmt: skip
    pay = {(e.contract_id, m): Decimal(e.gross) - excl.get((e.contract_id, m), Z) for e, m in entries}
    fund = sum(pay.values(), Z)
    fund_ext = sum((v for (cid, _), v in pay.items() if cid in ext_ids), Z)
    r51, r52 = worked_h / K, Decimal(overtime_hours) / K
    r70, r71, r73 = fund / K, unworked / K, fund_ext / K
    r30r = _r(r30)
    r120 = _r(((_r(r70) - _r(r73)) / r30r) / 3 * K) if r30r else Z
    s = lambda v: str(_r(v))  # noqa: E731
    rows = [
        {"row": "10", "unit": "persoane", "name": "Efectivul salariaților la sfârșitul trimestrului (exclusiv salariații cu contract individual de muncă/raport de serviciu suspendat și cumularzi externi)", "value": str(r10)},
        {"row": "20", "unit": "persoane", "name": "Efectivul salariaților la sfârșitul trimestrului cu contract individual de muncă / raport de serviciu suspendat", "value": str(r20)},
        {"row": "30", "unit": "persoane", "name": "Numărul mediu al salariaților (în echivalent timp complet), exclusiv salariații cu contract individual de muncă/raport de serviciu suspendat și cumularzi externi", "value": s(r30)},
        {"row": "31", "unit": "persoane", "name": "din rândul 30 cadre didactice/medici", "value": "0.0"},
        {"row": "40", "unit": "persoane", "name": "Numărul mediu al cumularzilor externi (în echivalent timp complet)", "value": s(r40)},
        {"row": "50", "unit": "mii ore-om", "name": "Timpul efectiv lucrat de salariați, inclusiv cumularzi externi (51+52)", "value": s(_r(r51) + _r(r52))},
        {"row": "51", "unit": "mii ore-om", "name": "În timp normal", "value": s(r51)},
        {"row": "52", "unit": "mii ore-om", "name": "În timp suplimentar", "value": s(r52)},
        {"row": "70", "unit": "mii lei", "name": "Sume brute calculate salariaților, total, din care:", "value": s(r70)},
        {"row": "71", "unit": "mii lei", "name": "Sume calculate pentru timpul nelucrat", "value": s(r71)},
        {"row": "72", "unit": "mii lei", "name": "Drepturi în natură", "value": "0.0"},
        {"row": "73", "unit": "mii lei", "name": "Sume calculate cumularzilor externi", "value": s(r73)},
        {"row": "74", "unit": "mii lei", "name": "Sume calculate cadrelor didactice/medicilor", "value": "0.0"},
        {"row": "120", "unit": "lei", "name": "Câștigul salarial mediu lunar brut [((rd.70 − rd.73) : rd.30) : 3] × 1000", "value": str(r120)},
        {"row": "200", "unit": "unități", "name": "Locurile de muncă vacante la sfârșitul trimestrului", "value": str(vacancies)},
    ]  # fmt: skip
    cap2 = None
    if quarter == 3:
        sa, sb = date(year, 9, 1), date(year, 9, 30)
        whole = {c.id for c in own if rate(c) >= 1 and c.start_date <= sa and (c.end_date is None or c.end_date >= sb) and not any(sa <= d <= sb for d in susp.get(c.id, ()))}
        sal: dict[uuid.UUID, Decimal] = {}
        for (cid, m), v in pay.items():
            if m == 9 and cid in whole:
                sal[by_id[cid].person_id] = sal.get(by_id[cid].person_id, Z) + v
        cap2 = [{"row": "10", "name": "Efectivul de salariați care a lucrat luna septembrie în întregime și ziua deplină", "unit": "persoane", "value": str(len(sal))}]
        for row, name, lo, hi in BANDS:
            n = sum(1 for v in sal.values() if (lo is None or v > lo) and (hi is None or v <= hi))
            cap2.append({"row": row, "name": name, "unit": "persoane", "value": str(n)})
        cap2.append({"row": "160", "name": "Remunerații calculate salariaților indicați pe rândul 10 pentru luna septembrie", "unit": "mii lei",
                     "value": s(sum(sal.values(), Z) / K)})  # fmt: skip
    return {"year": year, "quarter": quarter, "rows": rows, "cap2": cap2}
