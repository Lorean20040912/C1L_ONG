"""Pașii ONG ai asistentului „Închiderea lunii” (instrucțiunea 1C NKO, `docs/analiza-gap/nko2.md`).

Fiecare pas deleagă serviciile existente (`app.nko.service`, `app.ffx.service`) — nu duplică logica; documentele
rămân cele proprii (distribuire, reevaluare, închidere 537), asistentul doar le declanșează și le anulează:

- `nko_distribution`: distribuirea pe proiecte a costurilor din 824.2, pe fiecare articol de cheltuieli cu sold;
- `nko_reval`: reevaluarea soldurilor valutare 243 și 425.x pe finanțator (diferența în 537);
- `nko_closing_537`: închiderea contului 537 pe contul proiectului;
- `nko_checks`: cifrele de control 616 = 716 și sold(123) − sold(124) = sold Kt 341.
"""

import uuid
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.ffx import service as ffx
from app.ffx.models import FfxDocument
from app.grants.models import CostItem
from app.month_close.depreciation import month_bounds
from app.month_close.steps import StepResult, StepRow
from app.nko import service as nko
from app.nko.models import Closing537, CostDistribution
from app.posting.engine import PostingError
from app.posting.models import EntryLine

NKO_STEPS = ("nko_distribution", "nko_reval", "nko_closing_537", "nko_checks")
DEFAULT_METHOD = "direct_expenses"


def _existing_distributions(db: Session, organization_id: uuid.UUID, year: int, month: int) -> dict:
    return {
        d.cost_item_id: d
        for d in db.scalars(
            select(CostDistribution).where(
                CostDistribution.organization_id == organization_id,
                CostDistribution.year == year,
                CostDistribution.month == month,
            )
        )
    }


def distribution_step(db: Session, organization_id: uuid.UUID, year: int, month: int, method: str | None = None) -> tuple[StepResult, list]:
    """(rezultat, [(articol, plan)]) pentru articolele cu cost nedistribuit în 824.2 (sau deja distribuite luna asta)."""
    method = method or DEFAULT_METHOD
    _, end = month_bounds(year, month)
    result = StepResult()
    plans = []
    if nko.pool_account(db, organization_id, end) is None:
        result.rows.append(StepRow(label="Contul costurilor fără proiect (824.2) nu există în plan — pasul se omite"))
        return result, plans
    old = _existing_distributions(db, organization_id, year, month)
    items = db.scalars(select(CostItem).where(CostItem.organization_id == organization_id).order_by(CostItem.name)).all()
    for item in items:
        prev = old.get(item.id)
        exclude = prev.document_id if prev else None
        pool = nko.distribution_pool(db, organization_id, end, item.id, exclude)
        if pool <= 0:
            continue
        plan = nko.distribution_plan(db, organization_id, year, month, item.id, method, None, exclude)
        if plan.errors:
            result.errors.append(f"{item.name}: " + "; ".join(plan.errors))
            continue
        plans.append((item, plan))
        for row in plan.rows:
            result.rows.append(
                StepRow(
                    label=f"{item.name} → {row.grant.code} / {row.line.code}",
                    amount=row.amount,
                    debit_account="716",
                    credit_account=nko.pool_account(db, organization_id, end).code,
                    note=f"metoda {method}, coeficient {row.coefficient}",
                )
            )
    if not result.rows and not result.errors:
        result.rows.append(StepRow(label="Nu există costuri nedistribuite în contul costurilor fără proiect"))
    return result, plans


def run_distribution(db: Session, organization_id: uuid.UUID, year: int, month: int, user_id, method: str | None) -> tuple[StepResult, dict]:
    result, plans = distribution_step(db, organization_id, year, month, method)
    if result.errors:
        raise PostingError("Pasul nu se poate executa: " + "; ".join(result.errors))
    ids = []
    for item, _plan in plans:
        header = nko.distribute(db, organization_id, year, month, item.id, method or DEFAULT_METHOD, user_id)
        ids.append(str(header.id))
    return result, {"distribution_ids": ids, "params": {"method": method or DEFAULT_METHOD}}


def revert_distribution(db: Session, organization_id: uuid.UUID, saved: dict, user_id) -> None:
    for raw in saved.get("distribution_ids") or []:
        try:
            nko.cancel_distribution(db, organization_id, uuid.UUID(raw), user_id)
        except PostingError:
            pass  # deja anulată din ecranul documentelor


# ───────────── reevaluare 243 / 425.x ─────────────


def _reval_doc(db: Session, organization_id: uuid.UUID, year: int, month: int) -> FfxDocument | None:
    return db.scalar(
        select(FfxDocument).where(
            FfxDocument.organization_id == organization_id,
            FfxDocument.kind == "revaluation",
            FfxDocument.period_year == year,
            FfxDocument.period_month == month,
            FfxDocument.status == "posted",
        )
    )


def reval_step(db: Session, organization_id: uuid.UUID, year: int, month: int) -> StepResult:
    result = StepResult()
    prev = _reval_doc(db, organization_id, year, month)
    try:
        plan = ffx.revaluation_plan(db, organization_id, year, month, prev.document_id if prev else None)
    except PostingError as exc:  # contul valutar 243 neconfigurat: organizația nu ține surse în valută
        result.rows.append(StepRow(label=f"Reevaluarea surselor în valută se omite: {exc}"))
        return result
    result.errors += plan.errors
    for r in plan.rows:
        up = r.difference > 0
        if r.liability is None:
            dt, kt = ("243", "537") if up else ("537", "243")
        else:
            dt, kt = ("537", r.liability.code) if up else (r.liability.code, "537")
        result.rows.append(
            StepRow(
                label=f"{r.liability.code if r.liability else '243'} {r.funder.code}: {r.currency_balance} {r.currency} × {r.rate} "
                f"= {r.revalued_mdl}, în contabilitate {r.book_mdl}",
                amount=abs(r.difference), debit_account=dt, credit_account=kt,
            )
        )
    if not result.rows and not result.errors:
        result.rows.append(StepRow(label="Soldurile valutare pe finanțator corespund cursului BNM"))
    return result


