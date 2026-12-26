"""Potrivirea încasărilor de la clienți cu facturile emise: pentru fiecare încasare (din extras sau casă) cu sumă
nelegată se propun facturile deschise ale aceluiași client — întâi cea al cărei număr apare în destinație, apoi cea
cu aceeași sumă, apoi cele mai vechi (FIFO). Legarea nu schimbă înregistrările contabile (Dt 242 — Kt 221 rămâne),
doar starea facturilor: achitată / rest de încasat."""

import re
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Counterparty
from app.core.db import get_db
from app.documents.models import Document
from app.sales import service
from app.sales.models import SalesInvoice, SalesSettlement
from app.treasury.models import TreasuryDoc

router = APIRouter(prefix="/organizations/{organization_id}/sales/receipt-matching", tags=["vânzări"])
ZERO = Decimal(0)


class Allocation(BaseModel):
    invoice_id: uuid.UUID
    invoice_document_id: uuid.UUID
    ref: str
    invoice_date: date | None
    open: Decimal
    amount: Decimal
    reason: str


class ReceiptMatch(BaseModel):
    receipt_document_id: uuid.UUID
    doc_number: str | None
    doc_date: date | None
    client: str | None
    amount: Decimal
    free: Decimal  # suma încă nelegată de facturi
    purpose: str | None
    is_posted: bool
    allocations: list[Allocation]
    left: Decimal  # ce rămâne nelegat după propunere (avans / plată fără factură)


def _ref(inv: SalesInvoice) -> str:
    return f"{inv.series}{inv.number}".strip() or inv.number


def _mentions(purpose: str, inv: SalesInvoice) -> bool:
    """Numărul facturii apare în destinație ca cuvânt întreg (ex. „FA 0012”, „nr.12”, „AB-12”)."""
    text = (purpose or "").upper()
    full = re.sub(r"\s+", "", _ref(inv).upper())
    if full and full in re.sub(r"\s+", "", text) and len(full) >= 3:
        return True
    num = (inv.number or "").lstrip("0")
    return bool(num) and re.search(rf"(?<!\d)0*{re.escape(num)}(?!\d)", text) is not None and len(num) >= 2


def suggestions(db: Session, org: uuid.UUID, date_from: date | None = None, date_to: date | None = None) -> list[ReceiptMatch]:
    linked = (select(SalesSettlement.receipt_document_id, func.sum(SalesSettlement.amount).label("s"))
              .where(SalesSettlement.organization_id == org).group_by(SalesSettlement.receipt_document_id).subquery())  # fmt: skip
    q = (select(Document, TreasuryDoc, Counterparty, func.coalesce(linked.c.s, 0))
         .join(TreasuryDoc, TreasuryDoc.document_id == Document.id)
         .join(Counterparty, Counterparty.id == Document.counterparty_id)
         .outerjoin(linked, linked.c.receipt_document_id == Document.id)
         .where(Document.organization_id == org, TreasuryDoc.kind.in_(("bank_receipt", "cash_receipt")),
                TreasuryDoc.operation == "customer", Document.deletion_mark.is_not(True))
         .order_by(Document.doc_date, Document.doc_number))  # fmt: skip
    if date_from:
        q = q.where(Document.doc_date >= date_from)
    if date_to:
        q = q.where(Document.doc_date <= date_to)
    receipts = [(d, td, cp, Decimal(s)) for d, td, cp, s in db.execute(q).all() if (d.total_amount or ZERO) - Decimal(s) > 0]
    if not receipts:
        return []
    cps = {d.counterparty_id for d, *_ in receipts}
    inv_rows = db.execute(
        select(SalesInvoice, Document).join(Document, Document.id == SalesInvoice.document_id)
        .where(SalesInvoice.organization_id == org, SalesInvoice.kind == "invoice", SalesInvoice.status == "active",
               Document.is_posted.is_(True), Document.deletion_mark.is_not(True), Document.counterparty_id.in_(cps))
        .order_by(Document.doc_date, SalesInvoice.number)
    ).all()  # fmt: skip
    open_left: dict[uuid.UUID, Decimal] = {}
    by_client: dict[uuid.UUID, list[tuple[SalesInvoice, Document]]] = {}
    balances = service.balances_bulk(db, [inv for inv, _ in inv_rows])
    for inv, idoc in inv_rows:
        bal = balances[inv.id]
        if bal > 0:
            open_left[inv.id] = bal
            by_client.setdefault(idoc.counterparty_id, []).append((inv, idoc))
    out = []
    for d, td, cp, s in receipts:
        free = (d.total_amount or ZERO) - s
        left = free
        allocs: list[Allocation] = []
        cands = [(i, idoc) for i, idoc in by_client.get(d.counterparty_id, [])
                 if (idoc.currency or "MDL") == (d.currency or "MDL")]  # fmt: skip

        def take(inv, idoc, reason):
            nonlocal left
            amt = min(left, open_left[inv.id])
            if amt <= 0:
                return
            allocs.append(Allocation(invoice_id=inv.id, invoice_document_id=idoc.id, ref=_ref(inv), invoice_date=idoc.doc_date,
                                     open=open_left[inv.id], amount=amt, reason=reason))  # fmt: skip
            open_left[inv.id] -= amt
            left -= amt

        text = f"{td.purpose or ''} {td.basis or ''}"
        for inv, idoc in cands:
            if left > 0 and open_left[inv.id] > 0 and _mentions(text, inv):
                take(inv, idoc, "numărul facturii e în destinația plății")
        for inv, idoc in cands:
            if left > 0 and not allocs and open_left[inv.id] == left:
                take(inv, idoc, "aceeași sumă")
        for inv, idoc in cands:
            if left > 0 and open_left[inv.id] > 0 and (idoc.doc_date is None or d.doc_date is None or idoc.doc_date <= d.doc_date):
                take(inv, idoc, "cea mai veche factură neachitată")
        out.append(ReceiptMatch(receipt_document_id=d.id, doc_number=d.doc_number, doc_date=d.doc_date, client=cp.name,
                                amount=d.total_amount or ZERO, free=free, purpose=td.purpose, is_posted=bool(d.is_posted),
                                allocations=allocs, left=left))  # fmt: skip
    return out


