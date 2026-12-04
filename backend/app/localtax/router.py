"""Registrul obiectelor impozabile (taxele locale): CRUD sub /organizations/{id}/local-tax."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.localtax.models import LocalTaxObject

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
                     taxable_value=o.taxable_value, rate_pct=o.rate_pct, owned_from=o.owned_from, owned_to=o.owned_to, exempt=bool(o.exempt),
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


class Tl13In(BaseModel):
    year: int = Field(ge=2000, le=2100)
    semester: int = Field(ge=1, le=2)
    amounts: dict[str, Decimal] = Field(default_factory=dict, description="cod rând formular → suma taxei (introdusă manual)")
    cuatm: str = ""
    cuatm_title: str = ""
    fisc: str = ""
    fisc_title: str = ""
    director: str = ""
    accountant: str = ""
    caem: str = ""


@router.get("/tl13/rows")
def tl13_rows() -> list[dict]:
    """Rândurile formularului TL13: cod, clasificare bugetară, denumire, unitate de măsură."""
    from app.localtax.tl13 import catalog

    return catalog()


@router.post("/tl13.xml")
def tl13_xml(body: Tl13In, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Declarația TL13 în XML (structura exemplului oficial); sumele pe rânduri se introduc manual."""
    from app.localtax.tl13 import build_xml
    from app.workspaces.models import Organization

    org = db.get(Organization, ctx.organization_id)
    try:
        xml = build_xml(fiscal=org.idno, name=org.name, cuatm=body.cuatm, cuatm_title=body.cuatm_title, fisc=body.fisc, fisc_title=body.fisc_title,
                        year=body.year, semester=body.semester, amounts=body.amounts, director=body.director, accountant=body.accountant, caem=body.caem)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return Response(xml, media_type="application/xml; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="tl13-{body.year}-S{body.semester}.xml"'})
