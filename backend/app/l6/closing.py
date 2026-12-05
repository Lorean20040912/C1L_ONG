"""Pași noi ai asistentului „Închiderea lunii” (1C 10.3) și închiderea anului / reformarea bilanțului (10.3.11).

- `omvsd_writeoff`, `tire_depreciation`, `anm_depreciation`, `deferred_expenses`: casare liniară lunară din
  `writeoff_items` (începând cu luna următoare celei de punere în folosință; ultima lună ia restul).
  Dt cheltuială — Kt cont (214 uzura OMVSD / anvelope; amortizarea ANM; cheltuieli anticipate).
- `trade_markup`: adaosul comercial al mărfurilor vândute (metoda medie): rata = adaos / (sold stoc + vândut),
  suma = rata · vândut; Dt 218 — Kt 711 (conturi din Setări `acc_markup`, `acc_markup_stock`, `acc_markup_cost`).
- ONG: pașii existenți `special_purpose_income` (537→616) și `grant_allocation` rămân în asistent; aici nu se dublează.
- Reformarea bilanțului: soldul contului 336 la 31 decembrie → contul de repartizare din Setări
  (`acc_year_result`, implicit 333), după ce conturile 6/7/8 sunt închise.
"""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.documents.models import Document
from app.l6.models import WriteoffItem, YearCloseRun
from app.l6.service import CENT, LineSpec, line_inputs, new_document, setting_account
from app.month_close.depreciation import month_bounds
from app.month_close.steps import StepResult, StepRow
from app.posting.engine import PostingError, post_document, unpost_document
from app.posting.models import EntryLine
from app.posting.rules import GeneratedLine

# pas → tipurile de obiecte casate
WRITEOFF_STEPS = {
    "omvsd_writeoff": ("omvsd", "Casarea costului OMVSD (metoda liniară)"),
    "tire_depreciation": ("tire", "Amortizarea anvelopelor și bateriilor"),
    "anm_depreciation": ("anm", "Amortizarea activelor nemateriale"),
    "deferred_expenses": ("deferred", "Casarea cheltuielilor anticipate"),
}
KINDS = tuple(kind for kind, _ in WRITEOFF_STEPS.values())


def monthly_amount(item: WriteoffItem, year: int, month: int) -> Decimal:
    """Suma lunii: cost / luni; ultima lună ia restul rotunjirilor; în afara perioadei 0."""
    idx = (year * 12 + month) - (item.start_date.year * 12 + item.start_date.month) - 1
    if not item.is_active or idx < 0 or idx >= item.months:
        return Decimal(0)
    base = (Decimal(item.cost) / item.months).quantize(CENT, ROUND_HALF_UP)
    return Decimal(item.cost) - base * (item.months - 1) if idx == item.months - 1 else base


def _result(db: Session, org: uuid.UUID, end: date, entries: list[tuple[str, str, Decimal, str, uuid.UUID | None, str]]) -> StepResult:
    result = StepResult()
    for debit, credit, amount, label, grant_id, note in entries:
        try:
            line = line_inputs(db, org, [LineSpec(debit=debit, credit=credit, amount=amount, description=label, grant_id=grant_id)], end)[0]
        except PostingError as exc:
            result.errors.append(f"{label}: {exc}")
            continue
        result.lines.append(GeneratedLine(line=line, rule=_Rule(note)))
        result.rows.append(StepRow(label=label, amount=amount, debit_account=debit, credit_account=credit, note=note))
    return result


class _Rule:
    """Sursa formulei pentru pașii calculați (nu vin din `posting_rules`)."""

    def __init__(self, source_ref: str):
        self.id = uuid.UUID(int=0)
        self.source_ref = source_ref


def writeoff_plan(db: Session, organization_id: uuid.UUID, year: int, month: int, step: str) -> StepResult:
    kind, title = WRITEOFF_STEPS[step]
    _, end = month_bounds(year, month)
    items = db.scalars(select(WriteoffItem).where(WriteoffItem.organization_id == organization_id, WriteoffItem.kind == kind).order_by(WriteoffItem.name)).all()
    entries = []
    for item in items:
        amount = monthly_amount(item, year, month)
        if amount > 0:
            entries.append((item.expense_account, item.asset_account, amount, f"{item.name}", item.grant_id, f"{title}: cost {item.cost} / {item.months} luni"))
    result = _result(db, organization_id, end, entries)
    if not entries:
        result.rows.append(StepRow(label=f"{title}: nimic de calculat în această lună"))
    return result


def _net(db: Session, org: uuid.UUID, prefix: str, start: date | None, end: date, exclude: uuid.UUID | None) -> tuple[Decimal, Decimal]:
    """(rulaj debitor, rulaj creditor) pe conturile cu codul care începe cu `prefix`, în interval."""
    out = []
    for column in (EntryLine.debit_account_id, EntryLine.credit_account_id):
        query = select(func.coalesce(func.sum(EntryLine.amount), 0)).join(Account, Account.id == column).where(
            EntryLine.organization_id == org, EntryLine.entry_date <= end, Account.code.like(prefix + "%"))
        if start:
            query = query.where(EntryLine.entry_date >= start)
        if exclude:
            query = query.where(EntryLine.document_id != exclude)
        out.append(Decimal(db.scalar(query)))
    return out[0], out[1]


