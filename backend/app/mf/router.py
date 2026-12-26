"""Mijloace fixe și ANM (capitolul 8 din ghidul 1C): documente, fișe, inventariere, tipărituri."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.fixed_assets.models import FixedAsset
from app.mf import printing, service
from app.mf.models import FaDocument, FaDocumentLine
from app.month_close.depreciation import accumulated
from app.posting.engine import PostingError
from app.posting.router import http_error

router = APIRouter(prefix="/organizations/{organization_id}/mf", tags=["mijloace fixe și ANM"])


def _commit(db: Session, ctx: OrgContext, entity: str, work, action: str = "create"):
    try:
        result = work()
        write_audit(db, action=action, entity=entity, entity_id=getattr(result, "id", None),
                    organization_id=ctx.organization_id, user_id=ctx.user.id, old_values=None,
                    new_values={"kind": getattr(result, "kind", None), "number": getattr(result, "number", None)})  # fmt: skip
        db.commit()
        return result
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None


class DocumentOut(BaseModel):
    id: uuid.UUID
    kind: str
    kind_label: str
    number: str
    doc_date: date
    status: str
    fixed_asset_id: uuid.UUID | None
    inventory_no: str | None = None
    asset_name: str | None = None
    amount: Decimal | None
    credit_account: str | None
    note: str | None
    payload: dict | None


def _doc_out(db: Session, d: FaDocument) -> DocumentOut:
    asset = db.get(FixedAsset, d.fixed_asset_id) if d.fixed_asset_id else None
    return DocumentOut(
        id=d.id, kind=d.kind, kind_label=service.KINDS.get(d.kind, d.kind), number=d.number, doc_date=d.doc_date,
        status=d.status, fixed_asset_id=d.fixed_asset_id, inventory_no=asset.inventory_no if asset else None,
        asset_name=asset.name if asset else None, amount=d.amount, credit_account=d.credit_account, note=d.note,
        payload=d.payload,
    )  # fmt: skip


def _own_doc(db: Session, ctx: OrgContext, doc_id: uuid.UUID) -> FaDocument:
    doc = db.scalar(select(FaDocument).where(FaDocument.id == doc_id, FaDocument.organization_id == ctx.organization_id))
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu a fost găsit")
    return doc


# ───────────── fișe ─────────────


class AssetOut(BaseModel):
    id: uuid.UUID
    inventory_no: str
    name: str
    asset_kind: str | None
    asset_stage: str | None
    status: str | None
    initial_cost: Decimal
    accumulated: Decimal
    book_value: Decimal
    department_id: uuid.UUID | None
    responsible_person_id: uuid.UUID | None
    location: str | None
    commissioning_date: date | None
    depreciation_method: str | None
    depreciation_rate: Decimal | None
    useful_life_months: int | None
    fund_managed: bool | None
    acceleration_factor: Decimal | None = None


def _asset_out(a: FixedAsset, acc: Decimal) -> AssetOut:
    return AssetOut(
        id=a.id, inventory_no=a.inventory_no, name=a.name, asset_kind=a.asset_kind, asset_stage=a.asset_stage,
        status=a.status, initial_cost=a.initial_cost, accumulated=acc, book_value=a.initial_cost - acc,
        department_id=a.department_id, responsible_person_id=a.responsible_person_id, location=a.location,
        commissioning_date=a.commissioning_date, depreciation_method=a.depreciation_method,
        depreciation_rate=a.depreciation_rate, useful_life_months=a.useful_life_months, fund_managed=a.fund_managed,
        acceleration_factor=a.acceleration_factor,
    )  # fmt: skip


@router.get("/assets", response_model=list[AssetOut])
def list_assets(kind: str | None = None, asset_status: str | None = Query(default=None, alias="status"),
                ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):  # fmt: skip
    q = select(FixedAsset).where(FixedAsset.organization_id == ctx.organization_id).order_by(FixedAsset.inventory_no)
    if kind:
        q = q.where(FixedAsset.asset_kind == kind)
    if asset_status:
        q = q.where(FixedAsset.status == asset_status)
    assets = db.scalars(q).all()
    acc = accumulated(db, ctx.organization_id, [a.id for a in assets])
    return [_asset_out(a, acc.get(a.id, Decimal(0))) for a in assets]


def _asset(db: Session, ctx: OrgContext, asset_id: uuid.UUID) -> FixedAsset:
    a = db.scalar(select(FixedAsset).where(FixedAsset.id == asset_id, FixedAsset.organization_id == ctx.organization_id))
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fișa nu a fost găsită")
    return a


class AssetDetailOut(AssetOut):
    documents: list[DocumentOut]


@router.get("/assets/{asset_id}", response_model=AssetDetailOut)
def get_asset(asset_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    a = _asset(db, ctx, asset_id)
    acc = accumulated(db, ctx.organization_id, [a.id]).get(a.id, Decimal(0))
    docs = db.scalars(select(FaDocument).where(FaDocument.fixed_asset_id == a.id).order_by(FaDocument.doc_date, FaDocument.created_at)).all()
    return AssetDetailOut(**_asset_out(a, acc).model_dump(), documents=[_doc_out(db, d) for d in docs])


@router.get("/assets/{asset_id}/print", response_class=HTMLResponse)
def print_asset_card(asset_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return HTMLResponse(printing.asset_card(db, ctx.organization_id, _asset(db, ctx, asset_id)))


class CardIn(BaseModel):
    name: str | None = None
    asset_code: str | None = None
    asset_group: str | None = None
    location: str | None = None
    serial_no: str | None = None
    manufacture_year: int | None = None
    supplier_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    responsible_person_id: uuid.UUID | None = None


@router.patch("/assets/{asset_id}/card", response_model=AssetOut)
def update_card(asset_id: uuid.UUID, body: CardIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Datele descriptive ale fișei (fără valori contabile); mutarea între subdiviziuni se face prin document."""
    ctx.require(POSTING_ROLES)
    a = _asset(db, ctx, asset_id)
    values = body.model_dump(exclude_unset=True)
    for moved in ("department_id", "responsible_person_id"):
        if moved in values and values[moved] != getattr(a, moved):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Subdiviziunea / responsabilul se schimbă prin documentul „Mișcare MF”")
    try:
        service.validate_card(db, ctx.organization_id, values)
    except PostingError as exc:
        raise http_error(exc) from None
    for k, v in values.items():
        if k == "name" and not v:
            continue
        setattr(a, k, v)
    db.commit()
    return _asset_out(a, accumulated(db, ctx.organization_id, [a.id]).get(a.id, Decimal(0)))


