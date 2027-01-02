"""Ordinul de plată: listă, creare, modificare, Dt/Kt (previzualizare), înregistrare, anulare."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.bank.models import BankAccount, BankTransaction
from app.catalogs.models import Account
from app.catalogs.models import Counterparty
from app.catalogs.subaccounts import family_of
from app.core.db import get_db
from app.core.enums import DocumentType, PaymentDirection, SubcontoType
from app.treasury.settlements import sync_order_settlement
from app.documents.models import Document, Invoice, PaymentOrder, PaymentOrderLine
from app.documents.posting import post_payment, preview_payment
from app.grants.models import Grant
from app.payroll.models import Person
from app.treasury.models import TreasuryDoc
from app.treasury.service import NGO_OPS, OPS, org_is_ngo
from app.l2.banks import BeneficiaryError, choose
from app.posting.engine import PostingError, unpost_document
from app.posting.models import EntryLine, EntryLineAnalytics
from app.posting.router import EntryLineOut, PreviewLine, http_error, preview_out
from app.storage.service import reconcile_document

router = APIRouter(prefix="/organizations/{organization_id}/payment-orders", tags=["ordine de plată"])


class PaymentLineIn(BaseModel):
    grant_id: uuid.UUID | None = None
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)


class PaymentIn(BaseModel):
    direction: PaymentDirection = PaymentDirection.outgoing
    doc_number: str | None = Field(default=None, description="gol = următorul număr, automat")
    operation: str | None = Field(default=None, description="tipul operațiunii (GET /operations)")
    account_id: uuid.UUID | None = Field(default=None, description="contul corespondent (operațiunile fără regulă)")
    person_id: uuid.UUID | None = None
    doc_date: date
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    exchange_rate: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=4)
    purpose: str | None = Field(default=None, max_length=210)
    bank_account_id: uuid.UUID
    counterparty_id: uuid.UUID | None = None
    counterparty_bank_account_id: uuid.UUID | None = Field(default=None, description="contul beneficiarului")
    beneficiary_iban: str | None = Field(default=None, max_length=40, description="IBAN nou — se salvează la beneficiar")
    invoice_document_id: uuid.UUID | None = Field(default=None, description="factura achitată (id-ul documentului)")
    is_urgent: bool = False
    lines: list[PaymentLineIn] = []
    version: int | None = None


class PaymentOut(BaseModel):
    document_id: uuid.UUID
    direction: PaymentDirection
    doc_number: str | None
    doc_date: date | None
    amount: Decimal | None
    currency: str | None
    exchange_rate: Decimal | None
    purpose: str | None
    bank_account_id: uuid.UUID | None
    counterparty_id: uuid.UUID | None
    beneficiary_name: str | None
    beneficiary_idno: str | None
    beneficiary_iban: str | None = None
    counterparty_bank_account_id: uuid.UUID | None = None
    invoice_document_id: uuid.UUID | None
    bank_status: str | None
    kind: str | None = None
    tax_kind: str | None = None
    operation: str | None = None
    account_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None
    is_posted: bool | None
    version: int | None
    lines: list[PaymentLineIn]


def _out(db: Session, doc: Document, order: PaymentOrder) -> PaymentOut:
    invoice_doc = (
        db.scalar(select(Invoice.document_id).where(Invoice.id == order.invoice_id)) if order.invoice_id else None
    )
    return PaymentOut(
        document_id=doc.id,
        direction=order.direction,
        doc_number=doc.doc_number,
        doc_date=doc.doc_date,
        amount=doc.total_amount,
        currency=doc.currency,
        exchange_rate=order.exchange_rate,
        purpose=order.purpose,
        bank_account_id=order.bank_account_id,
        counterparty_id=doc.counterparty_id,
        beneficiary_name=order.beneficiary_name,
        beneficiary_idno=order.beneficiary_idno,
        beneficiary_iban=order.beneficiary_iban,
        counterparty_bank_account_id=order.counterparty_bank_account_id,
        invoice_document_id=invoice_doc,
        bank_status=order.bank_status,
        kind=order.kind,
        tax_kind=order.tax_kind,
        operation=order.operation,
        account_id=order.account_id,
        person_id=order.person_id,
        is_posted=doc.is_posted,
        version=doc.version,
        lines=[PaymentLineIn(grant_id=ln.grant_id, amount=ln.amount) for ln in order.lines],
    )


def _get(db: Session, ctx: OrgContext, document_id: uuid.UUID, lock: bool = False) -> tuple[Document, PaymentOrder]:
    query = (
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.id == document_id, Document.organization_id == ctx.organization_id)
    )
    row = db.execute(query.with_for_update(of=Document) if lock else query).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ordinul de plată nu a fost găsit")
    return row[0], row[1]


def _beneficiary(db: Session, order: PaymentOrder, counterparty: Counterparty | None, body: PaymentIn, currency: str) -> None:
    """Contul beneficiarului: cel ales, un IBAN nou (se salvează la beneficiar) sau cel potrivit plății."""
    account, iban = None, None
    if counterparty:
        try:
            account, iban = choose(db, counterparty, body.counterparty_bank_account_id, body.beneficiary_iban,
                                   order.tax_kind, currency)  # fmt: skip
        except BeneficiaryError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)) from e
    elif body.counterparty_bank_account_id or body.beneficiary_iban:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți mai întâi beneficiarul")
    order.counterparty_bank_account_id = account.id if account else None
    order.beneficiary_iban = iban


def _apply(db: Session, ctx: OrgContext, doc: Document, order: PaymentOrder, body: PaymentIn) -> None:
    org = ctx.organization_id
    bank = db.get(BankAccount, body.bank_account_id)
    if bank is None or bank.organization_id != org:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contul bancar nu aparține organizației")
    currency = (body.currency or bank.currency).upper()
    if currency != bank.currency:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Contul bancar este în {bank.currency}")
    counterparty = None
    if body.counterparty_id:
        counterparty = db.get(Counterparty, body.counterparty_id)
        if counterparty is None or counterparty.organization_id != org:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contrapartida nu aparține organizației")
    invoice = None
    if body.invoice_document_id:
        invoice = db.scalar(
            select(Invoice)
            .join(Document, Document.id == Invoice.document_id)
            .where(Invoice.document_id == body.invoice_document_id, Document.organization_id == org)
        )
        if invoice is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Factura nu aparține organizației")
    grant_ids = {ln.grant_id for ln in body.lines if ln.grant_id}
    if (
        grant_ids
        and set(db.scalars(select(Grant.id).where(Grant.id.in_(grant_ids), Grant.organization_id == org))) != grant_ids
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Grantul nu aparține organizației")

    if body.operation is not None:
        kind = "bank_payment" if body.direction == PaymentDirection.outgoing else "bank_receipt"
        if body.operation not in OPS[kind]:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tipul operațiunii nu se potrivește cu plata / încasarea")
        if body.operation in NGO_OPS and not org_is_ngo(db, org):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Operațiunea e doar pentru organizațiile necomerciale")
    if body.account_id is not None:
        acc = db.get(Account, body.account_id)
        if acc is None or acc.organization_id != org:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contul contabil nu aparține organizației")
    if body.person_id is not None:
        person = db.get(Person, body.person_id)
        if person is None or person.organization_id != org:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Persoana nu aparține organizației")
    doc.doc_number = (body.doc_number or "").strip() or doc.doc_number or next_number(db, org)
    doc.doc_date = body.doc_date
    doc.total_amount = body.amount
    doc.currency = currency
    doc.counterparty_id = body.counterparty_id
    order.direction = body.direction
    order.operation = body.operation
    order.account_id = body.account_id
    order.person_id = body.person_id
    order.exchange_rate = body.exchange_rate
    order.purpose = body.purpose
    order.bank_account_id = bank.id
    order.invoice_id = invoice.id if invoice else None
    order.is_urgent = body.is_urgent
    # instantaneu: ce s-a trimis la bancă rămâne așa chiar dacă se schimbă contrapartida
    order.beneficiary_name = counterparty.name if counterparty else None
    order.beneficiary_idno = counterparty.idno if counterparty else None
    _beneficiary(db, order, counterparty, body, currency)
    order.lines = [PaymentOrderLine(grant_id=ln.grant_id, amount=ln.amount) for ln in body.lines]


def next_number(db: Session, org: uuid.UUID) -> str:
    """Următorul număr de ordin: cel mai mare număr numeric al ordinelor noastre + 1
    (fără rândurile aduse din extras, care au numerele băncii)."""
    imported = select(BankTransaction.document_id).where(BankTransaction.match == "new_draft",
                                                         BankTransaction.document_id.is_not(None))
    numbers = db.scalars(
        select(Document.doc_number)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.organization_id == org, PaymentOrder.direction == PaymentDirection.outgoing,
               Document.doc_number.op("~")(r"^\d{1,9}$"), Document.id.not_in(imported))
    ).all()
    return str(max((int(n) for n in numbers), default=0) + 1)


class OperationOut(BaseModel):
    code: str
    label: str
    needs: list[str]
    optional: list[str]
    explicit: str | None
    default_account: str | None


@router.get("/operations", response_model=dict[str, list[OperationOut]])
def operations(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict[str, list[OperationOut]]:
    """Tipurile operațiunii, după direcție (outgoing = plată, incoming = încasare); la entitățile comerciale fără
    operațiunile ONG (granturi, cotizații) și fără câmpul de proiect."""
    ngo = org_is_ngo(db, ctx.organization_id)
    return {
        direction: [OperationOut(code=c, label=d.label, needs=list(d.needs),
                                 optional=[o for o in d.optional if ngo or o != "grant"],
                                 explicit=d.explicit, default_account=d.default_account)
                    for c, d in OPS[kind].items() if ngo or c not in NGO_OPS]
        for direction, kind in (("outgoing", "bank_payment"), ("incoming", "bank_receipt"))
    }


@router.get("/next-number")
def get_next_number(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return {"doc_number": next_number(db, ctx.organization_id)}


# ───────────── jurnalul băncii (ca „Банковские выписки” din 1C): încasări și plăți, cu Dt / Kt ─────────────


class JournalRow(BaseModel):
    document_id: uuid.UUID
    doc_number: str | None
    doc_date: date | None
    direction: PaymentDirection
    receipt: Decimal | None
    payment: Decimal | None
    currency: str | None
    counterparty_name: str | None
    purpose: str | None
    operation: str | None
    operation_label: str | None
    debit_account: str | None
    credit_account: str | None
    bank_account_id: uuid.UUID | None
    is_posted: bool
    from_statement: bool
    treasury_kind: str | None = None
    source: str = "order"  # order = ordin de plată; treasury = document „Încasare pe cont / Plată din cont”


class JournalOut(BaseModel):
    rows: list[JournalRow]
    opening: Decimal | None = None  # soldul contului bancar ales (doar cu un cont ales)
    receipts: Decimal
    payments: Decimal
    closing: Decimal | None = None


def _bank_balance(db: Session, org: uuid.UUID, bank: BankAccount, before: date) -> Decimal | None:
    """Soldul contului bancar înainte de o dată: pe contul contabil, sau pe subcontoul băncii când contul
    contabil e comun mai multor conturi bancare."""
    if bank.account_id is None:
        return None
    shared = db.scalar(select(func.count()).select_from(BankAccount).where(
        BankAccount.organization_id == org, BankAccount.account_id == bank.account_id)) > 1

    def side(column, letter: str) -> Decimal:
        q = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
            EntryLine.organization_id == org, EntryLine.entry_date < before, column == bank.account_id)
        if shared:
            q = q.where(select(EntryLineAnalytics.entry_line_id).where(
                EntryLineAnalytics.entry_line_id == EntryLine.id, EntryLineAnalytics.entry_date == EntryLine.entry_date,
                EntryLineAnalytics.side == letter, EntryLineAnalytics.subconto_type == SubcontoType.bank_account,
                EntryLineAnalytics.ref_id == bank.id).exists())
        return Decimal(db.scalar(q))

    return side(EntryLine.debit_account_id, "D") - side(EntryLine.credit_account_id, "K")


@router.get("/journal", response_model=JournalOut)
def journal(
    date_from: date | None = None,
    date_to: date | None = None,
    bank_account_id: uuid.UUID | None = None,
    direction: PaymentDirection | None = None,
    q: str | None = None,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> JournalOut:
    org = ctx.organization_id
    query = (
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.organization_id == org, Document.deletion_mark.is_not(True))
    )
    if date_from:
        query = query.where(Document.doc_date >= date_from)
    if date_to:
        query = query.where(Document.doc_date <= date_to)
    if bank_account_id:
        query = query.where(PaymentOrder.bank_account_id == bank_account_id)
    if direction:
        query = query.where(PaymentOrder.direction == direction)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(Document.doc_number.ilike(like), PaymentOrder.purpose.ilike(like),
                                PaymentOrder.beneficiary_name.ilike(like)))
    pairs = db.execute(query.order_by(Document.doc_date, Document.created_at).limit(3000)).all()
    ids = [d.id for d, _ in pairs]
    codes = dict(db.execute(select(Account.id, Account.code).where(Account.organization_id == org)).all())
    posted: dict[uuid.UUID, tuple[list[str], list[str]]] = {}
    if ids:
        for doc_id, dt, kt in db.execute(select(EntryLine.document_id, EntryLine.debit_account_id,
                                                EntryLine.credit_account_id).where(EntryLine.document_id.in_(ids))):
            d, k = posted.setdefault(doc_id, ([], []))
            d.append(codes.get(dt, "")), k.append(codes.get(kt, ""))
    names = dict(db.execute(select(Counterparty.id, Counterparty.name).where(Counterparty.organization_id == org)).all())
    imported = set(db.scalars(select(BankTransaction.document_id).where(BankTransaction.document_id.in_(ids)))) if ids else set()
    rows, receipts, payments = [], Decimal(0), Decimal(0)
    for doc, order in pairs:
        if doc.id in posted:
            d, k = posted[doc.id]
        else:
            try:
                gen = preview_payment(db, org, doc.id)
                d = [codes.get(g.line.debit_account_id, "") for g in gen]
                k = [codes.get(g.line.credit_account_id, "") for g in gen]
            except PostingError:
                d, k = [], []
        kind = "bank_payment" if order.direction == PaymentDirection.outgoing else "bank_receipt"
        opdef = OPS[kind].get(order.operation or "")
        tax_label = {"income_tax": "Plata impozitului pe venit (salarii)", "cnas": "Plata CNAS (salarii)", "cnam": "Plata CNAM (salarii)",
                     "net_salary": "Plata salariilor pe card"}.get(order.tax_kind or "", "Plata salariilor / impozitelor")
        label = opdef.label if opdef else (tax_label if order.kind == "grouped_tax"
                                           else "Plată către furnizor" if order.direction == PaymentDirection.outgoing
                                           else "Încasare")
        amount = doc.total_amount or Decimal(0)
        incoming = order.direction == PaymentDirection.incoming
        if doc.is_posted:
            receipts += amount if incoming else 0
            payments += 0 if incoming else amount
        rows.append(JournalRow(
            document_id=doc.id, doc_number=doc.doc_number, doc_date=doc.doc_date, direction=order.direction,
            receipt=amount if incoming else None, payment=None if incoming else amount, currency=doc.currency,
            counterparty_name=order.beneficiary_name or names.get(doc.counterparty_id), purpose=order.purpose,
            operation=order.operation, operation_label=label,
            debit_account=", ".join(dict.fromkeys(x for x in d if x)) or None,
            credit_account=", ".join(dict.fromkeys(x for x in k if x)) or None,
            bank_account_id=order.bank_account_id, is_posted=bool(doc.is_posted), from_statement=doc.id in imported,
        ))  # fmt: skip
    # documentele „Încasare pe cont” / „Plată din cont” / transferurile: în același jurnal
    tq = (
        select(Document, TreasuryDoc)
        .join(TreasuryDoc, TreasuryDoc.document_id == Document.id)
        .where(Document.organization_id == org, Document.deletion_mark.is_not(True),
               TreasuryDoc.kind.in_(("bank_receipt", "bank_payment", "bank_transfer")))
    )
    if date_from:
        tq = tq.where(Document.doc_date >= date_from)
    if date_to:
        tq = tq.where(Document.doc_date <= date_to)
    if bank_account_id:
        tq = tq.where(or_(TreasuryDoc.bank_account_id == bank_account_id, TreasuryDoc.bank_account_to_id == bank_account_id))
    if q and q.strip():
        like = f"%{q.strip()}%"
        tq = tq.where(or_(Document.doc_number.ilike(like), TreasuryDoc.purpose.ilike(like)))
    tpairs = db.execute(tq.limit(3000)).all()
    tids = [d.id for d, _ in tpairs]
    if tids:
        for doc_id, dt, kt in db.execute(select(EntryLine.document_id, EntryLine.debit_account_id,
                                                EntryLine.credit_account_id).where(EntryLine.document_id.in_(tids))):
            d, k = posted.setdefault(doc_id, ([], []))
            d.append(codes.get(dt, "")), k.append(codes.get(kt, ""))
    for doc, td in tpairs:
        incoming = td.kind == "bank_receipt" or (td.kind == "bank_transfer" and bank_account_id is not None
                                                 and td.bank_account_to_id == bank_account_id)
        dirn = PaymentDirection.incoming if incoming else PaymentDirection.outgoing
        if direction and dirn != direction:
            continue
        amount = (td.amount_to if td.kind == "bank_transfer" and incoming and td.amount_to else doc.total_amount) or Decimal(0)
        if doc.is_posted:
            receipts += amount if incoming else 0
            payments += 0 if incoming else amount
        opdef = OPS.get(td.kind, {}).get(td.operation or "")
        d, k = posted.get(doc.id, ([], []))
        rows.append(JournalRow(
            document_id=doc.id, doc_number=doc.doc_number, doc_date=doc.doc_date, direction=dirn,
            receipt=amount if incoming else None, payment=None if incoming else amount, currency=doc.currency,
            counterparty_name=names.get(doc.counterparty_id), purpose=td.purpose, operation=td.operation,
            operation_label=opdef.label if opdef else None,
            debit_account=", ".join(dict.fromkeys(x for x in d if x)) or None,
            credit_account=", ".join(dict.fromkeys(x for x in k if x)) or None,
            bank_account_id=td.bank_account_id, is_posted=bool(doc.is_posted), from_statement=False, source="treasury",
            treasury_kind=td.kind,
        ))  # fmt: skip
    rows.sort(key=lambda r: (r.doc_date or date.min, r.doc_number or ""))
    opening = closing = None
    if bank_account_id and not direction and not (q and q.strip()):
        bank = db.get(BankAccount, bank_account_id)
        if bank is not None and bank.organization_id == org:
            opening = _bank_balance(db, org, bank, date_from or date(1900, 1, 1))
            if opening is not None:
                end = _bank_balance(db, org, bank, (date_to or date(2999, 12, 30)) + timedelta(days=1))
                closing = end
    return JournalOut(rows=rows, opening=opening, receipts=receipts, payments=payments, closing=closing)


@router.get("", response_model=list[PaymentOut])
def list_payments(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[PaymentOut]:
    rows = db.execute(
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.organization_id == ctx.organization_id)
        .order_by(Document.doc_date.desc(), Document.doc_number.desc())
        .limit(500)
    ).all()
    return [_out(db, doc, order) for doc, order in rows]


@router.post("", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
def create_payment(
    body: PaymentIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> PaymentOut:
    ctx.require(POSTING_ROLES)
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.payment_order, uploaded_by=ctx.user.id)
    order = PaymentOrder(direction=body.direction)
    _apply(db, ctx, doc, order, body)
    db.add(doc)
    db.flush()
    order.document_id = doc.id
    db.add(order)
    db.flush()
    sync_order_settlement(db, ctx.organization_id, doc, order, ctx.user.id)
    write_audit(
        db,
        action="create",
        entity="documents",
        entity_id=doc.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
    )
    reconcile_document(db, doc.id)
    db.commit()
    return _out(db, doc, order)


# ───────────── Plăți de făcut: facturile primite neachitate → ordine de plată, din oricare cont al firmei ─────────────


class ToPayInvoice(BaseModel):
    document_id: uuid.UUID
    counterparty_id: uuid.UUID
    counterparty_name: str
    series: str | None
    doc_number: str | None
    doc_date: date | None
    total: Decimal
    paid: Decimal
    remaining: Decimal
    has_iban: bool
    budget_warnings: list[str] = []


class ToPayAccount(BaseModel):
    bank_account_id: uuid.UUID
    label: str
    currency: str
    balance: Decimal | None


class ToPayOut(BaseModel):
    invoices: list[ToPayInvoice]
    accounts: list[ToPayAccount]
    total: Decimal


@router.get("/to-pay", response_model=ToPayOut)
def to_pay(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ToPayOut:
    """Toate facturile primite (înregistrate) cu rest de achitat, de la toți furnizorii, plus conturile firmei cu soldul."""
    from app.grants.models import Grant
    from app.l2.models import CounterpartyBankAccount
    from app.posting.models import AccountTurnover
    from app.treasury.settlements import paid_by_invoice

    org = ctx.organization_id
    rows = db.execute(
        select(Document, Invoice.series, Counterparty).join(Invoice, Invoice.document_id == Document.id)
        .join(Counterparty, Counterparty.id == Document.counterparty_id)
        .where(Document.organization_id == org, Document.is_posted.is_(True), Document.deletion_mark.is_not(True))
        .order_by(Document.doc_date, Document.doc_number)
    ).all()  # fmt: skip
    paid = paid_by_invoice(db, org, [d.id for d, _, _ in rows])
    with_iban = set(db.scalars(select(CounterpartyBankAccount.counterparty_id).where(
        CounterpartyBankAccount.organization_id == org, CounterpartyBankAccount.is_active.is_(True))))  # fmt: skip
    from app.treasury.models import InvoiceSettlement

    # include și plățile pregătite, încă neînregistrate — o singură interogare pentru toate facturile
    allocated = dict(db.execute(select(InvoiceSettlement.invoice_document_id, func.sum(InvoiceSettlement.amount))
                                .where(InvoiceSettlement.organization_id == org).group_by(InvoiceSettlement.invoice_document_id)).all())  # fmt: skip
    out = []
    for d, series, cp in rows:
        total = d.total_amount or Decimal(0)
        left = total - Decimal(allocated.get(d.id) or 0)
        if left <= 0:
            continue
        out.append(ToPayInvoice(document_id=d.id, counterparty_id=cp.id, counterparty_name=cp.name, series=series, doc_number=d.doc_number,
                                doc_date=d.doc_date, total=total, paid=paid.get(d.id, Decimal(0)), remaining=left, has_iban=cp.id in with_iban))  # fmt: skip
    from app.grants.cost_budgets import invoice_budget_warnings

    warn = invoice_budget_warnings(db, org, [i.document_id for i in out])
    for i in out:
        i.budget_warnings = warn.get(i.document_id, [])
    accounts = []
    for b in db.scalars(select(BankAccount).where(BankAccount.organization_id == org)):
        bal = None
        if b.account_id:
            bal = db.scalar(select(func.coalesce(func.sum(AccountTurnover.debit - AccountTurnover.credit), 0))
                            .where(AccountTurnover.account_id.in_(family_of(db, b.account_id))))  # fmt: skip
            bal = Decimal(bal)
        try:
            iban = b.iban  # cheia proprie a conturilor bancare (crypto_bank), nu cea a datelor personale
        except Exception:  # noqa: BLE001
            iban = ""
        g = db.get(Grant, b.grant_id) if b.grant_id else None
        grant = f" · {g.code}" if g is not None and g.code else ""
        accounts.append(ToPayAccount(bank_account_id=b.id, label=f"{b.bank_name or 'Bancă'} …{iban[-6:]}{grant} ({b.currency})",
                                     currency=b.currency, balance=bal))  # fmt: skip
    return ToPayOut(invoices=out, accounts=accounts, total=sum((i.remaining for i in out), Decimal(0)))


class PayItem(BaseModel):
    invoice_document_id: uuid.UUID
    amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2, description="gol = tot restul")


class PayIn(BaseModel):
    bank_account_id: uuid.UUID
    doc_date: date
    items: list[PayItem] = Field(min_length=1, max_length=200)


class PayResult(BaseModel):
    created: list[PaymentOut]
    errors: list[str]


def invoice_purpose(series: str | None, number: str | None, when: date | None, vat: Decimal) -> str:
    ref = f"{series or ''}{number or ''}".strip() or "fără număr"
    day_ = when.strftime("%d.%m.%Y") if when else ""
    tva = f"inclusiv TVA {vat:.2f} lei" if vat > 0 else "fără TVA"
    return f"Achitarea facturii {ref} din {day_}, {tva}"[:210]


@router.post("/to-pay", response_model=PayResult, status_code=status.HTTP_201_CREATED)
def pay_invoices(body: PayIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> PayResult:
    """Câte un ordin de plată (nețtrimis, neînregistrat) pe fiecare factură bifată: suma = restul de achitat (sau suma dată),
    destinația cu numărul facturii și TVA-ul, contul beneficiarului = contul lui principal. Exportul spre bancă se face apoi
    din lista ordinelor („Fișier pentru bancă”)."""
    from app.documents.models import InvoiceLine
    from app.treasury.settlements import _allocated

    ctx.require(POSTING_ROLES)
    created, errors = [], []
    for it in body.items:
        row = db.execute(select(Document, Invoice).join(Invoice, Invoice.document_id == Document.id)
                         .where(Document.id == it.invoice_document_id, Document.organization_id == ctx.organization_id)).first()  # fmt: skip
        if row is None:
            errors.append("Factura nu aparține organizației")
            continue
        d, inv = row
        label = f"{inv.series or ''}{d.doc_number or ''}"
        left = (d.total_amount or Decimal(0)) - _allocated(db, ctx.organization_id, invoice_id=d.id)
        amount = it.amount or left
        if left <= 0 or amount > left:
            errors.append(f"Factura {label}: restul de achitat este {max(left, Decimal(0)):.2f}")
            continue
        net = db.scalar(select(func.coalesce(func.sum(InvoiceLine.amount), 0)).where(InvoiceLine.invoice_id == inv.id))
        vat = max((d.total_amount or Decimal(0)) - Decimal(net), Decimal(0))
        if amount < (d.total_amount or amount):  # plată parțială: TVA-ul proporțional
            vat = (vat * amount / d.total_amount).quantize(Decimal("0.01"))
        body_one = PaymentIn(direction=PaymentDirection.outgoing, operation="supplier", doc_date=body.doc_date, amount=amount,
                             purpose=invoice_purpose(inv.series, d.doc_number, d.doc_date, vat), bank_account_id=body.bank_account_id,
                             counterparty_id=d.counterparty_id, invoice_document_id=d.id)  # fmt: skip
        try:
            created.append(create_payment(body_one, ctx, db))
        except HTTPException as exc:
            db.rollback()
            errors.append(f"Factura {label}: {exc.detail}")
    return PayResult(created=created, errors=errors)


@router.get("/{document_id}/print", response_class=HTMLResponse)
def print_payment(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> HTMLResponse:
    """Ordinul de plată pentru tipar: plătitorul, beneficiarul, suma în cifre și în litere, destinația. Banca primește
    ordinul în format electronic; foaia tipărită e pentru dosarul contabil și semnături."""
    from html import escape

    from app.bank.models import BankAccount
    from app.cashfin.router import _fmt, _page
    from app.cashfin.words import amount_words
    from app.workspaces.models import Organization

    doc, po = _get(db, ctx, document_id)
    org = db.get(Organization, ctx.organization_id)
    bank = db.get(BankAccount, po.bank_account_id) if po.bank_account_id else None
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    cur = doc.currency or "MDL"
    amount = doc.total_amount or Decimal(0)
    payer = [org.name if org else "", f"IDNO {org.idno}" if org else "", bank.iban if bank else "", (bank.bank_name or "") if bank else ""]
    from app.l2.models import CounterpartyBankAccount

    cba = db.get(CounterpartyBankAccount, po.counterparty_bank_account_id) if po.counterparty_bank_account_id else None
    ben_idno = po.beneficiary_idno or (cp.idno if cp else None)
    ben = [po.beneficiary_name or (cp.name if cp else ""), f"IDNO {ben_idno}" if ben_idno else "",
           po.beneficiary_iban or (cba.iban if cba else ""), (cba.bank_name or "") if cba else ""]  # fmt: skip
    cell = lambda xs: "<br>".join(escape(x) for x in xs if x)  # noqa: E731
    body = (f"<h1>ORDIN DE PLATĂ nr. {escape(doc.doc_number or '')} din {doc.doc_date:%d.%m.%Y}"
            f"{' — URGENT' if po.is_urgent else ''}</h1><table>"
            f"<tr><td>Plătitor</td><td>{cell(payer)}</td></tr>"
            f"<tr><td>Beneficiar</td><td>{cell(ben)}</td></tr>"
            f"<tr><td>Suma</td><td><b>{_fmt(amount)} {escape(cur)}</b></td></tr>"
            f"<tr><td>Suma în litere</td><td>{escape(amount_words(amount, cur))}</td></tr>"
            f"<tr><td>Destinația plății</td><td>{escape(po.purpose or '')}</td></tr></table>"
            "<p>Conducător: ____________ &nbsp; Contabil-șef: ____________ &nbsp; L.Ș.</p>")  # fmt: skip
    return _page(f"Ordin de plată {doc.doc_number or ''}", body)


@router.get("/{document_id}", response_model=PaymentOut)
def get_payment(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> PaymentOut:
    doc, order = _get(db, ctx, document_id)
    return _out(db, doc, order)


@router.put("/{document_id}", response_model=PaymentOut)
def update_payment(
    document_id: uuid.UUID, body: PaymentIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> PaymentOut:
    ctx.require(POSTING_ROLES)
    doc, order = _get(db, ctx, document_id, lock=True)
    if body.version is not None and body.version != doc.version:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Ordinul a fost modificat între timp de alt utilizator; redeschideți-l"
        )
    if doc.is_posted:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Ordinul este înregistrat; anulați înregistrarea ca să-l modificați"
        )
    if order.kind == "grouped_tax":
        # rândurile pe persoane vin din calculul salariului; aici se schimbă doar beneficiarul și IBAN-ul lui
        counterparty = db.get(Counterparty, body.counterparty_id) if body.counterparty_id else None
        if body.counterparty_id and (counterparty is None or counterparty.organization_id != ctx.organization_id):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contrapartida nu aparține organizației")
        doc.counterparty_id = counterparty.id if counterparty else None
        if counterparty:
            order.beneficiary_name, order.beneficiary_idno = counterparty.name, counterparty.idno
        _beneficiary(db, order, counterparty, body, doc.currency or "MDL")
    else:
        _apply(db, ctx, doc, order, body)
    doc.version = (doc.version or 1) + 1
    db.flush()
    sync_order_settlement(db, ctx.organization_id, doc, order, ctx.user.id)
    write_audit(
        db,
        action="update",
        entity="documents",
        entity_id=doc.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
    )
    db.commit()
    return _out(db, doc, order)


@router.post("/{document_id}/preview", response_model=list[PreviewLine])
def preview(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[PreviewLine]:
    _get(db, ctx, document_id)
    try:
        return preview_out(db, preview_payment(db, ctx.organization_id, document_id))
    except PostingError as exc:
        raise http_error(exc) from None


@router.post("/{document_id}/post", response_model=list[EntryLineOut])
def post(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _get(db, ctx, document_id)
    try:
        created = post_payment(db, ctx.organization_id, document_id, ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return created


@router.post("/{document_id}/unpost", status_code=status.HTTP_204_NO_CONTENT)
def unpost(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    _get(db, ctx, document_id)
    try:
        unpost_document(db, organization_id=ctx.organization_id, document_id=document_id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()