def markup_plan(db: Session, organization_id: uuid.UUID, year: int, month: int, exclude: uuid.UUID | None) -> StepResult:
    start, end = month_bounds(year, month)
    markup = setting_account(db, organization_id, end, "acc_markup", "218")
    stock = setting_account(db, organization_id, end, "acc_markup_stock", "217")
    cost = setting_account(db, organization_id, end, "acc_markup_cost", "711")
    if db.scalar(select(Account.id).where(Account.organization_id == organization_id, Account.code == markup)) is None:
        return StepResult(rows=[StepRow(label=f"Contul de adaos comercial {markup} nu există în plan: pasul nu se aplică")])
    m_debit, m_credit = _net(db, organization_id, markup, None, end, exclude)
    markup_balance = m_credit - m_debit
    _, sold = _net(db, organization_id, stock, start, end, exclude)
    s_debit, s_credit = _net(db, organization_id, stock, None, end, exclude)
    stock_end = s_debit - s_credit
    result = StepResult()
    denominator = stock_end + sold
    if markup_balance <= 0 or sold <= 0 or denominator <= 0:
        result.rows.append(StepRow(label="Adaos comercial: nu sunt mărfuri vândute sau adaos de repartizat"))
        return result
    rate = markup_balance / denominator
    amount = (rate * sold).quantize(CENT, ROUND_HALF_UP)
    return _result(db, organization_id, end, [(
        markup, cost, amount, f"Adaos comercial al mărfurilor vândute (rata {rate:.4f})", None,
        "Metoda medie: adaos·vândut/(sold stoc+vândut)")])


# ───────────── închiderea anului ─────────────

def year_plan(db: Session, organization_id: uuid.UUID, year: int) -> tuple[dict, list[GeneratedLine], list[str]]:
    """Reformarea bilanțului: verificări + înregistrarea 336 → contul de repartizare (31 decembrie)."""
    end = date(year, 12, 31)
    errors: list[str] = []
    rows = db.execute(
        select(Account.code, func.sum(EntryLine.amount).label("x")).select_from(EntryLine).join(
            Account, (Account.id == EntryLine.debit_account_id) | (Account.id == EntryLine.credit_account_id))
        .where(EntryLine.organization_id == organization_id, EntryLine.entry_date <= end,
               Account.code.like("6%") | Account.code.like("7%") | Account.code.like("81%") | Account.code.like("82%"))
        .group_by(Account.code)
    ).all()
    for code, _ in rows:
        d, c = _net(db, organization_id, code, date(year, 1, 1), end, None)
        if d != c:
            errors.append(f"Contul {code} nu este închis la 31.12.{year} (rulaj Dt {d}, Kt {c}): rulați „Închiderea conturilor” în decembrie")
    unposted = db.scalar(select(func.count()).select_from(Document).where(
        Document.organization_id == organization_id, Document.doc_date.between(date(year, 1, 1), end),
        Document.is_posted.is_not(True), Document.deletion_mark.is_not(True),
        Document.doc_number.not_like("ÎL-%")))  # documentele pașilor fără înregistrări nu sunt „uitate”
    if unposted:
        errors.append(f"Există {unposted} documente neînregistrate în anul {year}")
    d, c = _net(db, organization_id, "336", None, end, None)
    result_amount = c - d  # Kt = excedent / profit; Dt = deficit / pierdere
    target = setting_account(db, organization_id, end, "acc_year_result", "333")
    lines: list[GeneratedLine] = []
    info = {"year": year, "result": str(result_amount), "target": target, "kind": "excedent" if result_amount > 0 else "deficit" if result_amount < 0 else "zero"}
    if result_amount != 0 and not errors:
        a = abs(result_amount)
        debit, credit = ("336", target) if result_amount > 0 else (target, "336")
        label = f"Reformarea bilanțului {year}: {'excedent' if result_amount > 0 else 'deficit'} net al perioadei"
        try:
            lines = [GeneratedLine(line=line_inputs(db, organization_id, [LineSpec(debit=debit, credit=credit, amount=a, description=label)], end)[0],
                                   rule=_Rule("Ordin 119/2013: reformarea bilanțului"))]
        except PostingError as exc:
            errors.append(str(exc))
    return info, lines, errors


def year_run(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, year: int) -> YearCloseRun:
    existing = db.scalar(select(YearCloseRun).where(YearCloseRun.organization_id == organization_id, YearCloseRun.year == year))
    if existing is not None and existing.status == "done":
        raise PostingError(f"Anul {year} este deja închis")
    info, lines, errors = year_plan(db, organization_id, year)
    if errors:
        raise PostingError("Anul nu se poate închide: " + "; ".join(errors))
    document_id = None
    if lines:
        doc = new_document(db, organization_id, f"ÎA-{year}", date(year, 12, 31), user_id, None, lines[0].line.amount)
        post_document(db, organization_id=organization_id, document_id=doc.id, lines=[g.line for g in lines],
                      user_id=user_id, rule_refs=["l6.year_close"])  # fmt: skip
        document_id = doc.id
    run = existing or YearCloseRun(organization_id=organization_id, year=year)
    run.document_id, run.status, run.result, run.created_by = document_id, "done", info, user_id
    db.add(run)
    db.flush()
    return run


def year_revert(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, year: int) -> YearCloseRun:
    run = db.scalar(select(YearCloseRun).where(YearCloseRun.organization_id == organization_id, YearCloseRun.year == year))
    if run is None or run.status != "done":
        raise PostingError(f"Anul {year} nu este închis")
    if run.document_id:
        unpost_document(db, organization_id=organization_id, document_id=run.document_id, user_id=user_id)
    run.status = "reverted"
    db.flush()
    return run
