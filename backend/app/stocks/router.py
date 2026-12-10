"""Rutele stocurilor: nomenclatorul de materiale, actele de intrare / casare, solduri, cifra de control 616 = 716."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account, Counterparty
from app.core.db import get_db
from app.core.enums import DocumentType
from app.documents.models import Document
from app.grants.models import Grant
from app.posting.engine import PostingError, post_document, unpost_document
from app.posting.models import EntryLine
from app.posting.router import PreviewLine, http_error, preview_out
from app.stocks import service
from app.stocks.models import StockDoc, StockDocLine, StockItem
from app.verifications.settings import load_config

router = APIRouter(prefix="/organizations/{organization_id}/stocks", tags=["stocuri"])


# ───────────────────────── materiale ─────────────────────────


class ItemIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1)
    unit: str = Field(default="buc", min_length=1)
    account_id: uuid.UUID | None = None
    is_active: bool = True


class ItemOut(ItemIn):
    id: uuid.UUID
    account_code: str | None = None


def _item_out(db: Session, i: StockItem) -> ItemOut:
    code = db.scalar(select(Account.code).where(Account.id == i.account_id)) if i.account_id else None
    return ItemOut(id=i.id, code=i.code, name=i.name, unit=i.unit, account_id=i.account_id, is_active=i.is_active, account_code=code)


def _check_account(db: Session, ctx: OrgContext, account_id: uuid.UUID | None) -> None:
    if account_id and not db.scalar(select(Account.id).where(Account.id == account_id, Account.organization_id == ctx.organization_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contul nu a fost găsit")


@router.get("/items", response_model=list[ItemOut])
def list_items(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[ItemOut]:
    items = db.scalars(select(StockItem).where(StockItem.organization_id == ctx.organization_id).order_by(StockItem.code)).all()
    return [_item_out(db, i) for i in items]


@router.post("/items", response_model=ItemOut, status_code=status.HTTP_201_CREATED)
def create_item(body: ItemIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ItemOut:
    ctx.require(POSTING_ROLES)
    _check_account(db, ctx, body.account_id)
    if db.scalar(select(StockItem.id).where(StockItem.organization_id == ctx.organization_id, StockItem.code == body.code)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja un material cu acest cod")
    item = StockItem(organization_id=ctx.organization_id, **body.model_dump())
    db.add(item)
    db.flush()
    write_audit(db, action="create", entity="stock_items", entity_id=item.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _item_out(db, item)


def _item(db: Session, ctx: OrgContext, item_id: uuid.UUID) -> StockItem:
    item = db.scalar(select(StockItem).where(StockItem.id == item_id, StockItem.organization_id == ctx.organization_id))
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Materialul nu a fost găsit")
    return item


@router.put("/items/{item_id}", response_model=ItemOut)
def update_item(item_id: uuid.UUID, body: ItemIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ItemOut:
    ctx.require(POSTING_ROLES)
    item = _item(db, ctx, item_id)
    _check_account(db, ctx, body.account_id)
    clash = db.scalar(select(StockItem.id).where(StockItem.organization_id == ctx.organization_id, StockItem.code == body.code, StockItem.id != item.id))
    if clash:
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja un material cu acest cod")
    for k, v in body.model_dump().items():
        setattr(item, k, v)
    write_audit(db, action="update", entity="stock_items", entity_id=item.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _item_out(db, item)


# ───────────────────────── acte de intrare / casare ─────────────────────────


class LineIn(BaseModel):
    stock_item_id: uuid.UUID
    account_id: uuid.UUID | None = None
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=3)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    # intrare: partea rămasă neutilizată (implicit tot, dacă actul e „neutilizat în luna curentă”)
    deferred_amount: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)


class DocIn(BaseModel):
    kind: str = Field(pattern="^(intake|writeoff)$")
    doc_date: date
    doc_number: str | None = None
    grant_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None
    invoice_document_id: uuid.UUID | None = None
    unused_in_month: bool = False
    note: str | None = None
    lines: list[LineIn] = Field(min_length=1)


class LineOut(BaseModel):
    id: uuid.UUID
    stock_item_id: uuid.UUID
    item_name: str | None = None
    account_id: uuid.UUID | None
    quantity: Decimal | None
    amount: Decimal
    deferred_amount: Decimal


class DocOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    kind: str
    doc_number: str | None
    doc_date: date | None
    grant_id: uuid.UUID | None
    counterparty_id: uuid.UUID | None
    invoice_document_id: uuid.UUID | None
    unused_in_month: bool
    note: str | None
    total_amount: Decimal | None
    is_posted: bool
    lines: list[LineOut]


def _doc_out(db: Session, s: StockDoc) -> DocOut:
    doc = db.get(Document, s.document_id)
    names = dict(db.execute(select(StockItem.id, StockItem.name).where(StockItem.id.in_([ln.stock_item_id for ln in s.lines]))).all())
    return DocOut(
        id=s.id, document_id=s.document_id, kind=s.kind, doc_number=doc.doc_number, doc_date=doc.doc_date, grant_id=s.grant_id,
        counterparty_id=doc.counterparty_id, invoice_document_id=s.invoice_document_id, unused_in_month=s.unused_in_month,
        note=s.note, total_amount=doc.total_amount, is_posted=bool(doc.is_posted),
        lines=[
            LineOut(id=ln.id, stock_item_id=ln.stock_item_id, item_name=names.get(ln.stock_item_id), account_id=ln.account_id,
                    quantity=ln.quantity, amount=ln.amount, deferred_amount=ln.deferred_amount)
            for ln in s.lines
        ],
    )  # fmt: skip


def _sdoc(db: Session, ctx: OrgContext, doc_id: uuid.UUID, lock: bool = False) -> StockDoc:
    q = select(StockDoc).where(StockDoc.id == doc_id, StockDoc.organization_id == ctx.organization_id)
    s = db.scalar(q.with_for_update() if lock else q)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Actul nu a fost găsit")
    return s


def _next_number(db: Session, organization_id: uuid.UUID, kind: str, year: int) -> str:
    prefix = f"{service.PREFIX[kind]}{year}-"
    numbers = db.scalars(select(Document.doc_number).where(Document.organization_id == organization_id, Document.doc_number.like(f"{prefix}%"))).all()
    last = max((int(n.rsplit("-", 1)[1]) for n in numbers if n.rsplit("-", 1)[1].isdigit()), default=0)
    return f"{prefix}{last + 1:03d}"


def _apply(db: Session, ctx: OrgContext, s: StockDoc, doc: Document, body: DocIn) -> None:
    oid = ctx.organization_id
    if body.grant_id and not db.scalar(select(Grant.id).where(Grant.id == body.grant_id, Grant.organization_id == oid)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proiectul nu a fost găsit")
    if body.counterparty_id and not db.scalar(select(Counterparty.id).where(Counterparty.id == body.counterparty_id, Counterparty.organization_id == oid)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contrapartida nu a fost găsită")
    if body.invoice_document_id and not db.scalar(
        select(Document.id).where(Document.id == body.invoice_document_id, Document.organization_id == oid, Document.type == DocumentType.invoice)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Factura nu a fost găsită")
    if body.kind == service.WRITEOFF and not body.grant_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Actul de casare cere proiectul")
    items = {i.id for i in db.scalars(select(StockItem).where(StockItem.organization_id == oid, StockItem.id.in_([ln.stock_item_id for ln in body.lines])))}
    total = Decimal(0)
    s.lines.clear()
    db.flush()
    for pos, ln in enumerate(body.lines):
        if ln.stock_item_id not in items:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Materialul nu a fost găsit")
        _check_account(db, ctx, ln.account_id)
        deferred = Decimal(0)
        if body.kind == service.INTAKE:
            deferred = ln.deferred_amount if ln.deferred_amount is not None else (ln.amount if body.unused_in_month else Decimal(0))
            if deferred > ln.amount:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Rândul {pos + 1}: partea neutilizată depășește suma")
            if deferred > 0 and not body.unused_in_month:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Bifați „neutilizat în luna curentă” pentru a trece suma pe venituri anticipate")
        s.lines.append(StockDocLine(organization_id=oid, position=pos, stock_item_id=ln.stock_item_id, account_id=ln.account_id,
                                    quantity=ln.quantity, amount=ln.amount, deferred_amount=deferred))  # fmt: skip
        total += ln.amount
    s.kind, s.grant_id, s.invoice_document_id = body.kind, body.grant_id, body.invoice_document_id
    s.unused_in_month, s.note = body.unused_in_month and body.kind == service.INTAKE, body.note
    doc.doc_date, doc.total_amount, doc.counterparty_id = body.doc_date, total, body.counterparty_id
    db.flush()


@router.get("/docs", response_model=list[DocOut])
def list_docs(
    kind: str | None = Query(default=None, pattern="^(intake|writeoff)$"),
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> list[DocOut]:
    q = (
        select(StockDoc).join(Document, Document.id == StockDoc.document_id)
        .where(StockDoc.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True))
        .order_by(Document.doc_date.desc(), Document.doc_number.desc())
    )  # fmt: skip
    if kind:
        q = q.where(StockDoc.kind == kind)
    return [_doc_out(db, s) for s in db.scalars(q)]


@router.get("/docs/{doc_id}", response_model=DocOut)
def get_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DocOut:
    return _doc_out(db, _sdoc(db, ctx, doc_id))


@router.post("/docs", response_model=DocOut, status_code=status.HTTP_201_CREATED)
def create_doc(body: DocIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DocOut:
    ctx.require(POSTING_ROLES)
    doc = Document(
        organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id, doc_date=body.doc_date,
        doc_number=body.doc_number or _next_number(db, ctx.organization_id, body.kind, body.doc_date.year),
    )  # fmt: skip
    db.add(doc)
    db.flush()
    s = StockDoc(organization_id=ctx.organization_id, document_id=doc.id, kind=body.kind)
    db.add(s)
    db.flush()
    _apply(db, ctx, s, doc, body)
    write_audit(db, action="create", entity="stock_docs", entity_id=s.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _doc_out(db, s)


@router.put("/docs/{doc_id}", response_model=DocOut)
def update_doc(doc_id: uuid.UUID, body: DocIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DocOut:
    ctx.require(POSTING_ROLES)
    s = _sdoc(db, ctx, doc_id, lock=True)
    doc = db.get(Document, s.document_id)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Actul înregistrat nu se modifică: anulați întâi înregistrarea")
    if body.kind != s.kind:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tipul actului nu se schimbă")
    if body.doc_number:
        doc.doc_number = body.doc_number
    _apply(db, ctx, s, doc, body)
    write_audit(db, action="update", entity="stock_docs", entity_id=s.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _doc_out(db, s)


@router.delete("/docs/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    s = _sdoc(db, ctx, doc_id, lock=True)
    doc = db.get(Document, s.document_id)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Actul înregistrat nu se șterge: anulați întâi înregistrarea")
    doc.deletion_mark = True
    write_audit(db, action="delete", entity="stock_docs", entity_id=s.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()


@router.post("/docs/{doc_id}/preview", response_model=list[PreviewLine])
def preview_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[PreviewLine]:
    s = _sdoc(db, ctx, doc_id)
    try:
        return preview_out(db, service.build(db, load_config(db, ctx.organization_id), s, db.get(Document, s.document_id)))
    except PostingError as exc:
        raise http_error(exc) from exc


def register(db: Session, ctx: OrgContext, s: StockDoc) -> None:
    """Înregistrează actul (fără commit); reutilizat de corecțiile din „Verificări”."""
    doc = db.get(Document, s.document_id)
    generated = service.build(db, load_config(db, ctx.organization_id), s, doc, persist=True)
    post_document(
        db, organization_id=ctx.organization_id, document_id=doc.id, lines=[g.line for g in generated], user_id=ctx.user.id,
        rule_refs=sorted({f"{g.rule.id} ({g.rule.source_ref})" for g in generated}),
    )  # fmt: skip


@router.post("/docs/{doc_id}/post", response_model=DocOut)
def post_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DocOut:
    ctx.require(POSTING_ROLES)
    s = _sdoc(db, ctx, doc_id, lock=True)
    try:
        register(db, ctx, s)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from exc
    db.commit()
    return _doc_out(db, s)


@router.post("/docs/{doc_id}/unpost", response_model=DocOut)
def unpost_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DocOut:
    ctx.require(POSTING_ROLES)
    s = _sdoc(db, ctx, doc_id, lock=True)
    try:
        unpost_document(db, organization_id=ctx.organization_id, document_id=s.document_id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from exc
    db.commit()
    return _doc_out(db, s)


@router.get("/docs/{doc_id}/entries", response_model=list[PreviewLine])
def doc_entries(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[PreviewLine]:
    s = _sdoc(db, ctx, doc_id)
    code = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == ctx.organization_id))}
    return [
        PreviewLine(entry_date=e.entry_date, debit_account=code[e.debit_account_id], credit_account=code[e.credit_account_id], amount=e.amount,
                    grant_id=e.grant_id, budget_line_id=e.budget_line_id, activity_type=e.activity_type, rule_id=None, source_ref=None)
        for e in db.scalars(select(EntryLine).where(EntryLine.document_id == s.document_id, EntryLine.organization_id == ctx.organization_id).order_by(EntryLine.line_no))
    ]  # fmt: skip


# ───────────────────────── solduri și cifra de control ─────────────────────────


class BalanceOut(BaseModel):
    stock_item_id: uuid.UUID
    code: str
    name: str
    received: Decimal
    written_off: Decimal
    stock: Decimal
    deferred: Decimal


@router.get("/balances", response_model=list[BalanceOut])
def balances(
    on_date: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[BalanceOut]:
    """Stocul pe material (intrări − casări) și partea rămasă pe venituri anticipate (535)."""
    out = []
    for i in db.scalars(select(StockItem).where(StockItem.organization_id == ctx.organization_id).order_by(StockItem.code)):
        b = service.item_balance(db, ctx.organization_id, i.id, on_date)
        if any(b.values()):
            out.append(BalanceOut(stock_item_id=i.id, code=i.code, name=i.name, received=b["received"], written_off=b["written_off"], stock=b["stock"], deferred=b["deferred"]))  # fmt: skip
    return out


@router.get("/control-616-716")
def control(
    date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> dict:
    """Cifra de control: rulajul contului 616 = rulajul contului 716, cu detaliere pe proiect."""
    if date_to < date_from:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Sfârșitul perioadei este înaintea începutului")
    return service.control_616_716(db, load_config(db, ctx.organization_id), ctx.organization_id, date_from, date_to)
