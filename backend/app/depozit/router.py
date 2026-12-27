"""Rutele lotului L3: nomenclator extins, grupe, prețuri, depozite, obiecte în exploatare, acte de depozit și producție."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account, Counterparty
from app.core.db import get_db
from app.core.enums import DocumentType
from app.depozit import ov2, service
from app.depozit.models import DepAsset, DepDoc, DepLine, ItemGroup, ItemPrice, PriceType, Settings, Warehouse
from app.depozit.rules_data import ACCOUNT_LABELS
from app.documents.models import Document
from app.grants.models import Grant
from app.posting.engine import PostingError, post_document, unpost_document
from app.posting.models import EntryLine
from app.posting.router import PreviewLine, http_error, preview_out
from app.stocks.models import StockItem
from app.verifications.settings import load_config

router = APIRouter(prefix="/organizations/{organization_id}/depozit", tags=["depozit"])
Ctx, Db = Depends(get_org_context), Depends(get_db)


def _own(db: Session, model, ctx: OrgContext, id_, what: str):
    if id_ is None:
        return None
    row = db.scalar(select(model).where(model.id == id_, model.organization_id == ctx.organization_id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} nu a fost găsit")
    return row


def _own_accounts(db: Session, ctx: OrgContext, *ids) -> None:
    for i in ids:
        _own(db, Account, ctx, i, "Contul")


def _dump(m, *cols):
    return {c: getattr(m, c) for c in cols}


# ───────────────────────── setări (conturi implicite) ─────────────────────────


@router.get("/settings")
def get_settings(ctx: OrgContext = Ctx, db: Session = Db) -> dict:
    return {"accounts": service.dep_accounts(db, ctx.organization_id), "labels": ACCOUNT_LABELS}


@router.put("/settings")
def put_settings(body: dict[str, str], ctx: OrgContext = Ctx, db: Session = Db) -> dict:
    ctx.require(ADMIN_ROLES)
    unknown = set(body) - set(ACCOUNT_LABELS)
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Chei necunoscute: {', '.join(sorted(unknown))}")
    row = db.scalar(select(Settings).where(Settings.organization_id == ctx.organization_id))
    if row is None:
        row = Settings(organization_id=ctx.organization_id, accounts={})
        db.add(row)
    row.accounts = {k: v for k, v in body.items() if v}
    write_audit(db, action="update", entity="dep_settings", entity_id=row.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body)  # fmt: skip
    db.commit()
    return get_settings(ctx, db)


# ───────────────────────── depozite ─────────────────────────


class WarehouseIn(BaseModel):
    code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    is_retail: bool = False
    is_active: bool = True


class WarehouseOut(WarehouseIn):
    id: uuid.UUID


@router.get("/warehouses", response_model=list[WarehouseOut])
def list_warehouses(ctx: OrgContext = Ctx, db: Session = Db):
    return db.scalars(select(Warehouse).where(Warehouse.organization_id == ctx.organization_id).order_by(Warehouse.code)).all()


@router.post("/warehouses", response_model=WarehouseOut, status_code=201)
def create_warehouse(body: WarehouseIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    if db.scalar(select(Warehouse.id).where(Warehouse.organization_id == ctx.organization_id, Warehouse.code == body.code)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja un depozit cu acest cod")
    w = Warehouse(organization_id=ctx.organization_id, **body.model_dump())
    db.add(w)
    db.flush()
    write_audit(db, action="create", entity="dep_warehouses", entity_id=w.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump())  # fmt: skip
    db.commit()
    return w


@router.put("/warehouses/{wid}", response_model=WarehouseOut)
def update_warehouse(wid: uuid.UUID, body: WarehouseIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    w = _own(db, Warehouse, ctx, wid, "Depozitul")
    for k, v in body.model_dump().items():
        setattr(w, k, v)
    write_audit(db, action="update", entity="dep_warehouses", entity_id=w.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump())  # fmt: skip
    db.commit()
    return w


# ───────────────────────── grupe de nomenclator ─────────────────────────


class GroupIn(BaseModel):
    code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    parent_id: uuid.UUID | None = None
    stock_account_id: uuid.UUID | None = None
    expense_account_id: uuid.UUID | None = None
    income_account_id: uuid.UUID | None = None
    markup_account_id: uuid.UUID | None = None
    is_active: bool = True


class GroupOut(GroupIn):
    id: uuid.UUID


def _check_group(db, ctx, body: GroupIn, gid: uuid.UUID | None = None):
    _own_accounts(db, ctx, body.stock_account_id, body.expense_account_id, body.income_account_id, body.markup_account_id)
    if body.parent_id:
        p = _own(db, ItemGroup, ctx, body.parent_id, "Grupa părinte")
        while p is not None:  # fără cicluri
            if gid and p.id == gid:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Grupa nu poate fi propriul ei descendent")
            p = db.get(ItemGroup, p.parent_id) if p.parent_id else None


@router.get("/groups", response_model=list[GroupOut])
def list_groups(ctx: OrgContext = Ctx, db: Session = Db):
    return db.scalars(select(ItemGroup).where(ItemGroup.organization_id == ctx.organization_id).order_by(ItemGroup.code)).all()


@router.post("/groups", response_model=GroupOut, status_code=201)
def create_group(body: GroupIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    _check_group(db, ctx, body)
    if db.scalar(select(ItemGroup.id).where(ItemGroup.organization_id == ctx.organization_id, ItemGroup.code == body.code)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja o grupă cu acest cod")
    g = ItemGroup(organization_id=ctx.organization_id, **body.model_dump())
    db.add(g)
    db.flush()
    write_audit(db, action="create", entity="dep_item_groups", entity_id=g.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return g


@router.put("/groups/{gid}", response_model=GroupOut)
def update_group(gid: uuid.UUID, body: GroupIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    g = _own(db, ItemGroup, ctx, gid, "Grupa")
    _check_group(db, ctx, body, gid)
    for k, v in body.model_dump().items():
        setattr(g, k, v)
    write_audit(db, action="update", entity="dep_item_groups", entity_id=g.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return g


# ───────────────────────── nomenclator extins ─────────────────────────

ITEM_KINDS = "^(material|goods|packaging|omvsd|product|service)$"


class ItemDetailsIn(BaseModel):
    group_id: uuid.UUID | None = None
    item_kind: str = Field(default="material", pattern=ITEM_KINDS)
    barcode: str | None = None
    vat_rate: Decimal | None = Field(default=None, ge=0, le=100)
    expense_account_id: uuid.UUID | None = None
    income_account_id: uuid.UUID | None = None
    min_stock: Decimal | None = Field(default=None, ge=0)
    description: str | None = None


class ItemDetailsOut(ItemDetailsIn):
    id: uuid.UUID
    code: str
    name: str
    unit: str
    account_id: uuid.UUID | None
    effective_account_id: uuid.UUID | None = None


def _item_details(db, i: StockItem) -> ItemDetailsOut:
    eff = None
    try:
        eff = service.item_stock_account(db, i, "211")
    except PostingError:
        pass
    return ItemDetailsOut(id=i.id, code=i.code, name=i.name, unit=i.unit, account_id=i.account_id, effective_account_id=eff,
                          **ItemDetailsIn.model_validate(i, from_attributes=True).model_dump())  # fmt: skip


@router.get("/items", response_model=list[ItemDetailsOut])
def list_items(group_id: uuid.UUID | None = None, kind: str | None = None, ctx: OrgContext = Ctx, db: Session = Db):
    q = select(StockItem).where(StockItem.organization_id == ctx.organization_id).order_by(StockItem.code)
    if group_id:
        q = q.where(StockItem.group_id == group_id)
    if kind:
        q = q.where(StockItem.item_kind == kind)
    return [_item_details(db, i) for i in db.scalars(q)]


@router.put("/items/{item_id}", response_model=ItemDetailsOut)
def update_item_details(item_id: uuid.UUID, body: ItemDetailsIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    i = _own(db, StockItem, ctx, item_id, "Articolul")
    _own(db, ItemGroup, ctx, body.group_id, "Grupa")
    _own_accounts(db, ctx, body.expense_account_id, body.income_account_id)
    for k, v in body.model_dump().items():
        setattr(i, k, v)
    write_audit(db, action="update", entity="stock_items", entity_id=i.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _item_details(db, i)


# ───────────────────────── prețuri ─────────────────────────


class PriceTypeIn(BaseModel):
    name: str = Field(min_length=1)
    is_retail: bool = False
    includes_vat: bool = True


class PriceTypeOut(PriceTypeIn):
    id: uuid.UUID


class PriceIn(BaseModel):
    stock_item_id: uuid.UUID
    price_type_id: uuid.UUID
    valid_from: date
    price: Decimal = Field(ge=0, max_digits=15, decimal_places=4)


class PriceOut(PriceIn):
    id: uuid.UUID


@router.get("/price-types", response_model=list[PriceTypeOut])
def list_price_types(ctx: OrgContext = Ctx, db: Session = Db):
    return db.scalars(select(PriceType).where(PriceType.organization_id == ctx.organization_id).order_by(PriceType.name)).all()


@router.post("/price-types", response_model=PriceTypeOut, status_code=201)
def create_price_type(body: PriceTypeIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    if db.scalar(select(PriceType.id).where(PriceType.organization_id == ctx.organization_id, PriceType.name == body.name)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja un tip de preț cu acest nume")
    t = PriceType(organization_id=ctx.organization_id, **body.model_dump())
    db.add(t)
    db.flush()
    write_audit(db, action="create", entity="dep_price_types", entity_id=t.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump())  # fmt: skip
    db.commit()
    return t


@router.post("/prices", response_model=PriceOut, status_code=201)
def set_price(body: PriceIn, ctx: OrgContext = Ctx, db: Session = Db):
    """Stabilirea prețului: o valoare nouă cu data intrării în vigoare (istoricul se păstrează)."""
    ctx.require(POSTING_ROLES)
    _own(db, StockItem, ctx, body.stock_item_id, "Articolul")
    _own(db, PriceType, ctx, body.price_type_id, "Tipul de preț")
    p = db.scalar(select(ItemPrice).where(ItemPrice.stock_item_id == body.stock_item_id, ItemPrice.price_type_id == body.price_type_id, ItemPrice.valid_from == body.valid_from, ItemPrice.organization_id == ctx.organization_id))  # fmt: skip
    if p is None:
        p = ItemPrice(organization_id=ctx.organization_id, **body.model_dump())
        db.add(p)
    p.price = body.price
    db.flush()
    write_audit(db, action="create", entity="dep_item_prices", entity_id=p.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return p


@router.get("/prices", response_model=list[PriceOut])
def list_prices(item_id: uuid.UUID | None = None, price_type_id: uuid.UUID | None = None, current_on: date | None = None, ctx: OrgContext = Ctx, db: Session = Db):
    """Istoricul prețurilor; cu `current_on` — doar prețul în vigoare la dată pentru fiecare (articol, tip)."""
    q = select(ItemPrice).where(ItemPrice.organization_id == ctx.organization_id).order_by(ItemPrice.valid_from.desc())
    if item_id:
        q = q.where(ItemPrice.stock_item_id == item_id)
    if price_type_id:
        q = q.where(ItemPrice.price_type_id == price_type_id)
    rows = db.scalars(q).all()
    if current_on:
        seen, out = set(), []
        for p in rows:
            key = (p.stock_item_id, p.price_type_id)
            if p.valid_from <= current_on and key not in seen:
                seen.add(key)
                out.append(p)
        return out
    return rows


# ───────────────────────── obiecte în exploatare (OMVSD, anvelope, baterii) ─────────────────────────


class AssetIn(BaseModel):
    kind: str = Field(pattern="^(omvsd|tire|battery)$")
    inventory_no: str = Field(min_length=1)
    name: str = Field(min_length=1)
    stock_item_id: uuid.UUID | None = None
    cost: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    method: str = Field(default="full", pattern="^(full|linear)$")
    norm_months: int | None = Field(default=None, gt=0)
    norm_km: Decimal | None = Field(default=None, gt=0)
    department_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None
    vehicle: str | None = None
    usage_purpose: str | None = None


class AssetOut(AssetIn):
    id: uuid.UUID
    used_km: Decimal
    amortized: Decimal
    status: str
    in_use_date: date | None
    residual: Decimal


def _asset_out(a: DepAsset) -> AssetOut:
    return AssetOut(**{c: getattr(a, c) for c in AssetIn.model_fields}, id=a.id, used_km=a.used_km, amortized=a.amortized, status=a.status, in_use_date=a.in_use_date, residual=a.cost - a.amortized)  # fmt: skip


def _validate_asset(db, ctx, body: AssetIn):
    _own(db, StockItem, ctx, body.stock_item_id, "Articolul")
    _own(db, Grant, ctx, body.grant_id, "Proiectul")
    if body.method == "linear" and body.kind == "omvsd" and not body.norm_months:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Metoda liniară cere durata de rambursare (luni)")
    if body.kind in ("tire", "battery") and not body.norm_km:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Anvelopele / bateriile cer norma de parcurs (km)")


@router.get("/assets", response_model=list[AssetOut])
def list_assets(kind: str | None = None, status_: str | None = Query(default=None, alias="status"), ctx: OrgContext = Ctx, db: Session = Db):
    q = select(DepAsset).where(DepAsset.organization_id == ctx.organization_id).order_by(DepAsset.inventory_no)
    if kind:
        q = q.where(DepAsset.kind == kind)
    if status_:
        q = q.where(DepAsset.status == status_)
    return [_asset_out(a) for a in db.scalars(q)]


@router.post("/assets", response_model=AssetOut, status_code=201)
def create_asset(body: AssetIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    _validate_asset(db, ctx, body)
    if db.scalar(select(DepAsset.id).where(DepAsset.organization_id == ctx.organization_id, DepAsset.inventory_no == body.inventory_no)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Există deja un obiect cu acest număr de inventar")
    a = DepAsset(organization_id=ctx.organization_id, **body.model_dump())
    db.add(a)
    db.flush()
    write_audit(db, action="create", entity="dep_assets", entity_id=a.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _asset_out(a)


@router.put("/assets/{aid}", response_model=AssetOut)
def update_asset(aid: uuid.UUID, body: AssetIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    a = _own(db, DepAsset, ctx, aid, "Obiectul")
    if a.status != "stock" and (body.cost != a.cost or body.method != a.method):
        raise HTTPException(status.HTTP_409_CONFLICT, "Costul și metoda nu se schimbă după darea în exploatare")
    _validate_asset(db, ctx, body)
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    write_audit(db, action="update", entity="dep_assets", entity_id=a.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _asset_out(a)


@router.get("/assets-amortization/lines")
def amortization_lines(ctx: OrgContext = Ctx, db: Session = Db) -> list[dict]:
    """Rândurile uzurii lunare: obiectele liniare în exploatare, cu uzura de o lună (plafonată la valoarea rămasă)."""
    out = []
    for a in db.scalars(select(DepAsset).where(DepAsset.organization_id == ctx.organization_id, DepAsset.status == "in_use", DepAsset.method == "linear", DepAsset.kind == "omvsd").order_by(DepAsset.inventory_no)):  # fmt: skip
        amount = min(service.q2(a.cost / a.norm_months), a.cost - a.amortized) if a.norm_months else Decimal(0)
        if amount > 0:
            out.append({"asset_id": a.id, "inventory_no": a.inventory_no, "name": a.name, "amount": amount})
    return out


# ───────────────────────── acte ─────────────────────────


class LineIn(BaseModel):
    stock_item_id: uuid.UUID | None = None
    asset_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    account2_id: uuid.UUID | None = None
    quantity: Decimal | None = Field(default=None, max_digits=15, decimal_places=3)
    price: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=4)
    price2: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=4)
    amount: Decimal = Field(default=Decimal(0), max_digits=15, decimal_places=2)
    extra: dict = Field(default_factory=dict)


class LineOut(LineIn):
    id: uuid.UUID
    item_name: str | None = None
    asset_name: str | None = None


class DocIn(BaseModel):
    kind: str
    doc_date: date
    doc_number: str | None = None
    warehouse_id: uuid.UUID | None = None
    warehouse_to_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    params: dict = Field(default_factory=dict)
    note: str | None = None
    lines: list[LineIn] = Field(min_length=1)


class DocOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    kind: str
    kind_label: str
    doc_number: str | None
    doc_date: date | None
    warehouse_id: uuid.UUID | None
    warehouse_to_id: uuid.UUID | None
    grant_id: uuid.UUID | None
    counterparty_id: uuid.UUID | None
    department_id: uuid.UUID | None
    params: dict
    note: str | None
    total_amount: Decimal | None
    is_posted: bool
    memo_posted: bool
    lines: list[LineOut]


def _doc_out(db: Session, d: DepDoc) -> DocOut:
    doc = db.get(Document, d.document_id)
    items = dict(db.execute(select(StockItem.id, StockItem.name).where(StockItem.id.in_([ln.stock_item_id for ln in d.lines if ln.stock_item_id]))).all())
    assets = dict(db.execute(select(DepAsset.id, DepAsset.name).where(DepAsset.id.in_([ln.asset_id for ln in d.lines if ln.asset_id]))).all())
    return DocOut(
        id=d.id, document_id=d.document_id, kind=d.kind, kind_label=service.KINDS[d.kind][0], doc_number=doc.doc_number, doc_date=doc.doc_date,
        warehouse_id=d.warehouse_id, warehouse_to_id=d.warehouse_to_id, grant_id=d.grant_id, counterparty_id=doc.counterparty_id,
        department_id=d.department_id, params=d.params or {}, note=d.note, total_amount=doc.total_amount, is_posted=bool(doc.is_posted),
        memo_posted=d.memo_posted,
        lines=[LineOut(id=ln.id, item_name=items.get(ln.stock_item_id), asset_name=assets.get(ln.asset_id), stock_item_id=ln.stock_item_id,
                       asset_id=ln.asset_id, account_id=ln.account_id, account2_id=ln.account2_id, quantity=ln.quantity, price=ln.price,
                       price2=ln.price2, amount=ln.amount, extra=ln.extra or {}) for ln in d.lines],
    )  # fmt: skip


def _ddoc(db, ctx, doc_id, lock=False) -> DepDoc:
    q = select(DepDoc).where(DepDoc.id == doc_id, DepDoc.organization_id == ctx.organization_id)
    d = db.scalar(q.with_for_update() if lock else q)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Actul nu a fost găsit")
    return d


def _next_number(db, oid, kind, year) -> str:
    prefix = f"{service.KINDS[kind][1]}{year}-"
    nums = db.scalars(select(Document.doc_number).where(Document.organization_id == oid, Document.doc_number.like(f"{prefix}%"))).all()
    last = max((int(n.rsplit("-", 1)[1]) for n in nums if n.rsplit("-", 1)[1].isdigit()), default=0)
    return f"{prefix}{last + 1:03d}"


def _apply(db, ctx, d: DepDoc, doc: Document, body: DocIn) -> None:
    oid = ctx.organization_id
    if body.kind not in service.KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tip de act necunoscut")
    for model, id_, what in ((Warehouse, body.warehouse_id, "Depozitul"), (Warehouse, body.warehouse_to_id, "Depozitul"), (Grant, body.grant_id, "Proiectul"), (Counterparty, body.counterparty_id, "Contrapartida")):  # fmt: skip
        _own(db, model, ctx, id_, what)
    if body.department_id:
        from app.catalogs.models import Department

        _own(db, Department, ctx, body.department_id, "Subdiviziunea")
    for key in ("expense_account_id", "out_account_id"):
        if body.params.get(key):
            _own_accounts(db, ctx, uuid.UUID(body.params[key]))
    if body.params.get("out_item_id"):
        _own(db, StockItem, ctx, uuid.UUID(body.params["out_item_id"]), "Articolul produs")
    if body.kind == "movement" and body.warehouse_id and body.warehouse_id == body.warehouse_to_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Depozitul sursă și cel destinație coincid")
    d.kind, d.warehouse_id, d.warehouse_to_id, d.grant_id, d.department_id = body.kind, body.warehouse_id, body.warehouse_to_id, body.grant_id, body.department_id
    d.params, d.note = body.params, body.note
    d.lines.clear()
    db.flush()
    for pos, ln in enumerate(body.lines):
        _own(db, StockItem, ctx, ln.stock_item_id, "Articolul")
        _own(db, DepAsset, ctx, ln.asset_id, "Obiectul")
        _own_accounts(db, ctx, ln.account_id, ln.account2_id)
        if body.kind == "overhead":
            from app.catalogs.models import Department

            dep = ln.extra.get("department_id")
            if not dep or db.scalar(select(Department.id).where(Department.id == uuid.UUID(str(dep)),
                                                                Department.organization_id == oid)) is None:  # fmt: skip
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Rândul {pos + 1}: alegeți comanda (subdiviziunea)")
        if body.kind in ("omvsd_intake", "omvsd_commission", "omvsd_return", "omvsd_retire", "omvsd_amort") and not ln.asset_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Rândul {pos + 1}: alegeți obiectul în exploatare")
        d.lines.append(DepLine(organization_id=oid, position=pos, **ln.model_dump(exclude={"extra"}), extra={k: v for k, v in ln.extra.items() if k != "prev"}))
    db.flush()
    service.compute_amounts(db, d)
    doc.doc_date, doc.counterparty_id = body.doc_date, body.counterparty_id
    doc.total_amount = sum((abs(ln.amount) for ln in d.lines), Decimal(0))
    db.flush()


@router.get("/ov2/{person_id}", response_class=HTMLResponse)
def print_ov2(person_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> HTMLResponse:
    """Fișa OV-2 a angajatului: OMVSD eliberate și restituite (din documentele înregistrate)."""
    try:
        return HTMLResponse(ov2.render(db, ctx.organization_id, person_id))
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


@router.get("/kinds")
def kinds() -> list[dict]:
    return [{"kind": k, "label": v[0], "production": k in service.PRODUCTION_KINDS} for k, v in service.KINDS.items()]


@router.get("/docs", response_model=list[DocOut])
def list_docs(kind: str | None = None, ctx: OrgContext = Ctx, db: Session = Db):
    q = select(DepDoc).join(Document, Document.id == DepDoc.document_id).where(DepDoc.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True)).order_by(Document.doc_date.desc(), Document.doc_number.desc())  # fmt: skip
    if kind:
        q = q.where(DepDoc.kind == kind)
    return [_doc_out(db, d) for d in db.scalars(q)]


@router.get("/docs/{doc_id}", response_model=DocOut)
def get_doc(doc_id: uuid.UUID, ctx: OrgContext = Ctx, db: Session = Db):
    return _doc_out(db, _ddoc(db, ctx, doc_id))


@router.post("/docs", response_model=DocOut, status_code=201)
def create_doc(body: DocIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    if body.kind not in service.KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tip de act necunoscut")
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id, doc_date=body.doc_date,
                   doc_number=body.doc_number or _next_number(db, ctx.organization_id, body.kind, body.doc_date.year))  # fmt: skip
    db.add(doc)
    db.flush()
    d = DepDoc(organization_id=ctx.organization_id, document_id=doc.id, kind=body.kind)
    db.add(d)
    db.flush()
    _apply(db, ctx, d, doc, body)
    write_audit(db, action="create", entity="dep_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _doc_out(db, d)


@router.put("/docs/{doc_id}", response_model=DocOut)
def update_doc(doc_id: uuid.UUID, body: DocIn, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    d = _ddoc(db, ctx, doc_id, lock=True)
    doc = db.get(Document, d.document_id)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Actul înregistrat nu se modifică: anulați întâi înregistrarea")
    if body.kind != d.kind:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tipul actului nu se schimbă")
    if body.doc_number:
        doc.doc_number = body.doc_number
    _apply(db, ctx, d, doc, body)
    write_audit(db, action="update", entity="dep_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _doc_out(db, d)


@router.delete("/docs/{doc_id}", status_code=204)
def delete_doc(doc_id: uuid.UUID, ctx: OrgContext = Ctx, db: Session = Db) -> None:
    ctx.require(POSTING_ROLES)
    d = _ddoc(db, ctx, doc_id, lock=True)
    doc = db.get(Document, d.document_id)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Actul înregistrat nu se șterge: anulați întâi înregistrarea")
    doc.deletion_mark = True
    write_audit(db, action="delete", entity="dep_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()


@router.post("/docs/{doc_id}/preview", response_model=list[PreviewLine])
def preview(doc_id: uuid.UUID, ctx: OrgContext = Ctx, db: Session = Db):
    d = _ddoc(db, ctx, doc_id)
    try:
        return preview_out(db, service.build(db, d, db.get(Document, d.document_id)))
    except PostingError as exc:
        raise http_error(exc) from exc


@router.post("/docs/{doc_id}/post", response_model=DocOut)
def post(doc_id: uuid.UUID, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    d = _ddoc(db, ctx, doc_id, lock=True)
    doc = db.get(Document, d.document_id)
    try:
        if doc.is_posted:
            raise PostingError("Actul este deja înregistrat: anulați întâi înregistrarea")
        generated = service.build(db, d, doc)
        if generated:
            post_document(db, organization_id=ctx.organization_id, document_id=doc.id, lines=[g.line for g in generated], user_id=ctx.user.id,
                          rule_refs=sorted({f"{g.rule.id} ({g.rule.source_ref})" for g in generated}))  # fmt: skip
        else:  # act fără note contabile (mișcare în același cont, dare în exploatare liniară, producție nefinisată)
            from app.posting.engine import _lock_document

            _lock_document(db, ctx.organization_id, doc.id)
            doc.is_posted, d.memo_posted = True, True
            write_audit(db, action="post", entity="dep_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
        service.apply_effects(db, d, doc)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from exc
    db.commit()
    return _doc_out(db, d)


@router.post("/docs/{doc_id}/unpost", response_model=DocOut)
def unpost(doc_id: uuid.UUID, ctx: OrgContext = Ctx, db: Session = Db):
    ctx.require(POSTING_ROLES)
    d = _ddoc(db, ctx, doc_id, lock=True)
    doc = db.get(Document, d.document_id)
    try:
        if d.memo_posted:
            doc.is_posted, d.memo_posted = False, False
            write_audit(db, action="unpost", entity="dep_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
        else:
            unpost_document(db, organization_id=ctx.organization_id, document_id=doc.id, user_id=ctx.user.id)
        service.revert_effects(db, d)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from exc
    db.commit()
    return _doc_out(db, d)


@router.get("/docs/{doc_id}/entries", response_model=list[PreviewLine])
def entries(doc_id: uuid.UUID, ctx: OrgContext = Ctx, db: Session = Db):
    d = _ddoc(db, ctx, doc_id)
    code = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == ctx.organization_id))}
    return [PreviewLine(entry_date=e.entry_date, debit_account=code[e.debit_account_id], credit_account=code[e.credit_account_id], amount=e.amount,
                        grant_id=e.grant_id, budget_line_id=e.budget_line_id, activity_type=e.activity_type, rule_id=None, source_ref=None)
            for e in db.scalars(select(EntryLine).where(EntryLine.document_id == d.document_id, EntryLine.organization_id == ctx.organization_id).order_by(EntryLine.line_no))]  # fmt: skip


# ───────────────────────── inventariere și solduri ─────────────────────────


@router.get("/book-balance")
def book_balance(item_id: uuid.UUID, on_date: date | None = None, grant_id: uuid.UUID | None = None, ctx: OrgContext = Ctx, db: Session = Db) -> dict:
    _own(db, StockItem, ctx, item_id, "Articolul")
    _own(db, Grant, ctx, grant_id, "Proiectul")
    qty, val = service.book_balance(db, load_config(db, ctx.organization_id), ctx.organization_id, item_id, on_date, grant_id)
    return {"item_id": item_id, "quantity": qty, "amount": val}


@router.get("/inventory/lines")
def inventory_lines(on_date: date, grant_id: uuid.UUID | None = None, group_id: uuid.UUID | None = None, ctx: OrgContext = Ctx, db: Session = Db) -> list[dict]:
    """Rândurile de pornire ale inventarierii: articolele cu sold de carte (cantitatea de fapt se completează la numărare)."""
    _own(db, Grant, ctx, grant_id, "Proiectul")
    cfg = load_config(db, ctx.organization_id)
    q = select(StockItem).where(StockItem.organization_id == ctx.organization_id, StockItem.is_active.is_(True)).order_by(StockItem.code)
    if group_id:
        q = q.where(StockItem.group_id == group_id)
    out = []
    for i in db.scalars(q):
        qty, val = service.book_balance(db, cfg, ctx.organization_id, i.id, on_date, grant_id)
        if qty or val:
            out.append({"stock_item_id": i.id, "code": i.code, "name": i.name, "unit": i.unit, "book": qty, "fact": qty,
                        "price": service.q2(val / qty) if qty else Decimal(0), "book_amount": val})  # fmt: skip
    return out


@router.get("/stock-report")
def stock_report(on_date: date, grant_id: uuid.UUID | None = None, ctx: OrgContext = Ctx, db: Session = Db) -> list[dict]:
    """Soldul bunurilor pe articol (cantitate și valoare) la o dată, opțional pe proiect / finanțator."""
    return inventory_lines(on_date, grant_id, None, ctx, db)
