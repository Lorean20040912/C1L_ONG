"""Documente bănești (bonuri valorice, timbre, abonamente) și registratoare fiscale (rapoarte Z)."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.bank.models import BankAccount
from app.cashfin.models import FiscalRegister, FiscalReport, MoneyDocMovement, MoneyDocType
from app.catalogs.models import Account
from app.core.db import get_db
from app.core.enums import DocumentType
from app.documents.models import Document
from app.grants.models import Grant
from app.payroll.models import Person
from app.posting.engine import LineInput, PostingError, post_document, unpost_document
from app.posting.router import http_error

router = APIRouter(prefix="/organizations/{organization_id}/cashfin", tags=["documente bănești și registratoare fiscale"])
ZERO = Decimal(0)


def _bad(msg: str, code: int = status.HTTP_422_UNPROCESSABLE_ENTITY) -> HTTPException:
    return HTTPException(code, msg)


def _own(db: Session, model, org: uuid.UUID, obj_id, label: str):
    if obj_id is None:
        return None
    obj = db.get(model, obj_id)
    if obj is None or getattr(obj, "organization_id", org) != org:
        raise _bad(f"{label} nu aparține organizației")
    return obj


# ───────────────────────── nomenclatura documentelor bănești ─────────────────────────


class TypeIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    unit_value: Decimal = Field(default=Decimal(0), ge=0, max_digits=15, decimal_places=2)
    account_id: uuid.UUID | None = None
    is_active: bool = True


class TypeOut(TypeIn):
    id: uuid.UUID
    quantity: int = 0  # stocul curent (din mișcările înregistrate)
    amount: Decimal = ZERO


def _stock(db: Session, org: uuid.UUID, type_id: uuid.UUID) -> tuple[int, Decimal]:
    rows = db.execute(
        select(MoneyDocMovement.movement, func.coalesce(func.sum(MoneyDocMovement.quantity), 0),
               func.coalesce(func.sum(MoneyDocMovement.quantity * MoneyDocMovement.unit_value), 0))
        .join(Document, Document.id == MoneyDocMovement.document_id)
        .where(MoneyDocMovement.organization_id == org, MoneyDocMovement.type_id == type_id,
               Document.deletion_mark.is_not(True)).group_by(MoneyDocMovement.movement)).all()
    qty, amt = 0, ZERO
    for mv, q, a in rows:
        sign = 1 if mv == "in" else -1
        qty += sign * int(q)
        amt += sign * Decimal(a)
    return qty, amt


def _type_out(db: Session, org: uuid.UUID, t: MoneyDocType) -> TypeOut:
    qty, amt = _stock(db, org, t.id)
    return TypeOut(id=t.id, name=t.name, unit_value=t.unit_value, account_id=t.account_id, is_active=t.is_active,
                   quantity=qty, amount=amt)


@router.get("/money-doc-types", response_model=list[TypeOut])
def list_types(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[TypeOut]:
    rows = db.scalars(select(MoneyDocType).where(MoneyDocType.organization_id == ctx.organization_id)
                      .order_by(MoneyDocType.name)).all()
    return [_type_out(db, ctx.organization_id, t) for t in rows]


@router.post("/money-doc-types", response_model=TypeOut, status_code=status.HTTP_201_CREATED)
def create_type(body: TypeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> TypeOut:
    ctx.require(POSTING_ROLES)
    _own(db, Account, ctx.organization_id, body.account_id, "Contul")
    if db.scalar(select(MoneyDocType.id).where(MoneyDocType.organization_id == ctx.organization_id,
                                                MoneyDocType.name == body.name)):
        raise _bad("Un document bănesc cu această denumire există deja")
    t = MoneyDocType(organization_id=ctx.organization_id, **body.model_dump())
    db.add(t)
    db.commit()
    return _type_out(db, ctx.organization_id, t)


@router.put("/money-doc-types/{type_id}", response_model=TypeOut)
def update_type(type_id: uuid.UUID, body: TypeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    t = _own(db, MoneyDocType, ctx.organization_id, type_id, "Documentul bănesc")
    _own(db, Account, ctx.organization_id, body.account_id, "Contul")
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    db.commit()
    return _type_out(db, ctx.organization_id, t)


# ───────────────────────── intrarea / eliberarea documentelor bănești ─────────────────────────


class MovementIn(BaseModel):
    type_id: uuid.UUID
    movement: str  # in / out
    doc_date: date
    doc_number: str | None = None
    quantity: int = Field(gt=0, le=10_000_000)
    unit_value: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    series: str | None = Field(default=None, max_length=100)
    person_id: uuid.UUID | None = None
    counter_account_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=300)


class MovementOut(BaseModel):
    document_id: uuid.UUID
    type_id: uuid.UUID
    type_name: str
    movement: str
    doc_number: str | None
    doc_date: date | None
    quantity: int
    unit_value: Decimal
    amount: Decimal
    series: str | None
    person_id: uuid.UUID | None
    person_name: str | None
    counter_account_id: uuid.UUID | None
    grant_id: uuid.UUID | None
    note: str | None
    is_posted: bool | None


def _mv_out(db: Session, d: Document, m: MoneyDocMovement) -> MovementOut:
    t = db.get(MoneyDocType, m.type_id)
    person = db.get(Person, m.person_id) if m.person_id else None
    return MovementOut(document_id=d.id, type_id=m.type_id, type_name=t.name if t else "?", movement=m.movement,
                       doc_number=d.doc_number, doc_date=d.doc_date, quantity=m.quantity, unit_value=m.unit_value,
                       amount=m.unit_value * m.quantity, series=m.series, person_id=m.person_id,
                       person_name=person.full_name if person else None, counter_account_id=m.counter_account_id,
                       grant_id=m.grant_id, note=m.note, is_posted=d.is_posted)


def _next_no(db: Session, org: uuid.UUID, prefix: str, year: int) -> str:
    n = db.scalar(select(func.count()).select_from(Document).where(
        Document.organization_id == org, Document.doc_number.like(f"{prefix}-{year}-%"))) or 0
    return f"{prefix}-{year}-{n + 1:05d}"


def _apply_mv(db: Session, ctx: OrgContext, d: Document, m: MoneyDocMovement, body: MovementIn) -> None:
    org = ctx.organization_id
    if body.movement not in ("in", "out"):
        raise _bad("Mișcarea trebuie să fie intrare (in) sau eliberare (out)")
    t = _own(db, MoneyDocType, org, body.type_id, "Documentul bănesc")
    _own(db, Person, org, body.person_id, "Persoana")
    _own(db, Account, org, body.counter_account_id, "Contul")
    _own(db, Grant, org, body.grant_id, "Grantul")
    if body.movement == "out" and body.person_id is None:
        raise _bad("La eliberare indicați persoana care primește documentele bănești")
    unit = body.unit_value if body.unit_value is not None else t.unit_value
    d.doc_date = body.doc_date
    d.doc_number = (body.doc_number or "").strip() or d.doc_number or _next_no(
        db, org, "DB-I" if body.movement == "in" else "DB-E", body.doc_date.year)
    d.total_amount = unit * body.quantity
    d.currency = "MDL"
    m.organization_id = org
    m.type_id, m.movement, m.quantity, m.unit_value = body.type_id, body.movement, body.quantity, unit
    m.series, m.person_id, m.counter_account_id, m.grant_id, m.note = (
        body.series, body.person_id, body.counter_account_id, body.grant_id, body.note)


@router.get("/money-doc-movements", response_model=list[MovementOut])
def list_movements(type_id: uuid.UUID | None = None, date_from: date | None = None, date_to: date | None = None,
                   ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[MovementOut]:
    """Registrul documentelor bănești: intrări și eliberări, cu filtre."""
    q = (select(Document, MoneyDocMovement).join(MoneyDocMovement, MoneyDocMovement.document_id == Document.id)
         .where(Document.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True)))
    if type_id:
        q = q.where(MoneyDocMovement.type_id == type_id)
    if date_from:
        q = q.where(Document.doc_date >= date_from)
    if date_to:
        q = q.where(Document.doc_date <= date_to)
    return [_mv_out(db, d, m) for d, m in db.execute(q.order_by(Document.doc_date, Document.doc_number).limit(1000))]


@router.post("/money-doc-movements", response_model=MovementOut, status_code=status.HTTP_201_CREATED)
def create_movement(body: MovementIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> MovementOut:
    ctx.require(POSTING_ROLES)
    d = Document(organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id)
    m = MoneyDocMovement()
    _apply_mv(db, ctx, d, m, body)
    if body.movement == "out":
        qty, _ = _stock(db, ctx.organization_id, body.type_id)
        if qty < body.quantity:
            raise _bad(f"Stoc insuficient de documente bănești: disponibil {qty}")
    db.add(d)
    db.flush()
    m.document_id = d.id
    db.add(m)
    db.commit()
    return _mv_out(db, d, m)


def _get_mv(db: Session, ctx: OrgContext, document_id: uuid.UUID) -> tuple[Document, MoneyDocMovement]:
    row = db.execute(select(Document, MoneyDocMovement).join(MoneyDocMovement, MoneyDocMovement.document_id == Document.id)
                     .where(Document.id == document_id, Document.organization_id == ctx.organization_id)).first()
    if row is None:
        raise _bad("Documentul nu a fost găsit", 404)
    return row[0], row[1]


@router.put("/money-doc-movements/{document_id}", response_model=MovementOut)
def update_movement(document_id: uuid.UUID, body: MovementIn, ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)) -> MovementOut:
    ctx.require(POSTING_ROLES)
    d, m = _get_mv(db, ctx, document_id)
    if d.is_posted:
        raise _bad("Documentul e înregistrat: anulați înregistrarea înainte de modificare")
    _apply_mv(db, ctx, d, m, body)
    db.commit()
    return _mv_out(db, d, m)


@router.delete("/money-doc-movements/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_movement(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    d, m = _get_mv(db, ctx, document_id)
    if d.is_posted:
        raise _bad("Documentul e înregistrat: anulați înregistrarea înainte de ștergere")
    db.delete(m)
    d.deletion_mark = True
    db.commit()


@router.post("/money-doc-movements/{document_id}/post", response_model=MovementOut)
def post_movement(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Contabilizează dacă tipul are cont de evidență și s-a ales contul corespondent; altfel doar evidență cantitativă."""
    ctx.require(POSTING_ROLES)
    d, m = _get_mv(db, ctx, document_id)
    t = db.get(MoneyDocType, m.type_id)
    if t.account_id is None or m.counter_account_id is None:
        raise _bad("Alegeți contul de evidență al documentului bănesc și contul corespondent pentru a-l contabiliza")
    amount = m.unit_value * m.quantity
    if amount <= 0:
        raise _bad("Valoarea documentelor bănești e zero: nu există ce contabiliza")
    if m.movement == "out":
        qty, _ = _stock(db, ctx.organization_id, m.type_id)
        if not d.is_posted and qty < 0:
            raise _bad("Stoc insuficient de documente bănești")
        debit, credit = m.counter_account_id, t.account_id
    else:
        debit, credit = t.account_id, m.counter_account_id
    try:
        post_document(db, organization_id=ctx.organization_id, document_id=d.id, user_id=ctx.user.id,
                      lines=[LineInput(debit_account_id=debit, credit_account_id=credit, amount=amount,
                                       entry_date=d.doc_date, grant_id=m.grant_id,
                                       description=f"{t.name}: {'intrare' if m.movement == 'in' else 'eliberare'}")])
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return _mv_out(db, d, m)


