"""Valute, articole de mișcare, registrul documentelor bănești, registru de casă, extras de cont, avansuri nejustificate,
formulare tipărite (dispoziție de încasare / plată, registru de casă)."""

import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.bank.models import BankAccount, ExchangeRate
from app.cashfin import defaults
from app.cashfin.models import CashFlowItem, Currency
from app.cashfin.words import amount_words
from app.catalogs.models import Account, Counterparty
from app.core.db import get_db
from app.documents.models import Document
from app.payroll.models import Person
from app.posting.models import EntryLine
from app.treasury import service as tservice
from app.treasury.models import TreasuryDoc
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/cashfin", tags=["mijloace financiare"])
ZERO = Decimal(0)


def _bad(msg: str, code: int = status.HTTP_422_UNPROCESSABLE_ENTITY) -> HTTPException:
    return HTTPException(code, msg)


# ───────────────────────── valute ─────────────────────────


class CurrencyIn(BaseModel):
    code: str = Field(min_length=3, max_length=3)
    numeric_code: str | None = Field(default=None, max_length=3)
    name: str = Field(min_length=1, max_length=100)
    symbol: str | None = Field(default=None, max_length=8)
    nominal: int = Field(default=1, ge=1, le=1_000_000)
    is_active: bool = True


class CurrencyOut(CurrencyIn):
    id: uuid.UUID
    is_main: bool
    last_rate: Decimal | None = None
    last_rate_date: date | None = None


def _seed_currencies(db: Session, org: uuid.UUID) -> None:
    if db.scalar(select(func.count()).select_from(Currency).where(Currency.organization_id == org)):
        return
    for code, num, name, sym, nominal, main in defaults.CURRENCIES:
        db.add(Currency(organization_id=org, code=code, numeric_code=num, name=name, symbol=sym, nominal=nominal,
                        is_main=main))
    db.commit()


def _currency_out(db: Session, org: uuid.UUID, c: Currency) -> CurrencyOut:
    rate = db.scalar(select(ExchangeRate).where(ExchangeRate.organization_id == org, ExchangeRate.currency == c.code)
                     .order_by(ExchangeRate.rate_date.desc()).limit(1))
    return CurrencyOut(id=c.id, code=c.code, numeric_code=c.numeric_code, name=c.name, symbol=c.symbol,
                       nominal=c.nominal, is_active=c.is_active, is_main=c.is_main,
                       last_rate=rate.rate if rate else None, last_rate_date=rate.rate_date if rate else None)


