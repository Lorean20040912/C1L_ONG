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
from app.localtax.models import LocalFeeDoc, LocalTaxObject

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
    from_documents: bool = Field(default=True, description="sumele lipsă se iau din documentele „Taxe locale” ale semestrului")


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
    amounts = dict(body.amounts)
    if body.from_documents:
        for code, v in fee_totals(db, ctx.organization_id, body.year, body.semester).items():
            amounts.setdefault(code, v)
    try:
        xml = build_xml(fiscal=org.idno, name=org.name, cuatm=body.cuatm, cuatm_title=body.cuatm_title, fisc=body.fisc, fisc_title=body.fisc_title,
                        year=body.year, semester=body.semester, amounts=amounts, director=body.director, accountant=body.accountant, caem=body.caem)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return Response(xml, media_type="application/xml; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="tl13-{body.year}-S{body.semester}.xml"'})


# ---- documentul „Taxe locale” (1C МестныеСборы) ----

FEE_TAX_ACCOUNT = "534.6"  # 1C: ПрочиеНалогиИСборы „Obligații privind alte impozite și taxe”
FEE_EXPENSE_ACCOUNT = "713.3"  # 1C: cheltuieli privind impozitele și taxele (cu excepția impozitului pe venit)


class FeeLineIn(BaseModel):
    code: str
    qty: Decimal = Field(ge=0)
    rate: Decimal = Field(ge=0)
    facilities: Decimal = Field(default=Decimal(0), ge=0)  # facilități — total
    facilities_local: Decimal = Field(default=Decimal(0), ge=0)  # din care acordate de autoritățile locale
    expense_account: str = FEE_EXPENSE_ACCOUNT
    tax_account: str = FEE_TAX_ACCOUNT


class FeeDocIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    semester: int = Field(ge=1, le=2)
    doc_date: date | None = None
    lines: list[FeeLineIn] = Field(min_length=1)


def _calc_line(ln: FeeLineIn) -> dict:
    from app.localtax.tl13 import CODES

    if ln.code not in CODES:
        raise HTTPException(status_code=422, detail=f"Cod de rând necunoscut: {ln.code}")
    calc = (ln.qty * ln.rate).quantize(Decimal("0.01"))
    if ln.facilities_local > ln.facilities or ln.facilities > calc:
        raise HTTPException(status_code=422, detail=f"Rândul {ln.code}: facilitățile depășesc taxa calculată")
    return {"code": ln.code, "qty": str(ln.qty), "rate": str(ln.rate), "calculated": str(calc), "facilities": str(ln.facilities),
            "facilities_local": str(ln.facilities_local), "to_pay": str(calc - ln.facilities), "expense_account": ln.expense_account,
            "tax_account": ln.tax_account}


def fee_totals(db: Session, organization_id, year: int, semester: int) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for d in db.scalars(select(LocalFeeDoc).where(LocalFeeDoc.organization_id == organization_id, LocalFeeDoc.year == year, LocalFeeDoc.semester == semester)):
        for ln in d.lines:
            out[ln["code"]] = out.get(ln["code"], Decimal(0)) + Decimal(ln["to_pay"])
    return out


def _fee_out(d: LocalFeeDoc) -> dict:
    return {"id": str(d.id), "year": d.year, "semester": d.semester, "doc_date": d.doc_date.isoformat(), "lines": d.lines, "total": str(d.total), "posted": d.posted}


def _fee_get(db: Session, ctx: OrgContext, doc_id: uuid.UUID) -> LocalFeeDoc:
    d = db.get(LocalFeeDoc, doc_id)
    if d is None or d.organization_id != ctx.organization_id:
        raise HTTPException(status_code=404, detail="Documentul nu există")
    return d


@router.get("/fee-docs")
def list_fee_docs(year: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    stmt = select(LocalFeeDoc).where(LocalFeeDoc.organization_id == ctx.organization_id).order_by(LocalFeeDoc.year.desc(), LocalFeeDoc.semester.desc(), LocalFeeDoc.created_at.desc())
    if year:
        stmt = stmt.where(LocalFeeDoc.year == year)
    return [_fee_out(d) for d in db.scalars(stmt)]


@router.post("/fee-docs", status_code=status.HTTP_201_CREATED)
def create_fee_doc(body: FeeDocIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    lines = [_calc_line(ln) for ln in body.lines]
    end = date(body.year, 6, 30) if body.semester == 1 else date(body.year, 12, 31)
    d = LocalFeeDoc(organization_id=ctx.organization_id, year=body.year, semester=body.semester, doc_date=body.doc_date or end, lines=lines,
                    total=sum((Decimal(x["to_pay"]) for x in lines), Decimal(0)), created_by=ctx.user.id)
    db.add(d)
    db.flush()
    write_audit(db, action="create", entity="local_fee_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=_fee_out(d))
    db.commit()
    return _fee_out(d)


@router.post("/fee-docs/{doc_id}/post")
def post_fee_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Înregistrare: Dt cheltuiala — Kt contul taxei, pe suma de plată a fiecărui rând (ca în 1C)."""
    from app.l6.service import LineSpec, line_inputs, new_document
    from app.posting.engine import PostingError, post_document

    ctx.require(POSTING_ROLES)
    d = _fee_get(db, ctx, doc_id)
    from app.catalogs.models import Account

    codes = {c for c, in db.execute(select(Account.code).where(Account.organization_id == ctx.organization_id, Account.is_group.is_not(True)))}

    def acc(code: str) -> str:  # subcontul 1C (713.3 / 534.6) dacă există în plan, altfel contul sintetic (713 / 534)
        while code not in codes and "." in code:
            code = code.rsplit(".", 1)[0]
        return code

    try:
        specs = [LineSpec(debit=acc(ln["expense_account"]), credit=acc(ln["tax_account"]), amount=Decimal(ln["to_pay"]),
                          description=f"Taxe locale {d.semester}/{d.year}, rând {ln['code']}") for ln in d.lines if Decimal(ln["to_pay"]) > 0]
        if not specs:
            raise PostingError("Nicio sumă de plată de înregistrat")
        if d.document_id is None:
            doc = new_document(db, ctx.organization_id, f"TL-{d.year}-S{d.semester}", d.doc_date, ctx.user.id, None, d.total)
            d.document_id = doc.id
        post_document(db, organization_id=ctx.organization_id, document_id=d.document_id, lines=line_inputs(db, ctx.organization_id, specs, d.doc_date),
                      user_id=ctx.user.id, rule_refs=["localtax.fee_doc"])
    except PostingError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e)) from e
    d.posted = True
    write_audit(db, action="post", entity="local_fee_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"total": str(d.total)})
    db.commit()
    return _fee_out(d)


@router.post("/fee-docs/{doc_id}/unpost")
def unpost_fee_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    from app.posting.engine import PostingError, unpost_document

    ctx.require(POSTING_ROLES)
    d = _fee_get(db, ctx, doc_id)
    if d.posted and d.document_id:
        try:
            unpost_document(db, organization_id=ctx.organization_id, document_id=d.document_id, user_id=ctx.user.id)
        except PostingError as e:
            db.rollback()
            raise HTTPException(status_code=422, detail=str(e)) from e
    d.posted = False
    write_audit(db, action="unpost", entity="local_fee_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return _fee_out(d)


@router.delete("/fee-docs/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_fee_doc(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    d = _fee_get(db, ctx, doc_id)
    if d.posted:
        raise HTTPException(status_code=409, detail="Documentul este înregistrat; anulează înregistrarea întâi")
    write_audit(db, action="delete", entity="local_fee_docs", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values=_fee_out(d))
    db.delete(d)
    db.commit()
