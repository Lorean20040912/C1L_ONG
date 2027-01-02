"""API lotul L6: operațiuni manuale / șabloane / stornare / certificate, TVA fiscală, obiecte casate, anul."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.grants.models import Grant
from app.l6 import closing, service, vat
from app.l6.models import ManualOperation, OperationTemplate, VatInvoice, VatSettlement, WriteoffItem, YearCloseRun
from app.posting.engine import PostingError
from app.posting.router import http_error

router = APIRouter(prefix="/organizations/{organization_id}", tags=["operațiuni, TVA, închidere"])


def _run(db: Session, work):
    """Execută `work()` și confirmă; PostingError → rollback + 422, LookupError → 404."""
    try:
        result = work()
        db.commit()
        return result
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


def _audit(db: Session, ctx: OrgContext, action: str, entity: str, entity_id, new=None) -> None:
    write_audit(db, action=action, entity=entity, entity_id=entity_id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=new)  # fmt: skip


# ───────────── operațiuni manuale ─────────────

class LineIn(BaseModel):
    debit: str = Field(min_length=1)
    credit: str = Field(min_length=1)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    description: str | None = None
    grant_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None  # subdiviziunea / locul de cost (secția, comanda)


class OperationIn(BaseModel):
    kind: str = Field(default="manual", pattern="^(manual|vat|certificate)$")
    doc_date: date
    number: str | None = None
    note: str | None = None
    basis: str | None = None
    counterparty_id: uuid.UUID | None = None
    lines: list[LineIn] = Field(min_length=1)


class OperationOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    kind: str
    doc_date: date
    amount: Decimal
    status: str
    storno_of_id: uuid.UUID | None
    template_id: uuid.UUID | None
    counterparty_id: uuid.UUID | None
    basis: str | None
    note: str | None
    model_config = {"from_attributes": True}


def _specs(lines: list[LineIn]) -> list[service.LineSpec]:
    return [service.LineSpec(**ln.model_dump()) for ln in lines]


def _check_grants(db: Session, ctx: OrgContext, lines: list[LineIn]) -> None:
    for gid in {ln.grant_id for ln in lines if ln.grant_id}:
        if db.scalar(select(Grant.id).where(Grant.id == gid, Grant.organization_id == ctx.organization_id)) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Grantul nu aparține organizației")


@router.get("/manual-operations", response_model=list[OperationOut])
def list_operations(kind: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    query = select(ManualOperation).where(ManualOperation.organization_id == ctx.organization_id)
    if kind:
        query = query.where(ManualOperation.kind == kind)
    return list(db.scalars(query.order_by(ManualOperation.doc_date.desc(), ManualOperation.created_at.desc())))


@router.post("/manual-operations", response_model=OperationOut, status_code=201)
def create_operation(body: OperationIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _check_grants(db, ctx, body.lines)

    def work():
        op = service.create_operation(db, ctx.organization_id, ctx.user.id, kind=body.kind, doc_date=body.doc_date,
                                      specs=_specs(body.lines), number=body.number, note=body.note, basis=body.basis,
                                      counterparty_id=body.counterparty_id)  # fmt: skip
        _audit(db, ctx, "create", "manual_operations", op.id, {"kind": body.kind, "amount": str(op.amount)})
        return op

    return _run(db, work)


class EntryOut(BaseModel):
    line_no: int
    debit_account_id: uuid.UUID
    credit_account_id: uuid.UUID
    amount: Decimal
    description: str | None
    model_config = {"from_attributes": True}


@router.get("/manual-operations/{operation_id}/entries", response_model=list[EntryOut])
def operation_entries(operation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _run(db, lambda: service.operation_entries(db, ctx.organization_id, service.get_operation(db, ctx.organization_id, operation_id).document_id))


class StornoIn(BaseModel):
    doc_date: date | None = None
    note: str | None = None


@router.post("/manual-operations/{operation_id}/storno", response_model=OperationOut, status_code=201)
def storno(operation_id: uuid.UUID, body: StornoIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        op = service.storno_operation(db, ctx.organization_id, ctx.user.id, operation_id, body.doc_date, body.note)
        _audit(db, ctx, "storno", "manual_operations", op.id, {"of": str(operation_id)})
        return op

    return _run(db, work)


@router.post("/manual-operations/{operation_id}/cancel", response_model=OperationOut)
def cancel(operation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        op = service.cancel_operation(db, ctx.organization_id, ctx.user.id, operation_id)
        _audit(db, ctx, "cancel", "manual_operations", op.id)
        return op

    return _run(db, work)


# ───────────── șabloane ─────────────

class TemplateLine(BaseModel):
    debit: str
    credit: str
    amount: Decimal | None = Field(default=None, gt=0)
    description: str | None = None


class TemplateIn(BaseModel):
    name: str = Field(min_length=1)
    description: str | None = None
    lines: list[TemplateLine] = Field(min_length=1)
    is_active: bool = True


class TemplateOut(TemplateIn):
    id: uuid.UUID
    model_config = {"from_attributes": True}


def _template(db: Session, ctx: OrgContext, template_id: uuid.UUID) -> OperationTemplate:
    t = db.scalar(select(OperationTemplate).where(OperationTemplate.id == template_id, OperationTemplate.organization_id == ctx.organization_id))
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Șablonul nu a fost găsit")
    return t


@router.get("/operation-templates", response_model=list[TemplateOut])
def list_templates(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return list(db.scalars(select(OperationTemplate).where(OperationTemplate.organization_id == ctx.organization_id).order_by(OperationTemplate.name)))


def _save_template(db: Session, ctx: OrgContext, t: OperationTemplate, body: TemplateIn) -> OperationTemplate:
    t.name, t.description, t.is_active = body.name, body.description, body.is_active
    t.lines = [ln.model_dump(mode="json") for ln in body.lines]
    try:
        db.add(t)
        db.flush()
    except Exception:  # nume duplicat
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja un șablon cu acest nume") from None
    _audit(db, ctx, "save", "operation_templates", t.id, {"name": t.name})
    db.commit()
    return t


ONG_TEMPLATES = [  # docs/11-reguli-contabile-ong.md §2.5–2.7 (Indicații metodice NKO)
    ("ONG: restituirea mijloacelor neutilizate (MDL)", "Restituire către finanțator din contul curent în lei", [("537", "242")]),
    ("ONG: restituirea mijloacelor neutilizate (valută)", "Restituire către finanțator din contul în valută", [("537", "243")]),
    ("ONG: neutilizate rămase la dispoziția organizației (537)", "Cu acordul finanțatorului: finanțarea curentă → fond de autofinanțare", [("537", "341.3")]),
    ("ONG: neutilizate rămase la dispoziția organizației (425)", "Cu acordul finanțatorului: finanțarea pe termen lung → fond de autofinanțare", [("425", "341.3")]),
    ("ONG: dobândă pe soldul grantului", "Majorează finanțarea, nu e venit financiar", [("234.4", "537")]),
    ("ONG: curs nefavorabil la încasarea grantului", "Diferența dintre cursul recunoașterii și al încasării", [("537", "234.4")]),
    ("ONG: curs nefavorabil la plata datoriei", "Diferența de curs la achitarea datoriei legate de proiect", [("537", "521")]),
    ("ONG: curs favorabil la plata datoriei", "Formula inversă a diferenței nefavorabile", [("521", "537")]),
    ("ONG: decontare fond de active imobilizate", "Activ procurat din grant: 425 → fond 341.2", [("425", "341.2")]),
    ("ONG: amortizarea fondului de active imobilizate", "La calculul amortizării activului din grant", [("341.2", "124")]),
]


@router.post("/operation-templates/load-ong", response_model=list[TemplateOut])
def load_ong_templates(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Adaugă șabloanele standard ONG (mijloace neutilizate, dobânzi, diferențe de curs, fond de active) care lipsesc."""
    ctx.require(POSTING_ROLES)
    have = set(db.scalars(select(OperationTemplate.name).where(OperationTemplate.organization_id == ctx.organization_id)))
    for name, desc, lines in ONG_TEMPLATES:
        if name not in have:
            db.add(OperationTemplate(organization_id=ctx.organization_id, name=name, description=desc,
                                     lines=[{"debit": d, "credit": c, "amount": None, "description": name} for d, c in lines], is_active=True))
    _audit(db, ctx, "save", "operation_templates", ctx.organization_id, {"load": "ong"})
    db.commit()
    return list(db.scalars(select(OperationTemplate).where(OperationTemplate.organization_id == ctx.organization_id).order_by(OperationTemplate.name)))