@router.get("/currencies", response_model=list[CurrencyOut])
def list_currencies(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[CurrencyOut]:
    _seed_currencies(db, ctx.organization_id)
    rows = db.scalars(select(Currency).where(Currency.organization_id == ctx.organization_id)
                      .order_by(Currency.is_main.desc(), Currency.code)).all()
    return [_currency_out(db, ctx.organization_id, c) for c in rows]


@router.post("/currencies", response_model=CurrencyOut, status_code=status.HTTP_201_CREATED)
def create_currency(body: CurrencyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> CurrencyOut:
    ctx.require(ADMIN_ROLES)
    _seed_currencies(db, ctx.organization_id)
    code = body.code.upper()
    if db.scalar(select(Currency.id).where(Currency.organization_id == ctx.organization_id, Currency.code == code)):
        raise _bad(f"Valuta {code} există deja")
    c = Currency(organization_id=ctx.organization_id, **{**body.model_dump(), "code": code})
    db.add(c)
    db.commit()
    return _currency_out(db, ctx.organization_id, c)


@router.put("/currencies/{currency_id}", response_model=CurrencyOut)
def update_currency(currency_id: uuid.UUID, body: CurrencyIn, ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)) -> CurrencyOut:
    ctx.require(ADMIN_ROLES)
    c = db.get(Currency, currency_id)
    if c is None or c.organization_id != ctx.organization_id:
        raise _bad("Valuta nu a fost găsită", 404)
    if c.is_main and (not body.is_active or body.code.upper() != c.code):
        raise _bad("Valuta de reglementare (MDL) nu se poate schimba sau dezactiva")
    for k, v in body.model_dump().items():
        setattr(c, k, v.upper() if k == "code" else v)
    db.commit()
    return _currency_out(db, ctx.organization_id, c)


class RateRow(BaseModel):
    currency: str = Field(min_length=3, max_length=3)
    rate_date: date
    rate: Decimal = Field(gt=0, max_digits=12, decimal_places=4)


class RatesBulkIn(BaseModel):
    rows: list[RateRow] | None = None
    text: str | None = None  # linii „2026-11-30;EUR;19.7543” (separator ; , sau tab)


@router.post("/exchange-rates/bulk")
def bulk_rates(body: RatesBulkIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Import manual de cursuri BNM (când descărcarea automată nu e posibilă): rânduri JSON sau text lipit."""
    ctx.require(POSTING_ROLES)
    rows = list(body.rows or [])
    errors: list[str] = []
    for n, line in enumerate((body.text or "").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.replace("\t", ";").replace(",", ";").split(";") if p.strip()]
        try:
            rows.append(RateRow(rate_date=date.fromisoformat(parts[0]), currency=parts[1].upper(),
                                rate=Decimal(parts[2]) if len(parts) == 3 else Decimal(f"{parts[2]}.{parts[3]}")))
        except Exception:  # noqa: BLE001 - mesaj pentru utilizator
            errors.append(f"Rândul {n}: „{line}” nu are forma data;valuta;curs")
    if errors:
        raise _bad("; ".join(errors[:5]))
    if not rows:
        raise _bad("Nu există cursuri de importat")
    for r in rows:
        stmt = insert(ExchangeRate).values(organization_id=ctx.organization_id, currency=r.currency.upper(),
                                           rate_date=r.rate_date, rate=r.rate, source="manual")
        db.execute(stmt.on_conflict_do_update(index_elements=["organization_id", "currency", "rate_date"],
                                              set_={"rate": r.rate, "source": "manual"}))
    db.commit()
    return {"saved": len(rows)}


@router.get("/convert")
def convert(amount: Decimal, from_currency: str, to_currency: str, on_date: date = Query(default_factory=date.today),
            ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Convertește o sumă prin cursurile BNM (MDL ca punte); ținând cont de nominalul valutei."""
    from app.bank.rates import rate_on

    def to_mdl(cur: str) -> Decimal:
        cur = cur.upper()
        if cur == "MDL":
            return Decimal(1)
        r = rate_on(db, ctx.organization_id, cur, on_date)
        if r is None:
            raise _bad(f"Nu există curs BNM pentru {cur} la {on_date}")
        nominal = db.scalar(select(Currency.nominal).where(Currency.organization_id == ctx.organization_id,
                                                            Currency.code == cur)) or 1
        return r.rate / nominal

    result = (amount * to_mdl(from_currency) / to_mdl(to_currency)).quantize(Decimal("0.01"))
    return {"amount": result, "currency": to_currency.upper()}


# ───────────────────────── articole de mișcare ─────────────────────────


class CashFlowItemIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=200)
    direction: str = "both"
    section: str = "operating"
    is_target: bool = False
    is_active: bool = True


class CashFlowItemOut(CashFlowItemIn):
    id: uuid.UUID


def _check_item(body: CashFlowItemIn) -> None:
    if body.direction not in ("in", "out", "both"):
        raise _bad("Direcția trebuie să fie in / out / both")
    if body.section not in ("operating", "investing", "financing"):
        raise _bad("Secțiunea trebuie să fie operating / investing / financing")


@router.get("/cash-flow-items", response_model=list[CashFlowItemOut])
def list_items(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[CashFlowItemOut]:
    org = ctx.organization_id
    if not db.scalar(select(func.count()).select_from(CashFlowItem).where(CashFlowItem.organization_id == org)):
        o = db.get(Organization, org)
        ngo = o is None or str(getattr(o.entity_type, "value", o.entity_type)).startswith("ngo")
        owner = o is not None and str(getattr(o.entity_type, "value", o.entity_type)) in ("ii", "gt")
        for code, name, direction, section, target in (defaults.CASH_FLOW_ITEMS if ngo
                                                       else defaults.CASH_FLOW_ITEMS_COMMERCIAL):
            if owner and code in defaults.SINGLE_OWNER_RENAMES:
                name, section = defaults.SINGLE_OWNER_RENAMES[code]
            db.add(CashFlowItem(organization_id=org, code=code, name=name, direction=direction, section=section,
                                is_target=target))
        db.commit()
    rows = db.scalars(select(CashFlowItem).where(CashFlowItem.organization_id == org).order_by(CashFlowItem.code)).all()
    return [CashFlowItemOut(id=r.id, code=r.code, name=r.name, direction=r.direction, section=r.section,
                            is_target=r.is_target, is_active=r.is_active) for r in rows]


@router.post("/cash-flow-items", response_model=CashFlowItemOut, status_code=status.HTTP_201_CREATED)
def create_item(body: CashFlowItemIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _check_item(body)
    if db.scalar(select(CashFlowItem.id).where(CashFlowItem.organization_id == ctx.organization_id,
                                                CashFlowItem.code == body.code)):
        raise _bad(f"Codul {body.code} există deja")
    it = CashFlowItem(organization_id=ctx.organization_id, **body.model_dump())
    db.add(it)
    db.commit()
    return CashFlowItemOut(id=it.id, **body.model_dump())


@router.put("/cash-flow-items/{item_id}", response_model=CashFlowItemOut)
def update_item(item_id: uuid.UUID, body: CashFlowItemIn, ctx: OrgContext = Depends(get_org_context),
                db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _check_item(body)
    it = db.get(CashFlowItem, item_id)
    if it is None or it.organization_id != ctx.organization_id:
        raise _bad("Articolul nu a fost găsit", 404)
    for k, v in body.model_dump().items():
        setattr(it, k, v)
    db.commit()
    return CashFlowItemOut(id=it.id, **body.model_dump())


@router.delete("/cash-flow-items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    it = db.get(CashFlowItem, item_id)
    if it is None or it.organization_id != ctx.organization_id:
        raise _bad("Articolul nu a fost găsit", 404)
    if db.scalar(select(func.count()).select_from(TreasuryDoc).where(TreasuryDoc.cash_flow_item_id == item_id)):
        raise _bad("Articolul e folosit în documente: dezactivați-l în loc să îl ștergeți")
    db.delete(it)
    db.commit()


# ───────────────────────── registrul documentelor bănești ─────────────────────────


class RegisterRow(BaseModel):
    document_id: uuid.UUID
    kind: str
    kind_label: str
    operation_label: str | None
    doc_number: str | None
    doc_date: date | None
    amount: Decimal | None
    currency: str | None
    receipt: Decimal  # intrare (încasare)
    payment: Decimal  # ieșire (plată)
    counterparty_name: str | None
    person_name: str | None
    cash_flow_item: str | None
    purpose: str | None
    is_posted: bool | None


class RegisterOut(BaseModel):
    rows: list[RegisterRow]
    total_receipts: Decimal
    total_payments: Decimal


RECEIPT_KINDS = {"bank_receipt", "cash_receipt"}
PAYMENT_KINDS = {"bank_payment", "cash_payment"}
MONEY_KINDS = RECEIPT_KINDS | PAYMENT_KINDS | {"bank_transfer"}


@router.get("/register", response_model=RegisterOut)
def money_register(
    date_from: date | None = None, date_to: date | None = None, kind: str | None = None, posted: bool | None = None,
    cash_flow_item_id: uuid.UUID | None = None, q: str | None = None,
    ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db),
) -> RegisterOut:
    """Registrul documentelor bănești: toate documentele de bancă și casă într-un singur jurnal."""
    query = (
        select(Document, TreasuryDoc, Counterparty.name, Person.full_name, CashFlowItem.name)
        .join(TreasuryDoc, TreasuryDoc.document_id == Document.id)
        .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
        .outerjoin(Person, Person.id == TreasuryDoc.person_id)
        .outerjoin(CashFlowItem, CashFlowItem.id == TreasuryDoc.cash_flow_item_id)
        .where(Document.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True),
               TreasuryDoc.kind.in_(MONEY_KINDS))
    )
    if kind:
        query = query.where(TreasuryDoc.kind == kind)
    if date_from:
        query = query.where(Document.doc_date >= date_from)
    if date_to:
        query = query.where(Document.doc_date <= date_to)
    if posted is not None:
        query = query.where(Document.is_posted.is_(True) if posted else or_(Document.is_posted.is_(False), Document.is_posted.is_(None)))
    if cash_flow_item_id:
        query = query.where(TreasuryDoc.cash_flow_item_id == cash_flow_item_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(Document.doc_number.ilike(like), TreasuryDoc.purpose.ilike(like),
                                Counterparty.name.ilike(like), Person.full_name.ilike(like)))
    rows, tr, tp = [], ZERO, ZERO
    for d, t, cp, pn, item in db.execute(query.order_by(Document.doc_date, Document.doc_number).limit(2000)):
        amt = d.total_amount or ZERO
        rec = amt if t.kind in RECEIPT_KINDS else ZERO
        pay = amt if t.kind in PAYMENT_KINDS else ZERO
        if d.currency not in (None, "MDL"):  # totalurile în MDL
            rate = t.exchange_rate or Decimal(1)
            rec, pay = (rec * rate).quantize(Decimal("0.01")), (pay * rate).quantize(Decimal("0.01"))
        tr, tp = tr + rec, tp + pay
        op = tservice.OPS.get(t.kind, {}).get(t.operation or "")
        rows.append(RegisterRow(document_id=d.id, kind=t.kind, kind_label=tservice.KINDS[t.kind],
                                operation_label=op.label if op else None, doc_number=d.doc_number, doc_date=d.doc_date,
                                amount=d.total_amount, currency=d.currency, receipt=rec, payment=pay,
                                counterparty_name=cp, person_name=pn, cash_flow_item=item, purpose=t.purpose,
                                is_posted=d.is_posted))
    return RegisterOut(rows=rows, total_receipts=tr, total_payments=tp)


# ───────────────────────── registru de casă ─────────────────────────


class CashBookEntry(BaseModel):
    document_id: uuid.UUID
    doc_number: str | None
    kind: str | None
    party: str | None
    corr_account: str
    amount: Decimal


class CashBookDay(BaseModel):
    day: date
    opening: Decimal
    receipts: list[CashBookEntry]
    payments: list[CashBookEntry]
    total_receipts: Decimal
    total_payments: Decimal
    closing: Decimal


class CashBookOut(BaseModel):
    currency: str
    date_from: date
    date_to: date
    opening: Decimal
    closing: Decimal
    days: list[CashBookDay]


def cash_book_data(db: Session, org: uuid.UUID, date_from: date, date_to: date, currency: str = "MDL") -> CashBookOut:
    from app.catalogs.subaccounts import family_ids

    cash = family_ids(db, org, tservice.CASH_CODE)  # 241 cu subconturile 241.1 / 241.2
    currency = currency.upper()
    fx = currency != "MDL"
    if not cash:
        return CashBookOut(currency=currency, date_from=date_from, date_to=date_to, opening=ZERO, closing=ZERO, days=[])
    amount_col = EntryLine.currency_amount if fx else EntryLine.amount
    cur_filter = (EntryLine.currency == currency) if fx else EntryLine.currency.is_(None)

    def side_total(col, *where):
        return Decimal(db.scalar(select(func.coalesce(func.sum(amount_col), 0)).where(
            EntryLine.organization_id == org, col.in_(cash), cur_filter, *where)))

    opening = side_total(EntryLine.debit_account_id, EntryLine.entry_date < date_from) - side_total(
        EntryLine.credit_account_id, EntryLine.entry_date < date_from)
    lines = db.execute(
        select(EntryLine, Document.doc_number, TreasuryDoc.kind, TreasuryDoc.payee_name, Counterparty.name, Person.full_name)
        .join(Document, Document.id == EntryLine.document_id)
        .outerjoin(TreasuryDoc, TreasuryDoc.document_id == Document.id)
        .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
        .outerjoin(Person, Person.id == TreasuryDoc.person_id)
        .where(EntryLine.organization_id == org, EntryLine.entry_date >= date_from, EntryLine.entry_date <= date_to,
               or_(EntryLine.debit_account_id.in_(cash), EntryLine.credit_account_id.in_(cash)), cur_filter)
        .order_by(EntryLine.entry_date, Document.doc_number, EntryLine.id)
    ).all()
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == org))}
    by_day: dict[date, list] = defaultdict(list)
    for row in lines:
        by_day[row[0].entry_date].append(row)
    days, running = [], opening
    for day in sorted(by_day):
        rec, pay = [], []
        for e, number, kind, payee, cp, person in by_day[day]:
            amt = (e.currency_amount if fx else e.amount) or ZERO
            party = payee or person or cp
            if e.debit_account_id in cash:
                rec.append(CashBookEntry(document_id=e.document_id, doc_number=number, kind=kind, party=party,
                                         corr_account=codes.get(e.credit_account_id, "?"), amount=amt))
            else:
                pay.append(CashBookEntry(document_id=e.document_id, doc_number=number, kind=kind, party=party,
                                         corr_account=codes.get(e.debit_account_id, "?"), amount=amt))
        tr, tp = sum((x.amount for x in rec), ZERO), sum((x.amount for x in pay), ZERO)
        days.append(CashBookDay(day=day, opening=running, receipts=rec, payments=pay, total_receipts=tr,
                                total_payments=tp, closing=running + tr - tp))
        running += tr - tp
    return CashBookOut(currency=currency, date_from=date_from, date_to=date_to, opening=opening, closing=running, days=days)