@router.post("/money-doc-movements/{document_id}/unpost", status_code=status.HTTP_204_NO_CONTENT)
def unpost_movement(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    _get_mv(db, ctx, document_id)
    try:
        unpost_document(db, organization_id=ctx.organization_id, document_id=document_id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()


# ───────────────────────── registratoare fiscale ─────────────────────────


class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    serial_no: str = Field(min_length=1, max_length=100)
    location: str | None = Field(default=None, max_length=200)
    revenue_account_id: uuid.UUID | None = None
    bank_account_id: uuid.UUID | None = None
    is_active: bool = True


class RegisterOut(RegisterIn):
    id: uuid.UUID


@router.get("/fiscal-registers", response_model=list[RegisterOut])
def list_registers(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    rows = db.scalars(select(FiscalRegister).where(FiscalRegister.organization_id == ctx.organization_id)
                      .order_by(FiscalRegister.name)).all()
    return [RegisterOut(id=r.id, name=r.name, serial_no=r.serial_no, location=r.location,
                        revenue_account_id=r.revenue_account_id, bank_account_id=r.bank_account_id,
                        is_active=r.is_active) for r in rows]


def _reg_check(db: Session, org: uuid.UUID, body: RegisterIn) -> None:
    _own(db, Account, org, body.revenue_account_id, "Contul")
    _own(db, BankAccount, org, body.bank_account_id, "Contul bancar")


@router.post("/fiscal-registers", response_model=RegisterOut, status_code=status.HTTP_201_CREATED)
def create_register(body: RegisterIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _reg_check(db, ctx.organization_id, body)
    if db.scalar(select(FiscalRegister.id).where(FiscalRegister.organization_id == ctx.organization_id,
                                                  FiscalRegister.serial_no == body.serial_no)):
        raise _bad("Un registrator cu acest număr de serie există deja")
    r = FiscalRegister(organization_id=ctx.organization_id, **body.model_dump())
    db.add(r)
    db.commit()
    return RegisterOut(id=r.id, **body.model_dump())


@router.put("/fiscal-registers/{register_id}", response_model=RegisterOut)
def update_register(register_id: uuid.UUID, body: RegisterIn, ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _reg_check(db, ctx.organization_id, body)
    r = _own(db, FiscalRegister, ctx.organization_id, register_id, "Registratorul fiscal")
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    db.commit()
    return RegisterOut(id=r.id, **body.model_dump())


class ZIn(BaseModel):
    register_id: uuid.UUID
    report_date: date
    report_no: str | None = Field(default=None, max_length=50)
    cash_amount: Decimal = Field(default=ZERO, ge=0, max_digits=15, decimal_places=2)
    card_amount: Decimal = Field(default=ZERO, ge=0, max_digits=15, decimal_places=2)
    revenue_account_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=300)


class ZOut(ZIn):
    document_id: uuid.UUID
    register_name: str
    total: Decimal
    is_posted: bool | None


def _z_out(db: Session, d: Document, z: FiscalReport) -> ZOut:
    reg = db.get(FiscalRegister, z.register_id)
    return ZOut(document_id=d.id, register_id=z.register_id, register_name=reg.name if reg else "?",
                report_date=z.report_date, report_no=z.report_no, cash_amount=z.cash_amount, card_amount=z.card_amount,
                revenue_account_id=z.revenue_account_id, grant_id=z.grant_id, note=z.note,
                total=z.cash_amount + z.card_amount, is_posted=d.is_posted)


def _apply_z(db: Session, ctx: OrgContext, d: Document, z: FiscalReport, body: ZIn) -> None:
    org = ctx.organization_id
    reg = _own(db, FiscalRegister, org, body.register_id, "Registratorul fiscal")
    _own(db, Account, org, body.revenue_account_id, "Contul")
    _own(db, Grant, org, body.grant_id, "Grantul")
    if body.cash_amount + body.card_amount <= 0:
        raise _bad("Raportul Z trebuie să aibă o sumă pozitivă")
    d.doc_date = body.report_date
    d.doc_number = (body.report_no or "").strip() or d.doc_number or _next_no(db, org, "Z", body.report_date.year)
    d.total_amount = body.cash_amount + body.card_amount
    d.currency = "MDL"
    z.organization_id = org
    z.register_id, z.report_date, z.report_no = body.register_id, body.report_date, body.report_no
    z.cash_amount, z.card_amount, z.grant_id, z.note = body.cash_amount, body.card_amount, body.grant_id, body.note
    z.revenue_account_id = body.revenue_account_id or reg.revenue_account_id


@router.get("/fiscal-reports", response_model=list[ZOut])
def list_z(register_id: uuid.UUID | None = None, date_from: date | None = None, date_to: date | None = None,
           ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[ZOut]:
    q = (select(Document, FiscalReport).join(FiscalReport, FiscalReport.document_id == Document.id)
         .where(Document.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True)))
    if register_id:
        q = q.where(FiscalReport.register_id == register_id)
    if date_from:
        q = q.where(FiscalReport.report_date >= date_from)
    if date_to:
        q = q.where(FiscalReport.report_date <= date_to)
    return [_z_out(db, d, z) for d, z in db.execute(q.order_by(FiscalReport.report_date.desc()).limit(500))]


@router.post("/fiscal-reports", response_model=ZOut, status_code=status.HTTP_201_CREATED)
def create_z(body: ZIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ZOut:
    ctx.require(POSTING_ROLES)
    d = Document(organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id)
    z = FiscalReport()
    _apply_z(db, ctx, d, z, body)
    db.add(d)
    db.flush()
    z.document_id = d.id
    db.add(z)
    db.commit()
    return _z_out(db, d, z)


def _get_z(db: Session, ctx: OrgContext, document_id: uuid.UUID) -> tuple[Document, FiscalReport]:
    row = db.execute(select(Document, FiscalReport).join(FiscalReport, FiscalReport.document_id == Document.id)
                     .where(Document.id == document_id, Document.organization_id == ctx.organization_id)).first()
    if row is None:
        raise _bad("Raportul Z nu a fost găsit", 404)
    return row[0], row[1]


@router.put("/fiscal-reports/{document_id}", response_model=ZOut)
def update_z(document_id: uuid.UUID, body: ZIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    d, z = _get_z(db, ctx, document_id)
    if d.is_posted:
        raise _bad("Raportul Z e înregistrat: anulați înregistrarea înainte de modificare")
    _apply_z(db, ctx, d, z, body)
    db.commit()
    return _z_out(db, d, z)


@router.delete("/fiscal-reports/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_z(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    d, z = _get_z(db, ctx, document_id)
    if d.is_posted:
        raise _bad("Raportul Z e înregistrat: anulați înregistrarea înainte de ștergere")
    db.delete(z)
    d.deletion_mark = True
    db.commit()


@router.post("/fiscal-reports/{document_id}/post", response_model=ZOut)
def post_z(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ZOut:
    """Dt 241 (numerar) și Dt cont bancar (card) / Kt contul veniturilor ales."""
    ctx.require(POSTING_ROLES)
    d, z = _get_z(db, ctx, document_id)
    reg = db.get(FiscalRegister, z.register_id)
    if z.revenue_account_id is None:
        raise _bad("Alegeți contul veniturilor (pe raport sau pe registratorul fiscal)")
    lines = []
    if z.cash_amount > 0:
        cash = db.scalar(select(Account.id).where(Account.organization_id == ctx.organization_id, Account.code == "241"))
        if cash is None:
            raise _bad("Contul 241 lipsește din planul de conturi")
        lines.append(LineInput(debit_account_id=cash, credit_account_id=z.revenue_account_id, amount=z.cash_amount,
                               entry_date=z.report_date, grant_id=z.grant_id,
                               description=f"Raport Z {z.report_no or ''} — numerar"))
    if z.card_amount > 0:
        bank = db.get(BankAccount, reg.bank_account_id) if reg and reg.bank_account_id else None
        if bank is None or bank.account_id is None:
            raise _bad("Pentru plățile cu cardul alegeți contul bancar pe registratorul fiscal")
        lines.append(LineInput(debit_account_id=bank.account_id, credit_account_id=z.revenue_account_id,
                               amount=z.card_amount, entry_date=z.report_date, grant_id=z.grant_id,
                               description=f"Raport Z {z.report_no or ''} — card"))
    try:
        post_document(db, organization_id=ctx.organization_id, document_id=d.id, user_id=ctx.user.id, lines=lines)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return _z_out(db, d, z)


@router.post("/fiscal-reports/{document_id}/unpost", status_code=status.HTTP_204_NO_CONTENT)
def unpost_z(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    _get_z(db, ctx, document_id)
    try:
        unpost_document(db, organization_id=ctx.organization_id, document_id=document_id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
