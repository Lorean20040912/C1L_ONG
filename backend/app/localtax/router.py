"""Registrul obiectelor impozabile (taxele locale): CRUD sub /organizations/{id}/local-tax."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.localtax.models import LocalTaxLevy, LocalTaxObject

router = APIRouter(prefix="/organizations/{organization_id}/local-tax", tags=["taxe locale"])


class ObjectIn(BaseModel):
    kind: str = Field(pattern="^(building|land)$")
    name: str = Field(min_length=1, max_length=200)
    cadastral_no: str | None = None
    address: str | None = None
    cuatm: str | None = None
    area_m2: Decimal | None = Field(default=None, ge=0)
    taxable_value: Decimal = Field(ge=0)
    rate_pct: Decimal = Field(ge=0, le=100)
    owned_from: date
    owned_to: date | None = None
    bij_row: int | None = Field(default=None, ge=1, le=7)
    bonitate: Decimal | None = Field(default=None, ge=0)
    rate_per_ha: Decimal | None = Field(default=None, ge=0)
    relief: Decimal = Field(default=Decimal(0), ge=0)
    relief_code: str | None = None
    exempt: bool = False
    exemption_note: str | None = None
    note: str | None = None
    is_active: bool = True

    @model_validator(mode="after")
    def _dates(self) -> "ObjectIn":
        if self.owned_to is not None and self.owned_to < self.owned_from:
            raise ValueError("Data înstrăinării este înaintea datei dobândirii")
        return self


class ObjectOut(ObjectIn):
    id: uuid.UUID


def _get(db: Session, ctx: OrgContext, object_id: uuid.UUID) -> LocalTaxObject:
    o = db.scalar(select(LocalTaxObject).where(LocalTaxObject.id == object_id, LocalTaxObject.organization_id == ctx.organization_id))
    if o is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obiectul impozabil nu a fost găsit")
    return o


def _out(o: LocalTaxObject) -> ObjectOut:
    return ObjectOut(id=o.id, kind=o.kind, name=o.name, cadastral_no=o.cadastral_no, address=o.address, cuatm=o.cuatm, area_m2=o.area_m2,
                     taxable_value=o.taxable_value, rate_pct=o.rate_pct, bij_row=o.bij_row, bonitate=o.bonitate, rate_per_ha=o.rate_per_ha, relief=o.relief, relief_code=o.relief_code, owned_from=o.owned_from, owned_to=o.owned_to, exempt=bool(o.exempt),
                     exemption_note=o.exemption_note, note=o.note, is_active=bool(o.is_active))  # fmt: skip


def _snapshot(body: ObjectIn) -> dict:
    return {k: str(v) if v is not None else None for k, v in body.model_dump().items()}


@router.get("/objects", response_model=list[ObjectOut])
def list_objects(kind: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[ObjectOut]:
    stmt = select(LocalTaxObject).where(LocalTaxObject.organization_id == ctx.organization_id).order_by(LocalTaxObject.kind, LocalTaxObject.name)
    if kind:
        stmt = stmt.where(LocalTaxObject.kind == kind)
    return [_out(o) for o in db.scalars(stmt)]


@router.post("/objects", response_model=ObjectOut, status_code=status.HTTP_201_CREATED)
def create_object(body: ObjectIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ObjectOut:
    ctx.require(POSTING_ROLES)
    o = LocalTaxObject(organization_id=ctx.organization_id, **body.model_dump())
    db.add(o)
    db.flush()
    write_audit(db, action="create", entity="local_tax_objects", entity_id=o.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=_snapshot(body))
    db.commit()
    return _out(o)


@router.put("/objects/{object_id}", response_model=ObjectOut)
def update_object(object_id: uuid.UUID, body: ObjectIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ObjectOut:
    ctx.require(POSTING_ROLES)
    o = _get(db, ctx, object_id)
    old = _out(o)
    for k, v in body.model_dump().items():
        setattr(o, k, v)
    write_audit(db, action="update", entity="local_tax_objects", entity_id=o.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values=_snapshot(old), new_values=_snapshot(body))  # fmt: skip
    db.commit()
    return _out(o)


@router.delete("/objects/{object_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_object(object_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    o = _get(db, ctx, object_id)
    write_audit(db, action="delete", entity="local_tax_objects", entity_id=o.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values=_snapshot(_out(o)))
    db.delete(o)
    db.commit()


# ───────── TL13: linii pe taxe locale, pe trimestru ─────────

TL13_CODES = {
    "114412": "Taxa pentru amenajarea teritoriului", "142211": "Taxa pentru dreptul de a desfășura activitate de licitații și loterii",
    "114414": "Taxa pentru amplasarea publicității", "114423": "Taxa pentru simbolica locală",
    "114418": "Taxa pentru unitățile comerciale și/sau de prestări servicii sociale", "114411": "Taxa de piață",
    "114421": "Taxa pentru cazare", "114422": "Taxa balneară", "114413": "Taxa pentru transportul auto de călători",
    "114416": "Taxa pentru parcare", "114415": "Taxa pentru dispozitivele publicitare",
}


class LevyIn(BaseModel):
    period_from: date
    code: str
    base: Decimal = Field(ge=0)
    rate: Decimal = Field(ge=0)
    relief: Decimal = Field(default=Decimal(0), ge=0)
    local_part: Decimal = Field(default=Decimal(0), ge=0)
    cuatm: str | None = None
    subdivision: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "LevyIn":
        if self.code not in TL13_CODES:
            raise ValueError("Codul taxei nu este în lista TL13")
        if self.period_from.day != 1 or self.period_from.month not in (1, 4, 7, 10):
            raise ValueError("Perioada trebuie să fie începutul unui trimestru")
        return self


class LevyOut(LevyIn):
    id: uuid.UUID


def _levy_out(v: LocalTaxLevy) -> LevyOut:
    return LevyOut(id=v.id, period_from=v.period_from, code=v.code, base=v.base, rate=v.rate, relief=v.relief, local_part=v.local_part, cuatm=v.cuatm, subdivision=v.subdivision, note=v.note)


def _get_levy(db: Session, ctx: OrgContext, levy_id: uuid.UUID) -> LocalTaxLevy:
    v = db.scalar(select(LocalTaxLevy).where(LocalTaxLevy.id == levy_id, LocalTaxLevy.organization_id == ctx.organization_id))
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Linia TL13 nu a fost găsită")
    return v


@router.get("/levies", response_model=list[LevyOut])
def list_levies(period_from: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[LevyOut]:
    stmt = select(LocalTaxLevy).where(LocalTaxLevy.organization_id == ctx.organization_id).order_by(LocalTaxLevy.period_from.desc(), LocalTaxLevy.code)
    if period_from:
        stmt = stmt.where(LocalTaxLevy.period_from == period_from)
    return [_levy_out(v) for v in db.scalars(stmt)]


@router.post("/levies", response_model=LevyOut, status_code=status.HTTP_201_CREATED)
def create_levy(body: LevyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> LevyOut:
    ctx.require(POSTING_ROLES)
    v = LocalTaxLevy(organization_id=ctx.organization_id, **body.model_dump())
    db.add(v)
    db.flush()
    write_audit(db, action="create", entity="local_tax_levies", entity_id=v.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=_snapshot(body))
    db.commit()
    return _levy_out(v)


@router.put("/levies/{levy_id}", response_model=LevyOut)
def update_levy(levy_id: uuid.UUID, body: LevyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> LevyOut:
    ctx.require(POSTING_ROLES)
    v = _get_levy(db, ctx, levy_id)
    old = _levy_out(v)
    for k, val in body.model_dump().items():
        setattr(v, k, val)
    write_audit(db, action="update", entity="local_tax_levies", entity_id=v.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values=_snapshot(old), new_values=_snapshot(body))
    db.commit()
    return _levy_out(v)


@router.delete("/levies/{levy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_levy(levy_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    v = _get_levy(db, ctx, levy_id)
    write_audit(db, action="delete", entity="local_tax_levies", entity_id=v.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values=_snapshot(_levy_out(v)))
    db.delete(v)
    db.commit()