@router.get("/cash-book", response_model=CashBookOut)
def cash_book(date_from: date, date_to: date, currency: str = "MDL", ctx: OrgContext = Depends(get_org_context),
              db: Session = Depends(get_db)) -> CashBookOut:
    if date_to < date_from:
        raise _bad("Data de sfârșit e înaintea celei de început")
    return cash_book_data(db, ctx.organization_id, date_from, date_to, currency)


def _fmt(x: Decimal) -> str:
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


_CSS = ("body{font-family:Arial,sans-serif;font-size:12px;margin:24px}h1{font-size:16px;text-align:center}"
        "table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border:1px solid #333;padding:3px 6px}"
        ".r{text-align:right}.no{border:none}.pb{page-break-after:always}@media print{button{display:none}}")


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><html lang='ro'><head><meta charset='utf-8'><title>{escape(title)}</title>"
                        f"<style>{_CSS}</style></head><body><button onclick='window.print()'>Tipărește</button>{body}</body></html>")


@router.get("/cash-book/print", response_class=HTMLResponse)
def cash_book_print(date_from: date, date_to: date, currency: str = "MDL", ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)) -> HTMLResponse:
    """Registrul de casă (formular tipărit): câte o foaie pe zi, cu intrări, ieșiri, sold la început și la sfârșit."""
    data = cash_book_data(db, ctx.organization_id, date_from, date_to, currency)
    org = db.get(Organization, ctx.organization_id)
    parts = []
    for d in data.days:
        rows = ""
        for i in range(max(len(d.receipts), len(d.payments), 1)):
            r = d.receipts[i] if i < len(d.receipts) else None
            p = d.payments[i] if i < len(d.payments) else None
            rows += ("<tr>" + (f"<td>{escape(r.doc_number or '')}</td><td>{escape(r.party or '')}</td><td>{escape(r.corr_account)}</td>"
                               f"<td class='r'>{_fmt(r.amount)}</td>" if r else "<td></td><td></td><td></td><td></td>")
                     + (f"<td>{escape(p.doc_number or '')}</td><td>{escape(p.party or '')}</td><td>{escape(p.corr_account)}</td>"
                        f"<td class='r'>{_fmt(p.amount)}</td>" if p else "<td></td><td></td><td></td><td></td>") + "</tr>")
        parts.append(
            f"<h1>REGISTRU DE CASĂ ({escape(data.currency)})</h1><p>{escape(org.name if org else '')}<br>"
            f"Data: <b>{d.day:%d.%m.%Y}</b> · Sold la începutul zilei: <b>{_fmt(d.opening)}</b></p>"
            "<table><tr><th colspan='4'>ÎNCASĂRI</th><th colspan='4'>PLĂȚI</th></tr>"
            "<tr><th>Nr. doc.</th><th>De la cine</th><th>Cont corespondent</th><th>Suma</th>"
            "<th>Nr. doc.</th><th>Cui</th><th>Cont corespondent</th><th>Suma</th></tr>"
            f"{rows}<tr><td colspan='3'><b>Total încasări</b></td><td class='r'><b>{_fmt(d.total_receipts)}</b></td>"
            f"<td colspan='3'><b>Total plăți</b></td><td class='r'><b>{_fmt(d.total_payments)}</b></td></tr></table>"
            f"<p>Sold la sfârșitul zilei: <b>{_fmt(d.closing)}</b></p><p>Casier: ____________ &nbsp; Contabil: ____________</p>"
            "<div class='pb'></div>")
    if not parts:
        parts.append(f"<h1>REGISTRU DE CASĂ</h1><p>Nu există operațiuni de casă în perioada {date_from:%d.%m.%Y} – "
                     f"{date_to:%d.%m.%Y}. Sold: {_fmt(data.opening)}.</p>")
    return _page("Registru de casă", "".join(parts))


