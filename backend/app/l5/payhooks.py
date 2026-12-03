"""Legătura L5 ↔ calculul salariului: absențele lunii (zile scoase din pontaj, adaosuri în brut, indemnizația CNAS)
și salariul în valută (curs BNM × suma în valută)."""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.bank.rates import RateError, fresh_rate
from app.l5.models import AbsenceMonth
from app.posting.engine import PostingError

CENT = Decimal("0.01")


@dataclass
class MonthAdjust:
    working_days_off: int = 0
    extra_gross: Decimal = Decimal(0)
    cnas_benefit: Decimal = Decimal(0)


def month_adjust(db: Session, contract_id: uuid.UUID, year: int, month: int) -> MonthAdjust:
    row = db.execute(
        select(
            func.coalesce(func.sum(AbsenceMonth.working_days), 0),
            func.coalesce(func.sum(AbsenceMonth.extra_gross), 0),
            func.coalesce(func.sum(AbsenceMonth.cnas_benefit), 0),
        ).where(AbsenceMonth.contract_id == contract_id, AbsenceMonth.year == year, AbsenceMonth.month == month)
    ).one()
    return MonthAdjust(int(row[0]), Decimal(row[1]), Decimal(row[2]))


def monthly_base(db: Session, organization_id: uuid.UUID, contract, end: date) -> tuple[Decimal, dict | None]:
    """Salariul lunar de bază în MDL: din valută la cursul BNM de la sfârșitul lunii, dacă contractul e în valută."""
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
