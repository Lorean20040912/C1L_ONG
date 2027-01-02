"""Legătura L5 ↔ calculul salariului: absențele lunii (zile scoase din pontaj, adaosuri în brut, indemnizația CNAS)
și salariul în valută (curs BNM × suma în valută)."""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.bank.rates import RateError, fresh_rate
from app.l5.models import Absence, AbsenceMonth
from app.posting.engine import PostingError

CENT = Decimal("0.01")


@dataclass
class MonthAdjust:
    working_days_off: int = 0
    extra_gross: Decimal = Decimal(0)
    cnas_benefit: Decimal = Decimal(0)
    vacation_days: int = 0  # zilele lucrătoare de concediu de odihnă (din working_days_off)
    vacation_gross: Decimal = Decimal(0)  # indemnizația de concediu (din extra_gross)


def month_adjust(db: Session, contract_id: uuid.UUID, year: int, month: int) -> MonthAdjust:
    row = db.execute(
        select(
            func.coalesce(func.sum(AbsenceMonth.working_days), 0),
            func.coalesce(func.sum(AbsenceMonth.extra_gross), 0),
            func.coalesce(func.sum(AbsenceMonth.cnas_benefit), 0),
        ).where(AbsenceMonth.contract_id == contract_id, AbsenceMonth.year == year, AbsenceMonth.month == month)
    ).one()
    vac = db.execute(
        select(func.coalesce(func.sum(AbsenceMonth.working_days), 0), func.coalesce(func.sum(AbsenceMonth.extra_gross), 0))
        .join(Absence, Absence.id == AbsenceMonth.absence_id)
        .where(AbsenceMonth.contract_id == contract_id, AbsenceMonth.year == year, AbsenceMonth.month == month,
               Absence.kind == "vacation")
    ).one()  # fmt: skip
    return MonthAdjust(int(row[0]), Decimal(row[1]), Decimal(row[2]), int(vac[0]), Decimal(vac[1]))


def monthly_base(db: Session, organization_id: uuid.UUID, contract, end: date) -> tuple[Decimal, dict | None]:
    """Salariul lunar brut de bază în MDL; contractul pe „salariu total” (brut + CNAS angajator) se convertește în brut."""
    base, fx = _monthly_amount(db, organization_id, contract, end)
    if getattr(contract, "amount_basis", "gross") != "total":
        return base, fx
    from app.payroll.calc import it_park_resident, rate_in_force
    from app.payroll.salary_calc import gross_from_total

    pct = Decimal(0) if it_park_resident(db, organization_id, end) else Decimal(rate_in_force(db, "CNAS_EMPLOYER", contract.type, end).value)
    gross = gross_from_total(base, pct)
    from app.posting.rules import policy_in_force

    policy = policy_in_force(db, organization_id, end)
    if ((policy.settings or {}) if policy else {}).get("total_gross_rounding") == "lei":
        gross = gross.to_integral_value(rounding=ROUND_DOWN)  # brutul în lei întregi, în jos (ca în contractele din 1C)
    return gross, {**(fx or {}), "total": str(base), "gross_from_total": str(gross)}


def _monthly_amount(db: Session, organization_id: uuid.UUID, contract, end: date) -> tuple[Decimal, dict | None]:
    """Suma lunară din contract în MDL: din valută la cursul BNM de la sfârșitul lunii, dacă contractul e în valută."""
    cur = (contract.salary_currency or "").upper()
    if not cur or cur == "MDL" or contract.salary_currency_amount is None:
        return contract.gross_amount, None
    try:
        rate = fresh_rate(db, organization_id, cur, end)
    except RateError as exc:
        raise PostingError(f"Salariu în valută: {exc}") from None
    value = (Decimal(contract.salary_currency_amount) * Decimal(rate.rate)).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    return value, {"currency": cur, "amount": str(contract.salary_currency_amount), "rate": str(rate.rate),
                   "rate_date": rate.rate_date.isoformat()}