# ───────────────────────── dispoziție de încasare / plată, ordin de plată: formular tipărit ─────────────────────────

_TITLES = {
    "cash_receipt": "DISPOZIȚIE DE ÎNCASARE (PKO)", "cash_payment": "DISPOZIȚIE DE PLATĂ (RKO)",
    "bank_receipt": "ÎNCASARE PE CONT BANCAR", "bank_payment": "ORDIN DE PLATĂ",
    "advance_report": "RAPORT DE AVANS", "service_act": "ACT DE SERVICII PRIMITE",
    "bank_transfer": "TRANSFER / CONVERSIE ÎNTRE CONTURI PROPRII",
}


@router.get("/print/{document_id}", response_class=HTMLResponse)
def print_doc(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> HTMLResponse:
    row = db.execute(
        select(Document, TreasuryDoc, Counterparty.name, Person.full_name)
        .join(TreasuryDoc, TreasuryDoc.document_id == Document.id)
        .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
        .outerjoin(Person, Person.id == TreasuryDoc.person_id)
        .where(Document.id == document_id, Document.organization_id == ctx.organization_id)
    ).first()
    if row is None:
        raise _bad("Documentul nu a fost găsit", 404)
    d, t, cp, person = row
    org = db.get(Organization, ctx.organization_id)
    entries = db.scalars(select(EntryLine).where(EntryLine.organization_id == ctx.organization_id,
                                                 EntryLine.document_id == d.id).order_by(EntryLine.line_no)).all()
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == ctx.organization_id))}
    cur = d.currency or "MDL"
    amount = d.total_amount or ZERO
    who = t.payee_name or person or cp or ""
    label = "Primit de la" if t.kind in RECEIPT_KINDS else "Se eliberează către"
    bank = db.get(BankAccount, t.bank_account_id) if t.bank_account_id else None
    body = [f"<h1>{_TITLES.get(t.kind, 'DOCUMENT')} nr. {escape(d.doc_number or '')} din {d.doc_date:%d.%m.%Y}</h1>",
            f"<p><b>{escape(org.name if org else '')}</b></p><table>"]
    if t.kind in ("cash_receipt", "cash_payment", "advance_report"):
        body.append(f"<tr><td>{label}</td><td>{escape(who)}</td></tr>")
        if t.payee_id_doc:
            body.append(f"<tr><td>Act de identitate</td><td>{escape(t.payee_id_doc)}</td></tr>")
    else:
        body.append(f"<tr><td>Contrapartidă</td><td>{escape(who)}</td></tr>")
        if bank is not None:
            body.append(f"<tr><td>Cont bancar</td><td>{escape(bank.iban)} ({escape(bank.bank_name or '')})</td></tr>")
    body.append(f"<tr><td>Temei / destinația plății</td><td>{escape(t.purpose or t.basis or '')}</td></tr>")
    body.append(f"<tr><td>Suma</td><td><b>{_fmt(amount)} {escape(cur)}</b></td></tr>"
                f"<tr><td>Suma în litere</td><td>{escape(amount_words(amount, cur))}</td></tr>")
    if t.exchange_rate:
        body.append(f"<tr><td>Curs BNM</td><td>{t.exchange_rate}</td></tr>")
    body.append("</table>")
    if t.lines:
        body.append("<table><tr><th>Descriere</th><th>Suma</th></tr>" + "".join(
            f"<tr><td>{escape(ln.description)}</td><td class='r'>{_fmt(ln.amount)}</td></tr>" for ln in t.lines) + "</table>")
    if entries:
        body.append("<table><tr><th>Debit</th><th>Credit</th><th>Suma (MDL)</th></tr>" + "".join(
            f"<tr><td>{escape(codes.get(e.debit_account_id, ''))}</td><td>{escape(codes.get(e.credit_account_id, ''))}</td>"
            f"<td class='r'>{_fmt(e.amount)}</td></tr>" for e in entries) + "</table>")
    body.append("<p>Conducător: ____________ &nbsp; Contabil-șef: ____________ &nbsp; "
                + ("Casier: ____________" if t.kind in ("cash_receipt", "cash_payment") else "Executor: ____________") + "</p>")
    return _page(_TITLES.get(t.kind, "Document"), "".join(body))