def run_reval(db: Session, organization_id: uuid.UUID, year: int, month: int, user_id) -> tuple[StepResult, dict]:
    result = reval_step(db, organization_id, year, month)
    if result.errors:
        raise PostingError("Pasul nu se poate executa: " + "; ".join(result.errors))
    prev = _reval_doc(db, organization_id, year, month)
    if prev is not None:
        ffx.cancel_document(db, organization_id, user_id, prev.id)
    if not any(r.amount for r in result.rows):
        return result, {}
    doc = ffx.create_revaluation(db, organization_id, user_id, year=year, month=month)
    return result, {"ffx_document_id": str(doc.id)}


def revert_reval(db: Session, organization_id: uuid.UUID, saved: dict, user_id) -> None:
    raw = saved.get("ffx_document_id")
    if raw:
        try:
            ffx.cancel_document(db, organization_id, user_id, uuid.UUID(raw))
        except PostingError:
            pass


# ───────────── închiderea 537 ─────────────


def closing_step(db: Session, organization_id: uuid.UUID, year: int, month: int) -> StepResult:
    old = db.scalar(
        select(Closing537).where(
            Closing537.organization_id == organization_id, Closing537.year == year, Closing537.month == month
        )
    )
    plan = nko.closing_plan(db, organization_id, year, month, old.document_id if old else None)
    result = StepResult()
    for r in plan.rows:
        result.rows.append(
            StepRow(
                label=f"{r.grant.code} / {r.line.code}", amount=r.amount, debit_account="425", credit_account="537",
                note=f"{r.currency_amount} {r.currency} × {r.rate}" if r.currency else None,
            )
        )
    for note in plan.notes:
        result.warnings.append(note)
    if not result.rows:
        result.rows.append(StepRow(label="Nu există sold Dt 537 de închis" + (": " + "; ".join(plan.notes) if plan.notes else "")))
    return result


def run_closing(db: Session, organization_id: uuid.UUID, year: int, month: int, user_id) -> tuple[StepResult, dict]:
    result = closing_step(db, organization_id, year, month)
    if not any(r.amount for r in result.rows):
        old = db.scalar(select(Closing537).where(Closing537.organization_id == organization_id, Closing537.year == year, Closing537.month == month))
        if old is not None:
            nko.cancel_closing(db, organization_id, old.id, user_id)
        return result, {}
    header = nko.close_537(db, organization_id, year, month, user_id)
    return result, {"closing_id": str(header.id)}


def revert_closing(db: Session, organization_id: uuid.UUID, saved: dict, user_id) -> None:
    raw = saved.get("closing_id")
    if raw:
        try:
            nko.cancel_closing(db, organization_id, uuid.UUID(raw), user_id)
        except PostingError:
            pass


# ───────────── cifre de control ─────────────


def _turnover(db: Session, organization_id: uuid.UUID, prefix: str, side: str, start, end) -> Decimal:
    column = EntryLine.debit_account_id if side == "D" else EntryLine.credit_account_id
    ids = select(Account.id).where(
        Account.organization_id == organization_id, or_(Account.code == prefix, Account.code.like(f"{prefix}.%"))
    )
    return Decimal(
        db.scalar(
            select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
                EntryLine.organization_id == organization_id, column.in_(ids), EntryLine.entry_date.between(start, end)
            )
        )
    )


def _net(db: Session, organization_id: uuid.UUID, prefix: str, side: str, start, end) -> Decimal:
    """Rulajul net al grupului (stornările și mutările între subconturi se scad), fără închiderea în rezultat (33x)."""
    in_group = select(Account.id).where(
        Account.organization_id == organization_id, or_(Account.code == prefix, Account.code.like(f"{prefix}.%"))
    )
    result_accounts = select(Account.id).where(Account.organization_id == organization_id, Account.code.like("33%"))
    normal, back = (
        (EntryLine.debit_account_id, EntryLine.credit_account_id)
        if side == "D"
        else (EntryLine.credit_account_id, EntryLine.debit_account_id)
    )

    def total(column, other):
        return Decimal(
            db.scalar(
                select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
                    EntryLine.organization_id == organization_id,
                    column.in_(in_group),
                    other.not_in(result_accounts),
                    EntryLine.entry_date.between(start, end),
                )
            )
        )

    return total(normal, back) - total(back, normal)


def checks_step(db: Session, organization_id: uuid.UUID, year: int, month: int) -> StepResult:
    """616 = 716 (de la 1 ianuarie, cifră de control a veniturilor din surse țintă) și 123 − 124 = 341."""
    from datetime import date

    _, end = month_bounds(year, month)
    result = StepResult()
    income = _net(db, organization_id, "616", "K", date(year, 1, 1), end)
    expense = _net(db, organization_id, "716", "D", date(year, 1, 1), end)
    if income == expense:
        result.rows.append(StepRow(label=f"616 = 716: {income}", amount=income))
    else:
        result.errors.append(f"Cifra de control 616 = 716 nu se verifică: Kt 616 {income}, Dt 716 {expense}, diferență {income - expense}")
    figures = ffx.control_figures(db, organization_id, end)
    for check in figures["checks"]:
        if check.code == "book_value_equals_fund":
            if check.ok:
                result.rows.append(StepRow(label=check.label + f": {check.left}", amount=check.left))
            else:
                result.errors.append(f"{check.label}: {check.left} ≠ {check.right} ({check.detail})")
    return result
