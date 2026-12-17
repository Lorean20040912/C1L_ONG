"""Raportul statistic M3 „Salariu” (BNS), după structura formularului din 1C (Reports.ЗаработнаяПлата_М3).

Cap. I  — efectivul la sfârșitul anului, numărul mediu (cu o zecimală), timpul lucrat și timpul plătit nelucrat (ore);
Cap. II — sume calculate pentru timpul lucrat / nelucrat, în natură, contribuții reținute, impozit, sume din BASS;
Cap. V  — cheltuieli cu forța de muncă (contribuția angajatorului, prestații sociale, formare, alte cheltuieli).
Numărul mediu ca la BNS: pe lună = Σ salariați pe zile calendaristice / zilele lunii; anual = Σ lunar / 12.
Contractele nu au regim parțial în aplicație: toți salariații se raportează în timp complet (8 ore/zi).
"""

import calendar
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import ContractType
from app.l5.models import Absence, AbsenceMonth
from app.payroll.models import Contract, PayrollEntry, PayrollPeriod, Person

HOURS = 8
Z = Decimal(0)


def _cim(db: Session, org: uuid.UUID, a: date, b: date) -> list[Contract]:
    return list(db.scalars(select(Contract).join(Person, Person.id == Contract.person_id).where(
        Person.organization_id == org, Contract.type == ContractType.cim, Contract.start_date <= b,
        (Contract.end_date.is_(None)) | (Contract.end_date >= a))))


def build(db: Session, org: uuid.UUID, year: int, training: Decimal = Z, other_costs: Decimal = Z) -> dict:
    a, b = date(year, 1, 1), date(year, 12, 31)
    # salariații proprii: locul de bază (cumularzii externi au locul de bază la alt angajator și nu intră în efectiv)
    mains = [c for c in _cim(db, org, a, b) if c.is_main_job and c.cumul_kind != "extern"]
    # Cap. I
    headcount = len({c.person_id for c in mains if c.start_date <= b and (c.end_date is None or c.end_date >= b)})
    monthly = Z
    for m in range(1, 13):
        days = calendar.monthrange(year, m)[1]
        ms, me = date(year, m, 1), date(year, m, days)
        person_days = 0
        for pid in {c.person_id for c in mains}:
            covered = set()
            for c in (x for x in mains if x.person_id == pid):
                s, e = max(ms, c.start_date), min(me, c.end_date or me)
                d = s
                while d <= e:
                    covered.add(d)
                    d += timedelta(days=1)
            person_days += len(covered)
        monthly += Decimal(person_days) / days
    avg = (monthly / 12).quantize(Decimal("0.1"), ROUND_HALF_UP)
    entries = db.execute(select(PayrollEntry, Contract).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                         .join(Contract, Contract.id == PayrollEntry.contract_id)
                         .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year, Contract.type == ContractType.cim)).all()
    worked_days = sum(int(((e.calc_details or {}).get("working_days") or {}).get("worked") or 0) for e, _ in entries)
    ab = db.execute(select(Absence.kind, AbsenceMonth.working_days, AbsenceMonth.extra_gross, AbsenceMonth.cnas_benefit)
                    .join(Absence, Absence.id == AbsenceMonth.absence_id)
                    .where(Absence.organization_id == org, AbsenceMonth.year == year)).all()
    unworked_days = sum(d for k, d, _, _ in ab if k in ("vacation", "idle"))
    unworked_amt = sum((Decimal(x) for k, _, x, _ in ab if k in ("vacation", "idle")), Z)
    material = sum((Decimal(x) for k, _, x, _ in ab if k == "material_aid"), Z)
    sick_employer = sum((Decimal(x) for k, _, x, _ in ab if k == "sick"), Z)
    gross = sum((Decimal(e.gross) for e, _ in entries), Z)
    cnam = sum((Decimal(e.cnam_employee or 0) for e, _ in entries), Z)
    tax = sum((Decimal(e.income_tax or 0) for e, _ in entries), Z)
    cnas_emp = sum((Decimal(e.cnas_employer or 0) for e, _ in entries), Z)
    bass = sum((Decimal(e.sick_benefit or 0) for e, _ in entries), Z)
    worked_amt = gross - unworked_amt - material - sick_employer
    s = lambda v: str(Decimal(v).quantize(Decimal("0.01")))  # noqa: E731
    r2 = cnas_emp
    r3 = sick_employer + material
    r1 = r2 + r3 + training + other_costs
    return {
        "year": year,
        "cap1": {"c1_headcount_end": headcount, "c2_average": str(avg), "c3_avg_full": str(avg), "c4_avg_part": "0.0", "c5_part_fte": "0.0",
                 "c6_hours_worked_full": worked_days * HOURS, "c7_hours_worked_part": 0,
                 "c8_hours_paid_unworked_full": unworked_days * HOURS, "c9_hours_paid_unworked_part": 0},
        "cap2": {"r2_worked": s(worked_amt), "r4_unworked": s(unworked_amt), "r5_in_kind": s(0), "r6_social": s(0), "r6_medical": s(cnam),
                 "r7_income_tax": s(tax), "r9_from_bass": s(bass)},
        "cap5": {"r1_total": s(r1), "r2_employer_cnas": s(r2), "r3_1_sick_dismissal": s(sick_employer), "r3_2_other_social": s(material),
                 "r4_training": s(training), "r5_other": s(other_costs)},
    }