# ───────────────────────── extras de cont bancar ─────────────────────────


class StatementRow(BaseModel):
    entry_date: date
    document_id: uuid.UUID
    doc_number: str | None
    corr_account: str
    description: str | None
    debit: Decimal  # încasări
    credit: Decimal  # plăți


class StatementOut(BaseModel):
    bank_account_id: uuid.UUID
    iban: str
    currency: str
    opening: Decimal
    total_debit: Decimal
    total_credit: Decimal
    closing: Decimal
    rows: list[StatementRow]


@router.get("/bank-statement", response_model=StatementOut)
def bank_statement(bank_account_id: uuid.UUID, date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context),
                   db: Session = Depends(get_db)) -> StatementOut:
    """Extras de cont (în MDL) construit din înregistrările contabile ale contului bancar."""
    bank = db.get(BankAccount, bank_account_id)
    if bank is None or bank.organization_id != ctx.organization_id:
        raise _bad("Contul bancar nu a fost găsit", 404)
    if bank.account_id is None:
        raise _bad("Contul bancar nu e legat de un cont contabil")
    org, acc = ctx.organization_id, bank.account_id
    grant_filter = [EntryLine.grant_id == bank.grant_id] if bank.grant_id else []

    from app.catalogs.subaccounts import family_of

    fam = family_of(db, acc)  # contul ales cu subconturile lui
    def total(col, *where):
        return Decimal(db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
            EntryLine.organization_id == org, col.in_(fam), *grant_filter, *where)))

    opening = total(EntryLine.debit_account_id, EntryLine.entry_date < date_from) - total(
        EntryLine.credit_account_id, EntryLine.entry_date < date_from)
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == org))}
    rows, td, tc = [], ZERO, ZERO
    q = (select(EntryLine, Document.doc_number).join(Document, Document.id == EntryLine.document_id)
         .where(EntryLine.organization_id == org, EntryLine.entry_date >= date_from, EntryLine.entry_date <= date_to,
                or_(EntryLine.debit_account_id.in_(fam), EntryLine.credit_account_id.in_(fam)), *grant_filter)
         .order_by(EntryLine.entry_date, Document.doc_number, EntryLine.id))
    for e, number in db.execute(q):
        is_debit = e.debit_account_id in fam
        rows.append(StatementRow(entry_date=e.entry_date, document_id=e.document_id, doc_number=number,
                                 corr_account=codes.get(e.credit_account_id if is_debit else e.debit_account_id, "?"),
                                 description=e.description, debit=e.amount if is_debit else ZERO,
                                 credit=ZERO if is_debit else e.amount))
        td, tc = (td + e.amount, tc) if is_debit else (td, tc + e.amount)
    return StatementOut(bank_account_id=bank.id, iban=bank.iban, currency=bank.currency, opening=opening, total_debit=td,
                        total_credit=tc, closing=opening + td - tc, rows=rows)