# ───────────── documente ─────────────


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(kind: str | None = None, asset_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context),
                   db: Session = Depends(get_db)):  # fmt: skip
    q = select(FaDocument).where(FaDocument.organization_id == ctx.organization_id).order_by(FaDocument.doc_date.desc(), FaDocument.number.desc())
    if kind:
        q = q.where(FaDocument.kind == kind)
    if asset_id:
        q = q.where(FaDocument.fixed_asset_id == asset_id)
    return [_doc_out(db, d) for d in db.scalars(q.limit(500)).all()]


@router.get("/documents/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _doc_out(db, _own_doc(db, ctx, doc_id))


@router.get("/documents/{doc_id}/print", response_class=HTMLResponse)
def print_document(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Act de dare în exploatare / act de casare / fișa de inventariere (HTML pentru tipar)."""
    doc = _own_doc(db, ctx, doc_id)
    if doc.kind in ("acceptance", "anm_acceptance"):
        return HTMLResponse(printing.commissioning_act(db, ctx.organization_id, doc))
    if doc.kind in ("writeoff", "anm_writeoff"):
        return HTMLResponse(printing.writeoff_act(db, ctx.organization_id, doc))
    if doc.kind == "inventory":
        return HTMLResponse(printing.inventory_sheet(db, ctx.organization_id, doc))
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Pentru acest document nu există formular tipărit")


@router.post("/documents/{doc_id}/cancel", response_model=DocumentOut)
def cancel_document(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _own_doc(db, ctx, doc_id)
    doc = _commit(db, ctx, "l4_documents", lambda: service.cancel(db, ctx.organization_id, ctx.user.id, doc_id), "update")
    return _doc_out(db, doc)


class ReceiptIn(BaseModel):
    kind: str = Field(pattern="^(receipt|equipment_receipt|construction_receipt|anm_receipt)$")
    doc_date: date
    name: str = Field(min_length=1)
    cost: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    card: dict = Field(default_factory=dict)
    credit_account: str | None = None
    inventory_no: str | None = None
    target_asset_id: uuid.UUID | None = None
    below_threshold_ok: bool = False
    note: str | None = None


def _card(card: dict) -> dict:
    """Valorile numerice și identificatorii din JSON → tipurile serviciului."""
    out = dict(card)
    for k in ("depreciation_rate", "residual_value", "total_output", "acceleration_factor"):
        if out.get(k) not in (None, ""):
            out[k] = Decimal(str(out[k]))
    for k in ("department_id", "responsible_person_id", "supplier_id", "grant_id", "funder_id"):
        if out.get(k):
            out[k] = uuid.UUID(str(out[k]))
    if out.get("acquired_date"):
        out["acquired_date"] = date.fromisoformat(out["acquired_date"])
    return out


@router.post("/receipts", response_model=DocumentOut, status_code=201)
def receipt(body: ReceiptIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    args = body.model_dump()
    try:
        args["card"] = _card(args["card"])
    except (ValueError, ArithmeticError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Datele fișei nu sunt valide") from None
    doc = _commit(db, ctx, "l4_documents", lambda: service.create_receipt(db, ctx.organization_id, ctx.user.id, **args))
    return _doc_out(db, doc)


class InstallTransferIn(BaseModel):
    equipment_id: uuid.UUID
    construction_id: uuid.UUID
    doc_date: date
    note: str | None = None


@router.post("/install-transfers", response_model=DocumentOut, status_code=201)
def install_transfer(body: InstallTransferIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _commit(db, ctx, "l4_documents", lambda: service.transfer_for_installation(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    return _doc_out(db, doc)


class AcceptanceIn(BaseModel):
    asset_id: uuid.UUID
    act_date: date
    card: dict = Field(default_factory=dict)
    funder_id: uuid.UUID | None = None
    source_account: str | None = Field(default=None, pattern="^(537|425)$")
    below_threshold_ok: bool = False
    note: str | None = None


@router.post("/acceptances", response_model=DocumentOut, status_code=201)
def acceptance(body: AcceptanceIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    args = body.model_dump()
    try:
        args["card"] = _card(args["card"])
    except (ValueError, ArithmeticError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Datele fișei nu sunt valide") from None
    doc = _commit(db, ctx, "l4_documents", lambda: service.accept_for_accounting(db, ctx.organization_id, ctx.user.id, **args))
    return _doc_out(db, doc)


class MovementIn(BaseModel):
    asset_id: uuid.UUID
    doc_date: date
    department_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None
    location: str | None = None
    note: str | None = None


@router.post("/movements", response_model=DocumentOut, status_code=201)
def movement(body: MovementIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    asset = _asset(db, ctx, body.asset_id)
    kind = "anm_transfer" if asset.asset_kind == "anm" else "movement"
    doc = _commit(db, ctx, "l4_documents", lambda: service.move_asset(db, ctx.organization_id, ctx.user.id, kind=kind, **body.model_dump()))
    return _doc_out(db, doc)


class ModernizationIn(BaseModel):
    asset_id: uuid.UUID
    doc_date: date
    amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    source_asset_id: uuid.UUID | None = None
    credit_account: str | None = None
    extend_life_months: int = Field(default=0, ge=0, le=1200)
    funder_id: uuid.UUID | None = None
    source_account: str | None = Field(default=None, pattern="^(537|425)$")
    note: str | None = None


@router.post("/modernizations", response_model=DocumentOut, status_code=201)
def modernization(body: ModernizationIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _commit(db, ctx, "l4_documents", lambda: service.modernize(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    return _doc_out(db, doc)


class WriteoffIn(BaseModel):
    asset_id: uuid.UUID
    doc_date: date
    reason: str = "wear"
    reason_text: str | None = None
    loss_account: str | None = None
    sale_amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    receivable_account: str | None = None
    income_account: str | None = None
    commission: str | None = None
    note: str | None = None


@router.post("/writeoffs", response_model=DocumentOut, status_code=201)
def writeoff(body: WriteoffIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _commit(db, ctx, "l4_documents", lambda: service.writeoff(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    return _doc_out(db, doc)


class DepreciationParamsIn(BaseModel):
    asset_id: uuid.UUID
    doc_date: date
    depreciation_method: str | None = None
    depreciation_rate: Decimal | None = Field(default=None, gt=0, le=100)
    useful_life_months: int | None = Field(default=None, gt=0, le=1200)
    residual_value: Decimal | None = Field(default=None, ge=0)
    total_output: Decimal | None = Field(default=None, gt=0)
    output_unit: str | None = None
    acceleration_factor: Decimal | None = Field(default=None, gt=0, le=10)
    note: str | None = None


@router.post("/depreciation-params", response_model=DocumentOut, status_code=201)
def depreciation_params(body: DepreciationParamsIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    data = body.model_dump()
    asset_id, doc_date, note = data.pop("asset_id"), data.pop("doc_date"), data.pop("note")
    doc = _commit(db, ctx, "l4_documents", lambda: service.set_depreciation_params(
        db, ctx.organization_id, ctx.user.id, asset_id=asset_id, doc_date=doc_date, params=data, note=note))  # fmt: skip
    return _doc_out(db, doc)


class OutputIn(BaseModel):
    asset_id: uuid.UUID
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    quantity: Decimal = Field(ge=0)


@router.put("/output", status_code=204)
def set_output(body: OutputIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    try:
        service.set_output(db, ctx.organization_id, **body.model_dump())
        db.commit()
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None


# ───────────── inventariere ─────────────


class InventoryIn(BaseModel):
    doc_date: date
    asset_kind: str = Field(default="mf", pattern="^(mf|anm)$")
    department_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None
    commission: str | None = None
    note: str | None = None


class LineOut(BaseModel):
    id: uuid.UUID
    position: int
    fixed_asset_id: uuid.UUID | None
    description: str
    book_cost: Decimal | None
    book_accumulated: Decimal | None
    found: bool | None
    surplus: bool
    surplus_value: Decimal | None
    actual_department_id: uuid.UUID | None
    actual_person_id: uuid.UUID | None
    actual_location: str | None
    condition: str | None
    note: str | None


class InventoryOut(DocumentOut):
    lines: list[LineOut]


def _inv_out(db: Session, d: FaDocument) -> InventoryOut:
    return InventoryOut(**_doc_out(db, d).model_dump(), lines=[LineOut.model_validate(ln, from_attributes=True) for ln in d.lines])


@router.post("/inventories", response_model=InventoryOut, status_code=201)
def create_inventory(body: InventoryIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _commit(db, ctx, "l4_documents", lambda: service.create_inventory(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    return _inv_out(db, doc)


@router.get("/inventories/{doc_id}", response_model=InventoryOut)
def get_inventory(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    doc = _own_doc(db, ctx, doc_id)
    if doc.kind != "inventory":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Inventarierea nu a fost găsită")
    return _inv_out(db, doc)


class LineIn(BaseModel):
    found: bool | None = None
    actual_department_id: uuid.UUID | None = None
    actual_person_id: uuid.UUID | None = None
    actual_location: str | None = None
    condition: str | None = None
    note: str | None = None
    surplus_value: Decimal | None = Field(default=None, gt=0)


@router.patch("/inventories/{doc_id}/lines/{line_id}", response_model=LineOut)
def update_line(doc_id: uuid.UUID, line_id: uuid.UUID, body: LineIn, ctx: OrgContext = Depends(get_org_context),
                db: Session = Depends(get_db)):  # fmt: skip
    ctx.require(POSTING_ROLES)
    doc = _own_doc(db, ctx, doc_id)
    if doc.kind != "inventory" or doc.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, "Inventarierea nu este în lucru")
    line = next((ln for ln in doc.lines if ln.id == line_id), None)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rândul nu a fost găsit")
    values = body.model_dump(exclude_unset=True)
    try:
        service.check_refs(db, ctx.organization_id, department_id=values.get("actual_department_id"),
                           person_id=values.get("actual_person_id"))  # fmt: skip
    except PostingError as exc:
        raise http_error(exc) from None
    for k, v in values.items():
        setattr(line, k, v)
    db.commit()
    return LineOut.model_validate(line, from_attributes=True)


class SurplusIn(BaseModel):
    description: str = Field(min_length=1)
    surplus_value: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    actual_department_id: uuid.UUID | None = None
    actual_person_id: uuid.UUID | None = None
    actual_location: str | None = None
    condition: str | None = None


@router.post("/inventories/{doc_id}/surplus", response_model=LineOut, status_code=201)
def add_surplus(doc_id: uuid.UUID, body: SurplusIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Obiect găsit fără fișă (excedent): se înregistrează la închiderea inventarierii."""
    ctx.require(POSTING_ROLES)
    doc = _own_doc(db, ctx, doc_id)
    if doc.kind != "inventory" or doc.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, "Inventarierea nu este în lucru")
    try:
        service.check_refs(db, ctx.organization_id, department_id=body.actual_department_id, person_id=body.actual_person_id)
    except PostingError as exc:
        raise http_error(exc) from None
    line = FaDocumentLine(organization_id=ctx.organization_id, position=len(doc.lines) + 1, surplus=True, found=True,
                          **body.model_dump())  # fmt: skip
    doc.lines.append(line)
    db.commit()
    return LineOut.model_validate(line, from_attributes=True)


class CloseIn(BaseModel):
    apply_relocations: bool = True
    post_differences: bool = True
    deficit_account: str | None = None
    surplus_account: str | None = None


@router.post("/inventories/{doc_id}/close", response_model=InventoryOut)
def close_inventory(doc_id: uuid.UUID, body: CloseIn | None = None, ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)):  # fmt: skip
    ctx.require(POSTING_ROLES)
    doc = _own_doc(db, ctx, doc_id)
    doc = _commit(db, ctx, "l4_documents", lambda: service.close_inventory(
        db, ctx.organization_id, ctx.user.id, doc, **(body or CloseIn()).model_dump()), "update")  # fmt: skip
    return _inv_out(db, doc)