@router.get("", response_model=list[ReceiptMatch])
def list_matches(date_from: date | None = None, date_to: date | None = None, ctx: OrgContext = Depends(get_org_context),
                 db: Session = Depends(get_db)):  # fmt: skip
    return suggestions(db, ctx.organization_id, date_from, date_to)


class ApplyIn(BaseModel):
    receipt_document_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class ApplyOut(BaseModel):
    linked_receipts: int
    linked_invoices: int
    amount: Decimal
    remaining: list[ReceiptMatch]


@router.post("/apply", response_model=ApplyOut)
def apply_matches(body: ApplyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Leagă încasările bifate după propunerea calculată acum pe server (nu după ce a trimis pagina): fiecare factură
    primește cel mult restul ei, iar o încasare — cel mult suma ei nelegată."""
    ctx.require(POSTING_ROLES)
    org = ctx.organization_id
    wanted = set(body.receipt_document_ids)
    found = {m.receipt_document_id for m in suggestions(db, org)}
    if not wanted & found and wanted:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nu sunt încasări de legat printre cele alese")
    receipts = invoices = 0
    total = ZERO
    for m in suggestions(db, org):
        if m.receipt_document_id not in wanted or not m.allocations:
            continue
        for a in m.allocations:
            row = db.scalar(select(SalesSettlement).where(SalesSettlement.receipt_document_id == m.receipt_document_id,
                                                          SalesSettlement.sales_invoice_id == a.invoice_id))  # fmt: skip
            if row is None:
                db.add(SalesSettlement(organization_id=org, receipt_document_id=m.receipt_document_id, sales_invoice_id=a.invoice_id,
                                       amount=a.amount))  # fmt: skip
            else:
                row.amount += a.amount
            invoices += 1
            total += a.amount
        receipts += 1
        write_audit(db, action="update", entity="documents", entity_id=m.receipt_document_id, organization_id=org, user_id=ctx.user.id,
                    new_values={"auto_settlements": [{"invoice": a.ref, "amount": str(a.amount)} for a in m.allocations]})  # fmt: skip
        db.flush()
    db.commit()
    return ApplyOut(linked_receipts=receipts, linked_invoices=invoices, amount=total, remaining=suggestions(db, org))