# ───────────────────────── avansuri nejustificate ─────────────────────────


class AdvanceRow(BaseModel):
    person_id: uuid.UUID
    person_name: str
    account_code: str
    balance: Decimal
    oldest_date: date | None
    days_outstanding: int | None


@router.get("/advances-outstanding", response_model=list[AdvanceRow])
def advances_outstanding(on_date: date = Query(default_factory=date.today), ctx: OrgContext = Depends(get_org_context),
                         db: Session = Depends(get_db)) -> list[AdvanceRow]:
    """Persoanele cu avans primit și nejustificat (sold debitor pe contul de avans), cu vechimea avansului."""
    from app.core.enums import SubcontoType
    from app.posting.models import EntryLineAnalytics

    org = ctx.organization_id
    out: dict[tuple, dict] = {}
    names = {p.id: p.full_name for p in db.scalars(select(Person).where(Person.organization_id == org))}
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == org))}
    for side, col in (("D", EntryLine.debit_account_id), ("K", EntryLine.credit_account_id)):
        q = (select(EntryLine.entry_date, EntryLine.amount, col, EntryLineAnalytics.ref_id)
             .join(EntryLineAnalytics, (EntryLineAnalytics.entry_line_id == EntryLine.id)
                   & (EntryLineAnalytics.entry_date == EntryLine.entry_date))
             .where(EntryLine.organization_id == org, EntryLine.entry_date <= on_date, EntryLineAnalytics.side == side,
                    EntryLineAnalytics.subconto_type == SubcontoType.person))
        for day, amount, acc_id, person_id in db.execute(q):
            rec = out.setdefault((person_id, acc_id), {"bal": ZERO, "oldest": None})
            if side == "D":
                rec["bal"] += amount
                rec["oldest"] = min(rec["oldest"], day) if rec["oldest"] else day
            else:
                rec["bal"] -= amount
    rows = []
    for (person_id, acc_id), rec in out.items():
        code = codes.get(acc_id, "")
        if rec["bal"] > 0 and code.startswith("2"):  # avansuri date (active): conturile clasei 2
            rows.append(AdvanceRow(person_id=person_id, person_name=names.get(person_id, "?"), account_code=code,
                                   balance=rec["bal"], oldest_date=rec["oldest"],
                                   days_outstanding=(on_date - rec["oldest"]).days if rec["oldest"] else None))
    return sorted(rows, key=lambda r: (-(r.days_outstanding or 0), r.person_name))