@router.post("/operation-templates", response_model=TemplateOut, status_code=201)
def create_template(body: TemplateIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _save_template(db, ctx, OperationTemplate(organization_id=ctx.organization_id), body)


@router.put("/operation-templates/{template_id}", response_model=TemplateOut)
def update_template(template_id: uuid.UUID, body: TemplateIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _save_template(db, ctx, _template(db, ctx, template_id), body)


@router.delete("/operation-templates/{template_id}", status_code=204)
def delete_template(template_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    t = _template(db, ctx, template_id)
    if db.scalar(select(ManualOperation.id).where(ManualOperation.template_id == t.id).limit(1)):
        t.is_active = False  # folosit în operațiuni: se dezactivează
    else:
        db.delete(t)
    _audit(db, ctx, "delete", "operation_templates", template_id)
    db.commit()


class ApplyIn(BaseModel):
    doc_date: date
    amount: Decimal | None = Field(default=None, gt=0)
    number: str | None = None
    note: str | None = None


@router.post("/operation-templates/{template_id}/apply", response_model=OperationOut, status_code=201)
def apply_template(template_id: uuid.UUID, body: ApplyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    t = _template(db, ctx, template_id)

    def work():
        if not t.is_active:
            raise PostingError("Șablonul este dezactivat")
        op = service.create_operation(db, ctx.organization_id, ctx.user.id, kind="template", doc_date=body.doc_date,
                                      specs=service.template_specs(t, body.amount), number=body.number, note=body.note,
                                      template_id=t.id)  # fmt: skip
        _audit(db, ctx, "apply_template", "manual_operations", op.id, {"template": t.name})
        return op

    return _run(db, work)


# ───────────── TVA ─────────────

class VatInvoiceIn(BaseModel):
    direction: str
    kind: str = "regular"
    series: str | None = None
    number: str = Field(min_length=1)
    issue_date: date
    counterparty_id: uuid.UUID | None = None
    source_document_id: uuid.UUID | None = None
    base: Decimal = Field(gt=0, max_digits=15, decimal_places=2)  # la avans: suma cu TVA
    vat_rate: Decimal = Field(default=Decimal(0), ge=0, le=100)
    common_use: bool = False
    tax_period: date | None = None  # luna declarației TVA12 (prima zi); implicit luna datei eliberării
    note: str | None = None


class VatInvoiceOut(VatInvoiceIn):
    id: uuid.UUID
    document_id: uuid.UUID | None
    vat_amount: Decimal
    status: str
    model_config = {"from_attributes": True}


def _vat_invoice(db: Session, ctx: OrgContext, invoice_id: uuid.UUID) -> VatInvoice:
    i = db.scalar(select(VatInvoice).where(VatInvoice.id == invoice_id, VatInvoice.organization_id == ctx.organization_id))
    if i is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Factura fiscală nu a fost găsită")
    return i


@router.get("/vat/invoices", response_model=list[VatInvoiceOut])
def list_vat_invoices(direction: str | None = None, year: int | None = None, month: int | None = None,
                      ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):  # fmt: skip
    query = select(VatInvoice).where(VatInvoice.organization_id == ctx.organization_id)
    if direction:
        query = query.where(VatInvoice.direction == direction)
    if year and month:
        from app.month_close.depreciation import month_bounds

        start, end = month_bounds(year, month)
        query = query.where(vat.in_period(start, end))
    return list(db.scalars(query.order_by(VatInvoice.issue_date.desc())))


@router.post("/vat/invoices", response_model=VatInvoiceOut, status_code=201)
def create_vat_invoice(body: VatInvoiceIn, post: bool = False, accounting: bool = True,
                       ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):  # fmt: skip
    """Creează factura fiscală (ciornă); cu `post=true` o și înregistrează. `accounting=false` când TVA e deja
    în documentul sursă (factura primită / vânzarea) și se completează doar registrul."""
    ctx.require(POSTING_ROLES)

    def work():
        vat.validate(body.direction, body.kind)
        vat.vat_invoice_check(db, ctx.organization_id, body.counterparty_id)
        if body.source_document_id is not None:
            from app.documents.models import Document

            if db.scalar(select(Document.id).where(Document.id == body.source_document_id, Document.organization_id == ctx.organization_id)) is None:
                raise PostingError("Documentul sursă nu aparține organizației")
        data = body.model_dump()
        data["tax_period"] = vat.normalize_period(body.tax_period)
        inv = VatInvoice(organization_id=ctx.organization_id, created_by=ctx.user.id, **data)
        inv.vat_amount = vat.compute_vat(body.kind, body.base, body.vat_rate)
        db.add(inv)
        db.flush()
        if post:
            vat.post_invoice(db, ctx.organization_id, ctx.user.id, inv, accounting)
        _audit(db, ctx, "create", "vat_invoices", inv.id, {"number": inv.number, "vat": str(inv.vat_amount)})
        return inv

    return _run(db, work)


@router.post("/vat/invoices/{invoice_id}/post", response_model=VatInvoiceOut)
def post_vat_invoice(invoice_id: uuid.UUID, accounting: bool = True, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _run(db, lambda: vat.post_invoice(db, ctx.organization_id, ctx.user.id, _vat_invoice(db, ctx, invoice_id), accounting))


@router.post("/vat/invoices/{invoice_id}/cancel", response_model=VatInvoiceOut)
def cancel_vat_invoice(invoice_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _run(db, lambda: vat.cancel_invoice(db, ctx.organization_id, ctx.user.id, _vat_invoice(db, ctx, invoice_id)))


@router.get("/vat/settlement/{year}/{month}")
def vat_prepare(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Pregătirea raportării TVA: cifrele lunii + dacă reglementarea e închisă."""
    saved = db.scalar(select(VatSettlement).where(VatSettlement.organization_id == ctx.organization_id,
                      VatSettlement.year == year, VatSettlement.month == month))  # fmt: skip
    return {**(saved.snapshot if saved else vat.prepare(db, ctx.organization_id, year, month)), "closed": saved is not None}


@router.post("/vat/settlement/{year}/{month}/close")
def vat_close(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)

    def work():
        s = vat.close_settlement(db, ctx.organization_id, ctx.user.id, year, month)
        _audit(db, ctx, "vat_settlement", "vat_settlements", s.id, s.snapshot)
        return {**s.snapshot, "closed": True}

    return _run(db, work)


@router.post("/vat/settlement/{year}/{month}/reopen", status_code=204)
def vat_reopen(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    _run(db, lambda: vat.reopen_settlement(db, ctx.organization_id, ctx.user.id, year, month))


# ───────────── obiecte casate liniar ─────────────

class WriteoffIn(BaseModel):
    kind: str = Field(pattern="^(omvsd|tire|anm|deferred)$")
    name: str = Field(min_length=1)
    cost: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    start_date: date
    months: int = Field(gt=0, le=600)
    asset_account: str
    expense_account: str
    grant_id: uuid.UUID | None = None
    is_active: bool = True
    note: str | None = None


class WriteoffOut(WriteoffIn):
    id: uuid.UUID
    model_config = {"from_attributes": True}


def _save_writeoff(db: Session, ctx: OrgContext, item: WriteoffItem, body: WriteoffIn) -> WriteoffItem:
    for code in (body.asset_account, body.expense_account):
        service.account_by_code(db, ctx.organization_id, code)
    if body.grant_id and db.scalar(select(Grant.id).where(Grant.id == body.grant_id, Grant.organization_id == ctx.organization_id)) is None:
        raise PostingError("Grantul nu aparține organizației")
    for k, v in body.model_dump().items():
        setattr(item, k, v)
    db.add(item)
    db.flush()
    _audit(db, ctx, "save", "writeoff_items", item.id, {"name": item.name})
    return item


@router.get("/writeoff-items", response_model=list[WriteoffOut])
def list_writeoffs(kind: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    query = select(WriteoffItem).where(WriteoffItem.organization_id == ctx.organization_id)
    if kind:
        query = query.where(WriteoffItem.kind == kind)
    return list(db.scalars(query.order_by(WriteoffItem.kind, WriteoffItem.name)))


@router.post("/writeoff-items", response_model=WriteoffOut, status_code=201)
def create_writeoff(body: WriteoffIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _run(db, lambda: _save_writeoff(db, ctx, WriteoffItem(organization_id=ctx.organization_id), body))


@router.put("/writeoff-items/{item_id}", response_model=WriteoffOut)
def update_writeoff(item_id: uuid.UUID, body: WriteoffIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    item = db.scalar(select(WriteoffItem).where(WriteoffItem.id == item_id, WriteoffItem.organization_id == ctx.organization_id))
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obiectul nu a fost găsit")
    return _run(db, lambda: _save_writeoff(db, ctx, item, body))


@router.delete("/writeoff-items/{item_id}", status_code=204)
def delete_writeoff(item_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    item = db.scalar(select(WriteoffItem).where(WriteoffItem.id == item_id, WriteoffItem.organization_id == ctx.organization_id))
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obiectul nu a fost găsit")
    item.is_active = False  # casările deja înregistrate rămân; obiectul nu mai intră în luni noi
    _audit(db, ctx, "deactivate", "writeoff_items", item_id)
    db.commit()


# ───────────── închiderea anului ─────────────

class YearOut(BaseModel):
    year: int
    status: str | None
    result: dict | None
    errors: list[str] = []
    document_id: uuid.UUID | None = None


def _year_out(db: Session, ctx: OrgContext, year: int) -> YearOut:
    run = db.scalar(select(YearCloseRun).where(YearCloseRun.organization_id == ctx.organization_id, YearCloseRun.year == year))
    info, _, errors = closing.year_plan(db, ctx.organization_id, year)
    return YearOut(year=year, status=run.status if run else None, result=run.result if run and run.status == "done" else info,
                   errors=errors, document_id=run.document_id if run else None)  # fmt: skip


@router.get("/year-close/{year}", response_model=YearOut)
def year_preview(year: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _run(db, lambda: _year_out(db, ctx, year))


@router.post("/year-close/{year}/run", response_model=YearOut)
def year_run(year: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)

    def work():
        closing.year_run(db, ctx.organization_id, ctx.user.id, year)
        _audit(db, ctx, "year_close", "year_close_runs", None, {"year": year})
        return _year_out(db, ctx, year)

    return _run(db, work)


@router.post("/year-close/{year}/revert", response_model=YearOut)
def year_revert(year: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)

    def work():
        closing.year_revert(db, ctx.organization_id, ctx.user.id, year)
        _audit(db, ctx, "year_close_revert", "year_close_runs", None, {"year": year})
        return _year_out(db, ctx, year)

    return _run(db, work)
