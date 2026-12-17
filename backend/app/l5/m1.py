"""Raportul statistic trimestrial M1 „Câștigul salarial și numărul salariaților” (1C Reports.ЗаработнаяПлата_М1).

Rândurile ca în 1C: 10 — salariați la sfârșitul trimestrului (fără cei aflați în stare nelucrătoare), 20 — în stare
nelucrătoare (concediu neplătit), 30 — numărul mediu (fără cumularzii externi), 40 — numărul mediu al cumularzilor
externi, 51/52 — ore lucrate / plătite nelucrate (mii), 50 = 51 + 52, 70 — fondul de salarizare (mii lei),
71 — premii și plăți pentru timp nelucrat, 72 — în natură, 73 — fondul cumularzilor externi,
120 — câștigul mediu lunar = Окр(((Окр(r70,1) − Окр(r73,1)) / Окр(r30,1)) / 3 × 1000, 1).
"""

import calendar
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.l5.m3 import HOURS, Z, _cim
from app.l5.models import Absence, AbsenceMonth
from app.payroll.models import Contract, PayrollEntry, PayrollPeriod

K = Decimal(1000)


def _r(v: Decimal, q: str = "0.1") -> Decimal:
    return Decimal(v).quantize(Decimal(q), ROUND_HALF_UP)


def _avg(contracts: list[Contract], year: int, months: list[int]) -> Decimal:
    total = Z
    for m in months:
        days = calendar.monthrange(year, m)[1]
        ms, me = date(year, m, 1), date(year, m, days)
        pd = 0
        for pid in {c.person_id for c in contracts}:
            cov = set()
            for c in (x for x in contracts if x.person_id == pid):
                d, e = max(ms, c.start_date), min(me, c.end_date or me)
                while d <= e:
                    cov.add(d)
                    d += timedelta(days=1)
            pd += len(cov)
        total += Decimal(pd) / days
    return total / len(months)


def build(db: Session, org: uuid.UUID, year: int, quarter: int) -> dict:
    months = [3 * (quarter - 1) + i for i in (1, 2, 3)]
    a, b = date(year, months[0], 1), date(year, months[-1], calendar.monthrange(year, months[-1])[1])
    allc = _cim(db, org, a, b)
    own = [c for c in allc if c.is_main_job and c.cumul_kind != "extern"]
    ext = [c for c in allc if c.cumul_kind == "extern"]
    active_end = {c.id: c.person_id for c in own if c.start_date <= b and (c.end_date is None or c.end_date >= b)}
    idle = set(db.scalars(select(Absence.contract_id).where(Absence.organization_id == org, Absence.kind == "unpaid",
                                                            Absence.start_date <= b, Absence.end_date >= b)))
    r20 = len({p for cid, p in active_end.items() if cid in idle})
    r10 = len(set(active_end.values())) - r20
    ext_ids = {c.id for c in ext}
    entries = db.execute(select(PayrollEntry).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                         .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year,
                                PayrollPeriod.month.in_(months), PayrollEntry.contract_id.in_([c.id for c in allc] or [uuid.uuid4()]))).scalars().all()
    # ca în 1C: media trimestrului se împarte la numărul lunilor cu date (МассивМесяцев.Количество())
    data_months = sorted({m for m in db.scalars(select(PayrollPeriod.month).join(PayrollEntry, PayrollEntry.period_id == PayrollPeriod.id)
                          .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year, PayrollPeriod.month.in_(months)))}) or months
    r30, r40 = _avg(own, year, data_months), _avg(ext, year, data_months)
    ab = db.execute(select(Absence.kind, Absence.contract_id, AbsenceMonth.working_days, AbsenceMonth.extra_gross)
                    .join(Absence, Absence.id == AbsenceMonth.absence_id)
                    .where(Absence.organization_id == org, AbsenceMonth.year == year, AbsenceMonth.month.in_(months))).all()
    own_ids = {c.id for c in own}
    worked_days = sum(int(((e.calc_details or {}).get("working_days") or {}).get("worked") or 0) for e in entries if e.contract_id in own_ids)
    unworked_days = sum(d for k, cid, d, _ in ab if k in ("vacation", "idle") and cid in own_ids)
    unworked = sum((Decimal(x) for k, _, _, x in ab if k in ("vacation", "idle", "bonus")), Z)  # rândul 71: premii și timp nelucrat
    excluded = sum((Decimal(x) for k, _, _, x in ab if k in ("material_aid", "sick")), Z)
    fund = sum((Decimal(e.gross) for e in entries), Z) - excluded
    fund_ext = sum((Decimal(e.gross) for e in entries if e.contract_id in ext_ids), Z)
    r51, r52 = Decimal(worked_days * HOURS) / K, Decimal(unworked_days * HOURS) / K
    r70, r71, r73 = fund / K, unworked / K, fund_ext / K
    r30r = _r(r30)
    r120 = _r(((_r(r70) - _r(r73)) / r30r) / 3 * K) if r30r else Z
    s = lambda v, q="0.1": str(_r(v, q))  # noqa: E731
    return {"year": year, "quarter": quarter, "rows": [
        {"row": "10", "name": "Numărul salariaților la sfârșitul trimestrului", "value": str(r10)},
        {"row": "20", "name": "Salariați în stare nelucrătoare (concediu neplătit)", "value": str(r20)},
        {"row": "30", "name": "Numărul mediu al salariaților", "value": s(r30)},
        {"row": "31", "name": "inclusiv medici", "value": "0.0"},
        {"row": "40", "name": "Numărul mediu al cumularzilor externi", "value": s(r40)},
        {"row": "50", "name": "Ore-om plătite, mii", "value": s(r51 + r52, "0.001")},
        {"row": "51", "name": "ore-om lucrate, mii", "value": s(r51, "0.001")},
        {"row": "52", "name": "ore-om nelucrate plătite, mii", "value": s(r52, "0.001")},
        {"row": "70", "name": "Fondul de salarizare, mii lei", "value": s(r70)},
        {"row": "71", "name": "premii și plăți pentru timp nelucrat, mii lei", "value": s(r71)},
        {"row": "72", "name": "în natură, mii lei", "value": "0.0"},
        {"row": "73", "name": "fondul cumularzilor externi, mii lei", "value": s(r73)},
        {"row": "74", "name": "fondul medicilor, mii lei", "value": "0.0"},
        {"row": "120", "name": "Câștigul salarial mediu lunar, lei", "value": str(r120)},
    ]}