# ───────────────────────── mișcarea mijloacelor financiare pe articole ─────────────────────────


class FlowRow(BaseModel):
    item_id: uuid.UUID | None
    code: str | None
    name: str
    section: str | None
    is_target: bool
    receipts: Decimal
    payments: Decimal


class FlowOut(BaseModel):
    rows: list[FlowRow]
    total_receipts: Decimal
    total_payments: Decimal
    net: Decimal


@router.get("/cash-flow-report", response_model=FlowOut)
def cash_flow_report(date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context),
                     db: Session = Depends(get_db)) -> FlowOut:
    """Încasări și plăți pe articole de mișcare (doar documente înregistrate; transferurile între conturi proprii se exclud)."""
    reg = money_register(date_from=date_from, date_to=date_to, posted=True, ctx=ctx, db=db)
    items = {i.name: i for i in db.scalars(select(CashFlowItem).where(CashFlowItem.organization_id == ctx.organization_id))}
    agg: dict[str, list] = defaultdict(lambda: [ZERO, ZERO])
    for r in reg.rows:
        if r.kind == "bank_transfer":
            continue
        # operațiunile între casă și bancă nu schimbă totalul mijloacelor: se păstrează totuși pe articolul ales
        a = agg[r.cash_flow_item or ""]
        a[0] += r.receipt
        a[1] += r.payment
    rows = []
    for name, (rec, pay) in sorted(agg.items(), key=lambda kv: (items[kv[0]].code if kv[0] in items else "~", kv[0])):
        it = items.get(name)
        rows.append(FlowRow(item_id=it.id if it else None, code=it.code if it else None,
                            name=name or "(fără articol de mișcare)", section=it.section if it else None,
                            is_target=bool(it and it.is_target), receipts=rec, payments=pay))
    tr, tp = sum((r.receipts for r in rows), ZERO), sum((r.payments for r in rows), ZERO)
    return FlowOut(rows=rows, total_receipts=tr, total_payments=tp, net=tr - tp)


class DocEntryOut(BaseModel):
    entry_date: date
    debit_account: str
    credit_account: str
    amount: Decimal
    description: str | None


@router.get("/entries/{document_id}", response_model=list[DocEntryOut])
def document_entries(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Înregistrările Dt/Kt ale oricărui document al organizației (documente bănești, rapoarte Z)."""
    rows = db.scalars(select(EntryLine).where(EntryLine.organization_id == ctx.organization_id,
                                              EntryLine.document_id == document_id).order_by(EntryLine.line_no)).all()
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == ctx.organization_id))}
    return [DocEntryOut(entry_date=r.entry_date, debit_account=codes[r.debit_account_id],
                        credit_account=codes[r.credit_account_id], amount=r.amount, description=r.description) for r in rows]
