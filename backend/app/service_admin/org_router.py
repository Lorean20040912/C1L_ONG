"""Informații despre organizație, parametri de contabilizare, setări personale, directoare, căutare globală (1C cap. 3, 12.1)."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, USER_ADMIN_ROLES, OrgContext, get_org_context
from app.auth.models import OrganizationMember
from app.catalogs.models import Account, Counterparty
from app.core.db import get_db
from app.core.iban import MD_BANKS
from app.core.enums import EntityType
from app.documents.models import Document
from app.grants.models import Grant
from app.payroll.models import Person
from app.service_admin.models import (
    AccountingParams,
    ContactInfo,
    ContactInfoType,
    DirectoryItem,
    ExtraPropertyDef,
    ExtraPropertyValue,
    OrganizationProfile,
    UserPref,
)
from app.stocks.models import StockItem
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}", tags=["setări L8"])

LEGAL_FORMS = {
    "srl": ["Societate cu răspundere limitată (SRL)"],
    "sa": ["Societate pe acțiuni (SA)"],
    "ii": ["Întreprindere individuală (ÎI)", "Gospodărie țărănească (GȚ)"],
    "gt": ["Gospodărie țărănească (GȚ)"],
    "ngo_association": ["Asociație obștească", "Asociație obștească (organizație necomercială)"],
    "ngo_foundation": ["Fundație", "Instituție privată"],
    "ngo_other": ["Altă organizație necomercială", "Partid / sindicat / cult religios"],
    "other": ["Altă formă organizatorică"],
}


def _is_ngo(org: Organization) -> bool:
    return org.entity_type.value.startswith("ngo")


def _check_owner(db: Session, ctx: OrgContext, kind: str, owner_id: uuid.UUID) -> None:
    model = {"organization": Organization, "counterparty": Counterparty, "person": Person, "grant": Grant}.get(kind)
    if model is None:
        raise HTTPException(422, "Tip de obiect necunoscut")
    if kind == "organization":
        ok = owner_id == ctx.organization_id
    else:
        ok = db.scalar(select(model.id).where(model.id == owner_id, model.organization_id == ctx.organization_id))
    if not ok:
        raise HTTPException(404, "Obiectul nu aparține organizației")


# ───────────── 3.1 informații despre organizație ─────────────


class OrgInfo(BaseModel):
    name: str
    idno: str
    entity_type: str
    legal_form: str | None = None
    ngo_category: str | None = Field(default=None, max_length=1)
    vat_code: str | None = None
    vat_payer_from: date | None = None
    base_currency: str | None = Field(default="MDL", min_length=3, max_length=3)
    cuiio: str | None = None
    cfoj: str | None = None
    cfp: str | None = None
    cuatm: str | None = None
    caem: str | None = None
    cnas_code: str | None = None
    sfs_office: str | None = None
    director_name: str | None = None
    chief_accountant_name: str | None = None
    short_name: str | None = None
    legal_address: str | None = None
    actual_address: str | None = None
    phone: str | None = None
    email: str | None = None
    website: str | None = None
    registration_date: date | None = None
    registration_number: str | None = None
    registration_authority: str | None = None
    main_bank_account: str | None = None
    legal_forms: list[str] = []


ORG_FIELDS = ["name", "legal_form", "ngo_category", "vat_code", "vat_payer_from", "base_currency", "cuiio", "cfoj",
              "cfp", "cuatm", "caem", "cnas_code", "sfs_office", "director_name", "chief_accountant_name"]  # fmt: skip
PROFILE_FIELDS = ["short_name", "legal_address", "actual_address", "phone", "email", "website", "registration_date",
                  "registration_number", "registration_authority", "main_bank_account"]  # fmt: skip


def _info(db: Session, org: Organization) -> OrgInfo:
    prof = db.get(OrganizationProfile, org.id)
    data = {f: getattr(org, f) for f in ORG_FIELDS}
    data.update({f: getattr(prof, f) if prof else None for f in PROFILE_FIELDS})
    return OrgInfo(idno=org.idno, entity_type=org.entity_type.value, legal_forms=LEGAL_FORMS.get(org.entity_type.value, []), **data)


@router.get("/info", response_model=OrgInfo)
def get_info(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> OrgInfo:
    """Rechizitele organizației (forma organizatorică, coduri, adrese, contacte)."""
    return _info(db, db.get(Organization, ctx.organization_id))


@router.put("/info", response_model=OrgInfo)
def put_info(body: OrgInfo, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> OrgInfo:
    ctx.require(ADMIN_ROLES)
    org = db.get(Organization, ctx.organization_id)
    if not body.name.strip():
        raise HTTPException(422, "Denumirea este obligatorie")
    if body.ngo_category and not _is_ngo(org):
        raise HTTPException(422, "Categoria ONG se completează doar pentru organizații necomerciale")
    if body.legal_form and body.legal_form not in LEGAL_FORMS.get(org.entity_type.value, []) and body.legal_form != org.legal_form:
        raise HTTPException(422, "Forma organizatorică nu corespunde tipului organizației")
    old = _info(db, org).model_dump(mode="json", exclude={"legal_forms"})
    for f in ORG_FIELDS:
        setattr(org, f, getattr(body, f))
    prof = db.get(OrganizationProfile, org.id) or OrganizationProfile(organization_id=org.id)
    db.add(prof)
    for f in PROFILE_FIELDS:
        setattr(prof, f, getattr(body, f))
    prof.updated_by, prof.updated_at = ctx.user.id, datetime.utcnow()
    db.flush()
    new = _info(db, org).model_dump(mode="json", exclude={"legal_forms"})
    write_audit(db, action="update", entity="organization_info", entity_id=org.id, organization_id=org.id,
                user_id=ctx.user.id, old_values=old, new_values=new)  # fmt: skip
    db.commit()
    return _info(db, org)


# ───────────── 12.1.2 tipuri de informații de contact ─────────────

DEFAULT_CONTACT_TYPES = [("Adresă juridică", "address"), ("Adresă actuală", "address"), ("Telefon", "phone"),
                         ("E-mail", "email"), ("Pagină web", "web")]  # fmt: skip
CONTACT_KINDS = {"address", "phone", "email", "web", "other"}


class ContactTypeIn(BaseModel):
    name: str = Field(min_length=1)
    kind: str
    is_active: bool = True


class ContactTypeOut(ContactTypeIn):
    id: uuid.UUID


@router.get("/contact-info-types", response_model=list[ContactTypeOut])
def list_contact_types(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[ContactInfoType]:
    q = select(ContactInfoType).where(ContactInfoType.organization_id == ctx.organization_id).order_by(ContactInfoType.name)
    rows = list(db.scalars(q))
    if not rows:
        for name, kind in DEFAULT_CONTACT_TYPES:
            db.add(ContactInfoType(organization_id=ctx.organization_id, name=name, kind=kind))
        db.commit()
        rows = list(db.scalars(q))
    return rows


@router.post("/contact-info-types", response_model=ContactTypeOut, status_code=201)
def add_contact_type(body: ContactTypeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    if body.kind not in CONTACT_KINDS:
        raise HTTPException(422, "Tip necunoscut")
    if db.scalar(select(ContactInfoType.id).where(ContactInfoType.organization_id == ctx.organization_id, ContactInfoType.name == body.name)):
        raise HTTPException(409, "Tipul există deja")
    row = ContactInfoType(organization_id=ctx.organization_id, **body.model_dump())
    db.add(row)
    db.flush()
    write_audit(db, action="create", entity="contact_info_types", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=body.model_dump())  # fmt: skip
    db.commit()
    return row


@router.put("/contact-info-types/{type_id}", response_model=ContactTypeOut)
def edit_contact_type(type_id: uuid.UUID, body: ContactTypeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    row = db.scalar(select(ContactInfoType).where(ContactInfoType.id == type_id, ContactInfoType.organization_id == ctx.organization_id))
    if row is None:
        raise HTTPException(404, "Tipul nu a fost găsit")
    if body.kind not in CONTACT_KINDS:
        raise HTTPException(422, "Tip necunoscut")
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    write_audit(db, action="update", entity="contact_info_types", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=body.model_dump())  # fmt: skip
    db.commit()
    return row


class ContactIn(BaseModel):
    owner_kind: str
    owner_id: uuid.UUID
    type_id: uuid.UUID
    value: str = Field(min_length=1)
    note: str | None = None


class ContactOut(ContactIn):
    id: uuid.UUID
    type_name: str | None = None


@router.get("/contact-infos", response_model=list[ContactOut])
def list_contacts(owner_kind: str, owner_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    _check_owner(db, ctx, owner_kind, owner_id)
    rows = db.execute(
        select(ContactInfo, ContactInfoType.name).join(ContactInfoType, ContactInfoType.id == ContactInfo.type_id)
        .where(ContactInfo.organization_id == ctx.organization_id, ContactInfo.owner_kind == owner_kind, ContactInfo.owner_id == owner_id)
    ).all()  # fmt: skip
    return [ContactOut(id=c.id, owner_kind=c.owner_kind, owner_id=c.owner_id, type_id=c.type_id, value=c.value, note=c.note, type_name=n) for c, n in rows]


@router.post("/contact-infos", response_model=ContactOut, status_code=201)
def add_contact(body: ContactIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    _check_owner(db, ctx, body.owner_kind, body.owner_id)
    t = db.scalar(select(ContactInfoType).where(ContactInfoType.id == body.type_id, ContactInfoType.organization_id == ctx.organization_id))
    if t is None:
        raise HTTPException(422, "Tipul de contact nu aparține organizației")
    if t.kind == "email" and "@" not in body.value:
        raise HTTPException(422, "Adresă de e-mail invalidă")
    row = ContactInfo(organization_id=ctx.organization_id, **body.model_dump())
    db.add(row)
    db.flush()
    write_audit(db, action="create", entity="contact_infos", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return ContactOut(id=row.id, **body.model_dump(), type_name=t.name)


@router.delete("/contact-infos/{contact_id}", status_code=204)
def delete_contact(contact_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    row = db.scalar(select(ContactInfo).where(ContactInfo.id == contact_id, ContactInfo.organization_id == ctx.organization_id))
    if row is None:
        raise HTTPException(404, "Contactul nu a fost găsit")
    write_audit(db, action="delete", entity="contact_infos", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values={"value": row.value})  # fmt: skip
    db.delete(row)
    db.commit()


# ───────────── 12.1.3 rechizite și informații suplimentare ─────────────

PROP_TARGETS = {"organization", "counterparty", "person", "grant"}
PROP_TYPES = {"text", "number", "date", "bool"}


class PropDefIn(BaseModel):
    target: str
    name: str = Field(min_length=1)
    value_type: str = "text"
    is_active: bool = True


class PropDefOut(PropDefIn):
    id: uuid.UUID


@router.get("/extra-properties/defs", response_model=list[PropDefOut])
def list_prop_defs(target: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(ExtraPropertyDef).where(ExtraPropertyDef.organization_id == ctx.organization_id).order_by(ExtraPropertyDef.target, ExtraPropertyDef.name)
    if target:
        q = q.where(ExtraPropertyDef.target == target)
    return list(db.scalars(q))


@router.post("/extra-properties/defs", response_model=PropDefOut, status_code=201)
def add_prop_def(body: PropDefIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    if body.target not in PROP_TARGETS or body.value_type not in PROP_TYPES:
        raise HTTPException(422, "Obiect sau tip necunoscut")
    if db.scalar(select(ExtraPropertyDef.id).where(ExtraPropertyDef.organization_id == ctx.organization_id,
                 ExtraPropertyDef.target == body.target, ExtraPropertyDef.name == body.name)):  # fmt: skip
        raise HTTPException(409, "Rechizitul există deja")
    row = ExtraPropertyDef(organization_id=ctx.organization_id, **body.model_dump())
    db.add(row)
    db.flush()
    write_audit(db, action="create", entity="extra_property_defs", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=body.model_dump())  # fmt: skip
    db.commit()
    return row


@router.delete("/extra-properties/defs/{def_id}", status_code=204)
def delete_prop_def(def_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    row = db.scalar(select(ExtraPropertyDef).where(ExtraPropertyDef.id == def_id, ExtraPropertyDef.organization_id == ctx.organization_id))
    if row is None:
        raise HTTPException(404, "Rechizitul nu a fost găsit")
    write_audit(db, action="delete", entity="extra_property_defs", entity_id=row.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values={"name": row.name})  # fmt: skip
    db.delete(row)
    db.commit()


def _valid_value(value_type: str, value: str | None) -> bool:
    if value in (None, ""):
        return True
    try:
        if value_type == "number":
            Decimal(value)
        elif value_type == "date":
            date.fromisoformat(value)
        elif value_type == "bool":
            return value in ("true", "false")
    except Exception:  # noqa: BLE001
        return False
    return True


@router.get("/extra-properties/{target}/{owner_id}")
def get_prop_values(target: str, owner_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    _check_owner(db, ctx, target, owner_id)
    defs = list(db.scalars(select(ExtraPropertyDef).where(ExtraPropertyDef.organization_id == ctx.organization_id,
                ExtraPropertyDef.target == target, ExtraPropertyDef.is_active).order_by(ExtraPropertyDef.name)))  # fmt: skip
    vals = {v.def_id: v.value for v in db.scalars(select(ExtraPropertyValue).where(
        ExtraPropertyValue.organization_id == ctx.organization_id, ExtraPropertyValue.owner_id == owner_id))}  # fmt: skip
    return [{"def_id": str(d.id), "name": d.name, "value_type": d.value_type, "value": vals.get(d.id)} for d in defs]


class PropValuesIn(BaseModel):
    values: dict[uuid.UUID, str | None]


@router.put("/extra-properties/{target}/{owner_id}")
def put_prop_values(target: str, owner_id: uuid.UUID, body: PropValuesIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(ADMIN_ROLES)
    _check_owner(db, ctx, target, owner_id)
    defs = {d.id: d for d in db.scalars(select(ExtraPropertyDef).where(
        ExtraPropertyDef.organization_id == ctx.organization_id, ExtraPropertyDef.target == target))}  # fmt: skip
    for def_id, value in body.values.items():
        d = defs.get(def_id)
        if d is None:
            raise HTTPException(422, "Rechizit necunoscut pentru acest obiect")
        if not _valid_value(d.value_type, value):
            raise HTTPException(422, f"Valoare invalidă pentru „{d.name}” ({d.value_type})")
        row = db.scalar(select(ExtraPropertyValue).where(ExtraPropertyValue.def_id == def_id, ExtraPropertyValue.owner_id == owner_id))
        if row is None:
            db.add(ExtraPropertyValue(organization_id=ctx.organization_id, def_id=def_id, owner_id=owner_id, value=value))
        else:
            row.value = value
    write_audit(db, action="update", entity="extra_property_values", entity_id=owner_id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={str(k): v for k, v in body.values.items()})  # fmt: skip
    db.commit()
    return get_prop_values(target, owner_id, ctx, db)


# ───────────── 3.2 / 3.3 funcționalitate (opțiuni) și parametri de contabilizare ─────────────

OPTION_LABELS = {
    "use_projects": "Proiecte / granturi (surse țintă)",
    "use_currency": "Operațiuni în valută",
    "use_vat": "TVA",
    "use_stocks": "Stocuri și materiale",
    "use_payroll": "Salarii și personal",
    "use_fixed_assets": "Mijloace fixe",
    "use_cash": "Casa (numerar)",
    "use_advance_reports": "Deconturi de avans",
    "use_sales": "Vânzări (facturi emise)",
    "use_economic_activity": "Activitate economică (pe lângă cea necomercială)",
}


def default_options(entity_type: EntityType) -> dict[str, bool]:
    ngo = entity_type.value.startswith("ngo")
    commercial = entity_type.value in ("srl", "sa", "ii", "gt", "other")
    return {
        "use_projects": ngo,
        "use_currency": ngo,
        "use_vat": commercial,
        "use_stocks": True,
        "use_payroll": True,
        "use_fixed_assets": True,
        "use_cash": True,
        "use_advance_reports": True,
        "use_sales": commercial,
        "use_economic_activity": False,
    }


PARAM_DEFAULTS = {
    "amount_decimals": 2,
    "quantity_decimals": 3,
    "rate_decimals": 4,
    "currency_rate_source": "bnm",
    "stock_valuation": "average",
    "depreciation_method": "linear",
    "post_on_save": False,
    "numbering_reset": "year",
    "document_number_prefix": "",
    "allow_negative_stock": False,
    "require_project_on_special_purpose": True,
    "default_vat_rate": 20,
    "show_zero_balances": False,
    "rounding": "commercial",
}
PARAM_CHOICES = {
    "currency_rate_source": {"bnm", "manual"},
    "stock_valuation": {"fifo", "average", "specific"},
    "depreciation_method": {"linear", "declining", "production"},
    "numbering_reset": {"year", "month", "never"},
    "rounding": {"commercial", "down", "up"},
    "default_vat_rate": {0, 6, 8, 12, 20},
}
PARAM_RANGES = {"amount_decimals": (0, 4), "quantity_decimals": (0, 6), "rate_decimals": (2, 6)}
PARAM_BOOLS = {"post_on_save", "allow_negative_stock", "require_project_on_special_purpose", "show_zero_balances"}


class ParamsOut(BaseModel):
    params: dict
    options: dict[str, bool]
    option_labels: dict[str, str]
    defaults: dict
    entity_type: str


class ParamsIn(BaseModel):
    params: dict = {}
    options: dict[str, bool] = {}


def effective_params(db: Session, organization_id: uuid.UUID) -> tuple[dict, dict]:
    org = db.get(Organization, organization_id)
    row = db.get(AccountingParams, organization_id)
    params = {**PARAM_DEFAULTS, **(row.params if row else {})}
    options = {**default_options(org.entity_type), **(row.options if row else {})}
    return params, options


@router.get("/accounting-params", response_model=ParamsOut)
def get_params(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ParamsOut:
    org = db.get(Organization, ctx.organization_id)
    params, options = effective_params(db, ctx.organization_id)
    return ParamsOut(params=params, options=options, option_labels=OPTION_LABELS, defaults=PARAM_DEFAULTS, entity_type=org.entity_type.value)


@router.put("/accounting-params", response_model=ParamsOut)
def put_params(body: ParamsIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ParamsOut:
    ctx.require(ADMIN_ROLES)
    for key, value in body.params.items():
        if key not in PARAM_DEFAULTS:
            raise HTTPException(422, f"Parametru necunoscut: {key}")
        if key in PARAM_BOOLS and not isinstance(value, bool):
            raise HTTPException(422, f"{key}: da / nu")
        if key in PARAM_CHOICES and value not in PARAM_CHOICES[key]:
            raise HTTPException(422, f"{key}: valoare nepermisă")
        if key in PARAM_RANGES:
            lo, hi = PARAM_RANGES[key]
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                raise HTTPException(422, f"{key}: întreg între {lo} și {hi}")
        if key == "document_number_prefix" and (not isinstance(value, str) or len(value) > 10):
            raise HTTPException(422, "Prefixul numerelor de document: cel mult 10 caractere")
    unknown = set(body.options) - set(OPTION_LABELS)
    if unknown:
        raise HTTPException(422, f"Opțiune necunoscută: {', '.join(sorted(unknown))}")
    row = db.get(AccountingParams, ctx.organization_id)
    old = {"params": row.params, "options": row.options} if row else None
    if row is None:
        row = AccountingParams(organization_id=ctx.organization_id, params={}, options={})
        db.add(row)
    row.params = {**(row.params or {}), **body.params}
    row.options = {**(row.options or {}), **body.options}
    row.updated_by, row.updated_at = ctx.user.id, datetime.utcnow()
    write_audit(db, action="update", entity="accounting_params", entity_id=ctx.organization_id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values=old, new_values={"params": row.params, "options": row.options})  # fmt: skip
    db.commit()
    return get_params(ctx, db)


# ───────────── 3.8 / 12.3.2 setări personale ─────────────

PREF_SCOPES = {"general", "columns", "filters", "defaults"}


class PrefIn(BaseModel):
    value: dict | list | str | int | bool | None = None


def _pref_query(ctx: OrgContext, user_id: uuid.UUID, scope: str | None):
    q = select(UserPref).where(UserPref.user_id == user_id, or_(UserPref.organization_id == ctx.organization_id, UserPref.organization_id.is_(None)))
    return q.where(UserPref.scope == scope) if scope else q


@router.get("/prefs")
def my_prefs(scope: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    return [{"scope": p.scope, "key": p.key, "value": p.value} for p in db.scalars(_pref_query(ctx, ctx.user.id, scope).order_by(UserPref.scope, UserPref.key))]


def _set_pref(db: Session, ctx: OrgContext, user_id: uuid.UUID, scope: str, key: str, value) -> None:
    if scope not in PREF_SCOPES or not key or len(key) > 120:
        raise HTTPException(422, "Scop sau cheie invalidă")
    row = db.scalar(select(UserPref).where(UserPref.user_id == user_id, UserPref.organization_id == ctx.organization_id,
                    UserPref.scope == scope, UserPref.key == key))  # fmt: skip
    if row is None:
        db.add(UserPref(user_id=user_id, organization_id=ctx.organization_id, scope=scope, key=key, value=value))
    else:
        row.value, row.updated_at = value, datetime.utcnow()


@router.put("/prefs/{scope}/{key:path}")
def set_my_pref(scope: str, key: str, body: PrefIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    _set_pref(db, ctx, ctx.user.id, scope, key, body.value)
    db.commit()
    return {"scope": scope, "key": key, "value": body.value}


@router.delete("/prefs/{scope}/{key:path}", status_code=204)
def reset_my_pref(scope: str, key: str, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    row = db.scalar(select(UserPref).where(UserPref.user_id == ctx.user.id, UserPref.organization_id == ctx.organization_id,
                    UserPref.scope == scope, UserPref.key == key))  # fmt: skip
    if row:
        db.delete(row)
        db.commit()


def _member_of(db: Session, ctx: OrgContext, user_id: uuid.UUID) -> None:
    if not db.scalar(select(OrganizationMember.id).where(OrganizationMember.organization_id == ctx.organization_id, OrganizationMember.user_id == user_id)):
        raise HTTPException(404, "Utilizatorul nu face parte din organizație")


@router.get("/users/{user_id}/prefs")
def user_prefs(user_id: uuid.UUID, scope: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    """12.3.2: administratorul vede setările altui utilizator."""
    ctx.require(USER_ADMIN_ROLES)
    _member_of(db, ctx, user_id)
    return [{"scope": p.scope, "key": p.key, "value": p.value} for p in db.scalars(_pref_query(ctx, user_id, scope))]


@router.put("/users/{user_id}/prefs/{scope}/{key:path}")
def set_user_pref(user_id: uuid.UUID, scope: str, key: str, body: PrefIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(USER_ADMIN_ROLES)
    _member_of(db, ctx, user_id)
    _set_pref(db, ctx, user_id, scope, key, body.value)
    write_audit(db, action="update", entity="user_prefs", entity_id=user_id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"scope": scope, "key": key})  # fmt: skip
    db.commit()
    return {"scope": scope, "key": key, "value": body.value}


# ───────────── 3.6 directoare ─────────────

CATALOGS = {  # directoare cu tabel propriu: (model, etichetă)
    "counterparties": (Counterparty, "Contrapartide"),
    "persons": (Person, "Persoane fizice"),
    "grants": (Grant, "Proiecte / granturi"),
    "stock_items": (StockItem, "Materiale și bunuri"),
    "accounts": (Account, "Plan de conturi"),
}
SIMPLE_DIRECTORIES = {
    "units": ("Unități de măsură", [("buc", "bucată"), ("kg", "kilogram"), ("l", "litru"), ("m", "metru"), ("m2", "metru pătrat"), ("m3", "metru cub"), ("ora", "oră"), ("set", "set")]),
    "positions": ("Funcții", [("director", "Director"), ("contabil-sef", "Contabil-șef"), ("contabil", "Contabil")]),
    "banks": ("Bănci", [(bic, name) for name, bic in MD_BANKS.values()]),
    "contract_kinds": ("Tipuri de contracte", [("furnizare", "Furnizare"), ("prestari", "Prestări servicii"), ("grant", "Acord de grant")]),
}


class DirIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1)
    attrs: dict | None = None
    is_active: bool = True


class DirOut(DirIn):
    id: uuid.UUID


@router.get("/directories")
def list_directories(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    out = []
    for code, (model, label) in CATALOGS.items():
        n = db.scalar(select(func.count()).select_from(model).where(model.organization_id == ctx.organization_id))
        if code == "grants" and not n and not _is_ngo(db.get(Organization, ctx.organization_id)):
            continue  # proiectele / granturile sunt pentru ONG; la SRL fără granturi nu se arată
        out.append({"code": code, "name": label, "count": n, "editable": False})
    for code, (label, _) in SIMPLE_DIRECTORIES.items():
        n = db.scalar(select(func.count()).select_from(DirectoryItem).where(DirectoryItem.organization_id == ctx.organization_id, DirectoryItem.directory == code))
        out.append({"code": code, "name": label, "count": n, "editable": True})
    return out


@router.get("/directories/{directory}/items", response_model=list[DirOut])
def list_dir_items(directory: str, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    if directory not in SIMPLE_DIRECTORIES:
        raise HTTPException(404, "Directorul nu a fost găsit sau are ecran propriu")
    q = select(DirectoryItem).where(DirectoryItem.organization_id == ctx.organization_id, DirectoryItem.directory == directory).order_by(DirectoryItem.code)
    rows = list(db.scalars(q))
    if not rows:
        for code, name in SIMPLE_DIRECTORIES[directory][1]:
            db.add(DirectoryItem(organization_id=ctx.organization_id, directory=directory, code=code, name=name))
        db.commit()
        rows = list(db.scalars(q))
    return rows


@router.post("/directories/{directory}/items", response_model=DirOut, status_code=201)
def add_dir_item(directory: str, body: DirIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    if directory not in SIMPLE_DIRECTORIES:
        raise HTTPException(404, "Directorul nu a fost găsit")
    if db.scalar(select(DirectoryItem.id).where(DirectoryItem.organization_id == ctx.organization_id, DirectoryItem.directory == directory, DirectoryItem.code == body.code)):
        raise HTTPException(409, "Codul există deja în director")
    row = DirectoryItem(organization_id=ctx.organization_id, directory=directory, **body.model_dump())
    db.add(row)
    db.flush()
    write_audit(db, action="create", entity="directory_items", entity_id=row.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"directory": directory, **body.model_dump()})  # fmt: skip
    db.commit()
    return row


@router.put("/directories/{directory}/items/{item_id}", response_model=DirOut)
def edit_dir_item(directory: str, item_id: uuid.UUID, body: DirIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    row = db.scalar(select(DirectoryItem).where(DirectoryItem.id == item_id, DirectoryItem.organization_id == ctx.organization_id, DirectoryItem.directory == directory))
    if row is None:
        raise HTTPException(404, "Elementul nu a fost găsit")
    clash = db.scalar(select(DirectoryItem.id).where(DirectoryItem.organization_id == ctx.organization_id, DirectoryItem.directory == directory,
                      DirectoryItem.code == body.code, DirectoryItem.id != item_id))  # fmt: skip
    if clash:
        raise HTTPException(409, "Codul există deja în director")
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    write_audit(db, action="update", entity="directory_items", entity_id=row.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump())
    db.commit()
    return row


# ───────────── UX: căutare globală ─────────────


@router.get("/search")
def global_search(q: str = Query(min_length=2, max_length=80), limit: int = Query(8, ge=1, le=25),
                  ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    """Căutare unică în contrapartide, conturi, documente, granturi, persoane, materiale."""
    like = f"%{q.replace('%', '').replace('_', '')}%"
    org = ctx.organization_id
    out: list[dict] = []

    def add(kind: str, label: str, rows, make):
        for r in rows:
            out.append({"kind": kind, "group": label, **make(r)})

    add("counterparties", "Contrapartide", db.scalars(select(Counterparty).where(Counterparty.organization_id == org, or_(Counterparty.name.ilike(like), Counterparty.idno.ilike(like))).order_by(Counterparty.name).limit(limit)),
        lambda r: {"id": str(r.id), "title": r.name, "subtitle": r.idno})  # fmt: skip
    add("accounts", "Conturi", db.scalars(select(Account).where(Account.organization_id == org, or_(Account.code.ilike(like), Account.name.ilike(like))).order_by(Account.code).limit(limit)),
        lambda r: {"id": str(r.id), "title": f"{r.code} — {r.name}", "subtitle": None})  # fmt: skip
    add("documents", "Documente", db.scalars(select(Document).where(Document.organization_id == org, Document.deletion_mark.is_not(True), or_(Document.doc_number.ilike(like), Document.file_name.ilike(like))).order_by(Document.doc_date.desc().nullslast()).limit(limit)),
        lambda r: {"id": str(r.id), "title": f"{r.type.value if r.type else 'document'} nr. {r.doc_number or '—'}", "subtitle": str(r.doc_date or ""), "doc_type": r.type.value if r.type else None})  # fmt: skip
    add("grants", "Proiecte / granturi", db.scalars(select(Grant).where(Grant.organization_id == org, or_(Grant.code.ilike(like), Grant.title.ilike(like))).order_by(Grant.code).limit(limit)),
        lambda r: {"id": str(r.id), "title": f"{r.code} — {r.title}", "subtitle": None})  # fmt: skip
    add("persons", "Persoane", db.scalars(select(Person).where(Person.organization_id == org, Person.full_name.ilike(like)).order_by(Person.full_name).limit(limit)),
        lambda r: {"id": str(r.id), "title": r.full_name, "subtitle": None})  # fmt: skip
    add("stock_items", "Materiale", db.scalars(select(StockItem).where(StockItem.organization_id == org, or_(StockItem.code.ilike(like), StockItem.name.ilike(like))).order_by(StockItem.name).limit(limit)),
        lambda r: {"id": str(r.id), "title": f"{r.code} — {r.name}", "subtitle": r.unit})  # fmt: skip
    return out
