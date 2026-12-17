"""Lotul L2: fișa contrapartidei, conturi bancare, acorduri, setări de decontare, documente de achiziții / vânzări,
solduri, avansuri, act de verificare / inventariere."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import extract, func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account, Counterparty
from app.core import iban as ib
from app.core.db import get_db
from app.core.enums import DocumentType
from app.documents.models import Document, Invoice, InvoiceLine
from app.grants.models import BudgetLine, CostItem, Grant
from app.l2 import service
from app.l2.models import CounterpartyAgreement, CounterpartyBankAccount, L2Document, L2DocumentLine, L2Settings
from app.posting.engine import PostingError, post_document, unpost_document
from app.posting.router import http_error
from app.l2.vat_register import clear_register, replace_register
from app.sales.models import SalesInvoice, SalesInvoiceLine

router = APIRouter(prefix="/organizations/{organization_id}/l2", tags=["achiziții și vânzări (L2)"])


def _422(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, msg)


def _404(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, msg)


def _audit(db: Session, ctx: OrgContext, action: str, entity: str, entity_id, **vals) -> None:
    write_audit(db, action=action, entity=entity, entity_id=entity_id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=vals or None)  # fmt: skip


def _owned(db: Session, model, org_id: uuid.UUID, ids: set, label: str) -> None:
    ids = {i for i in ids if i}
    if not ids:
        return
    found = set(db.scalars(select(model.id).where(model.id.in_(ids), model.organization_id == org_id)))
    if found != ids:
        raise _422(f"{label}: valoare care nu aparține organizației")


def _owned_grants(db: Session, org_id: uuid.UUID, ids: set) -> None:
    ids = {i for i in ids if i}
    if ids and set(db.scalars(select(Grant.id).where(Grant.id.in_(ids), Grant.organization_id == org_id))) != ids:
        raise _422("Grantul nu aparține organizației")


# ───────────────────────── meta și setări ─────────────────────────


@router.get("/meta")
def meta(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return {
        "kinds": [{"kind": k, **v} for k, v in service.KINDS.items()],
        "account_keys": [{"key": k, "label": lbl, "default": d} for k, (lbl, d) in service.ACCOUNT_KEYS.items()],
        "settings": service.get_settings(db, ctx.organization_id),
        "agreement_kinds": ["supplier", "customer", "commission_agent", "commission_principal", "other"],
    }


class SettingsIn(BaseModel):
    accounts: dict[str, str]


@router.get("/settings")
def get_settings(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return {"accounts": service.get_settings(db, ctx.organization_id)}


@router.put("/settings")
def put_settings(body: SettingsIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Setarea conturilor de decontare (cod de cont din planul organizației)."""
    ctx.require(ADMIN_ROLES)
    clean: dict[str, str] = {}
    for key, code in body.accounts.items():
        if key not in service.ACCOUNT_KEYS:
            raise _422(f"Cheie necunoscută: {key}")
        code = code.strip()
        if not code:
            continue
        if db.scalar(select(Account.id).where(Account.organization_id == ctx.organization_id, Account.code == code)) is None:
            raise _422(f"Contul {code} nu există în planul de conturi")
        clean[key] = code
    row = db.scalar(select(L2Settings).where(L2Settings.organization_id == ctx.organization_id))
    if row is None:
        db.add(L2Settings(organization_id=ctx.organization_id, settlement_accounts=clean))
    else:
        row.settlement_accounts = clean
    _audit(db, ctx, "update", "l2_settings", None, accounts=clean)
    db.commit()
    return {"accounts": service.get_settings(db, ctx.organization_id)}


# ───────────────────────── contrapartide (fișa completă) ─────────────────────────


class CounterpartyCard(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    idno: str | None = Field(default=None, pattern=r"^\d{13}$")
    vat_code: str | None = None
    address: str | None = None
    bank_code: str | None = None
    kind: str | None = Field(default=None, pattern=r"^(supplier|customer|both)$")
    director: str | None = None
    accountant: str | None = None
    phone: str | None = None
    email: str | None = None
    is_resident: bool | None = None
    country: str | None = Field(default=None, min_length=2, max_length=2)
    group_name: str | None = None
    notes: str | None = None
    is_active: bool | None = None


class QuickIn(BaseModel):
    name: str | None = None
    idno: str | None = Field(default=None, pattern=r"^\d{13}$")
    kind: str = "supplier"


class BankIn(BaseModel):
    iban: str = Field(min_length=15, max_length=40)
    bank_name: str | None = None
    bank_code: str | None = None
    currency: str = Field(default="MDL", min_length=3, max_length=3)
    is_main: bool = False
    is_active: bool = True
    purpose: str | None = Field(default=None, max_length=200, description="de ex. „Impozit pe venit — IFS Centru”")
    tax_kind: str | None = Field(default=None, pattern=r"^(income_tax|cnas|cnam|net_salary)$")

    def clean(self) -> dict:
        """IBAN verificat; banca se completează din IBAN dacă nu e scrisă."""
        if err := ib.error(self.iban):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, err)
        info = ib.info(self.iban)
        return {**self.model_dump(), "iban": info.iban, "currency": self.currency.upper(),
                "bank_name": self.bank_name or info.bank_name, "bank_code": self.bank_code or info.bic,
                "purpose": (self.purpose or "").strip() or None}  # fmt: skip


class BankOut(BankIn):
    id: uuid.UUID
    model_config = {"from_attributes": True}


class AgreementIn(BaseModel):
    number: str = Field(min_length=1)
    name: str | None = None
    agreement_date: date | None = None
    valid_until: date | None = None
    kind: str = Field(default="supplier", pattern=r"^(supplier|customer|commission_agent|commission_principal|other)$")
    currency: str = Field(default="MDL", min_length=3, max_length=3)
    conventional_units: bool = False
    uc_rate_basis: str = Field(default="payment_date", pattern=r"^(payment_date|document_date)$")
    uc_reference_rate: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=4)
    vat_included: bool = True
    grant_id: uuid.UUID | None = None
    accounts: dict[str, str] = {}
    is_default: bool = False
    is_active: bool = True
    notes: str | None = None


class AgreementOut(AgreementIn):
    id: uuid.UUID
    counterparty_id: uuid.UUID
    model_config = {"from_attributes": True}


def _cp(db: Session, ctx: OrgContext, cp_id: uuid.UUID) -> Counterparty:
    cp = db.scalar(select(Counterparty).where(Counterparty.id == cp_id, Counterparty.organization_id == ctx.organization_id))
    if cp is None:
        raise _404("Contrapartida nu a fost găsită")
    return cp


def _card(db: Session, cp: Counterparty) -> dict:
    banks = db.scalars(select(CounterpartyBankAccount).where(CounterpartyBankAccount.counterparty_id == cp.id)
                       .order_by(CounterpartyBankAccount.is_main.desc(), CounterpartyBankAccount.iban))  # fmt: skip
    ags = db.scalars(select(CounterpartyAgreement).where(CounterpartyAgreement.counterparty_id == cp.id)
                     .order_by(CounterpartyAgreement.agreement_date.desc().nulls_last()))  # fmt: skip
    return {
        "id": cp.id, "name": cp.name, "idno": cp.idno, "vat_code": cp.vat_code, "address": cp.address, "bank_code": cp.bank_code,
        "kind": cp.kind, "director": cp.director, "accountant": cp.accountant, "phone": cp.phone, "email": cp.email,
        "is_resident": cp.is_resident, "country": cp.country, "group_name": cp.group_name, "notes": cp.notes,
        "is_active": cp.is_active,
        "bank_accounts": [BankOut.model_validate(b).model_dump() | {"id": b.id} for b in banks],
        "agreements": [AgreementOut.model_validate(a).model_dump() | {"id": a.id, "counterparty_id": a.counterparty_id} for a in ags],
    }  # fmt: skip


@router.get("/counterparties/{cp_id}")
def get_card(cp_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return _card(db, _cp(db, ctx, cp_id))


@router.patch("/counterparties/{cp_id}")
def patch_card(cp_id: uuid.UUID, body: CounterpartyCard, ctx: OrgContext = Depends(get_org_context),
               db: Session = Depends(get_db)) -> dict:  # fmt: skip
    ctx.require(POSTING_ROLES)
    cp = _cp(db, ctx, cp_id)
    data = body.model_dump(exclude_unset=True)
    if "name" in data and not data["name"]:
        raise _422("Denumirea nu poate fi goală")
    if data.get("idno") and db.scalar(select(Counterparty.id).where(Counterparty.organization_id == ctx.organization_id,
                                                                     Counterparty.idno == data["idno"], Counterparty.id != cp.id)):  # fmt: skip
        raise HTTPException(status.HTTP_409_CONFLICT, "Contrapartida cu acest IDNO există deja")
    for k, v in data.items():
        setattr(cp, k, v)
    _audit(db, ctx, "update", "counterparties", cp.id, **{k: str(v) for k, v in data.items()})
    db.commit()
    return _card(db, cp)


@router.post("/counterparties/quick", status_code=status.HTTP_201_CREATED)
def quick_create(body: QuickIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Creare rapidă din formularul documentului: doar denumirea sau doar IDNO; dacă IDNO există, se întoarce contrapartida existentă."""
    ctx.require(POSTING_ROLES)
    if not body.name and not body.idno:
        raise _422("Indicați denumirea sau IDNO")
    if body.kind not in ("supplier", "customer", "both"):
        raise _422("Tip invalid (supplier / customer / both)")
    if body.idno:
        existing = db.scalar(select(Counterparty).where(Counterparty.organization_id == ctx.organization_id,
                                                        Counterparty.idno == body.idno))  # fmt: skip
        if existing:
            return {**_card(db, existing), "existing": True}
    from app.registry.service import lookup as registry_lookup

    info = registry_lookup(db, body.idno) if body.idno else None  # denumirea, adresa, conducătorul din registrul ASP
    name = body.name or (info.name if info else None) or f"IDNO {body.idno}"
    cp = Counterparty(organization_id=ctx.organization_id, name=name.strip(), idno=body.idno, kind=body.kind,
                      address=info.address if info else None,
                      director=info.director.title() if info and info.director else None)  # fmt: skip
    db.add(cp)
    db.flush()
    _audit(db, ctx, "create", "counterparties", cp.id, name=cp.name, quick=True)
    db.commit()
    return {**_card(db, cp), "existing": False}


@router.post("/counterparties/{cp_id}/bank-accounts", response_model=BankOut, status_code=status.HTTP_201_CREATED)
def add_bank(cp_id: uuid.UUID, body: BankIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    cp = _cp(db, ctx, cp_id)
    data = body.clean()
    iban = data["iban"]
    if db.scalar(select(CounterpartyBankAccount.id).where(CounterpartyBankAccount.counterparty_id == cp.id,
                                                          CounterpartyBankAccount.iban == iban)):  # fmt: skip
        raise HTTPException(status.HTTP_409_CONFLICT, "IBAN-ul există deja la această contrapartidă")
    others = list(db.scalars(select(CounterpartyBankAccount).where(CounterpartyBankAccount.counterparty_id == cp.id)))
    if body.is_main:
        for b in others:
            b.is_main = False
    data["is_main"] = body.is_main or not others  # primul cont devine principal
    row = CounterpartyBankAccount(organization_id=ctx.organization_id, counterparty_id=cp.id,
                                  **data)  # fmt: skip
    db.add(row)
    db.flush()
    _audit(db, ctx, "create", "counterparty_bank_accounts", row.id, iban=iban)
    db.commit()
    return row


def _bank(db: Session, ctx: OrgContext, cp_id: uuid.UUID, bank_id: uuid.UUID) -> CounterpartyBankAccount:
    _cp(db, ctx, cp_id)
    b = db.scalar(select(CounterpartyBankAccount).where(CounterpartyBankAccount.id == bank_id,
                                                        CounterpartyBankAccount.counterparty_id == cp_id,
                                                        CounterpartyBankAccount.organization_id == ctx.organization_id))  # fmt: skip
    if b is None:
        raise _404("Contul bancar nu a fost găsit")
    return b


@router.put("/counterparties/{cp_id}/bank-accounts/{bank_id}", response_model=BankOut)
def edit_bank(cp_id: uuid.UUID, bank_id: uuid.UUID, body: BankIn, ctx: OrgContext = Depends(get_org_context),
              db: Session = Depends(get_db)):  # fmt: skip
    ctx.require(POSTING_ROLES)
    b = _bank(db, ctx, cp_id, bank_id)
    data = body.clean()
    if db.scalar(select(CounterpartyBankAccount.id).where(CounterpartyBankAccount.counterparty_id == cp_id,
                                                          CounterpartyBankAccount.iban == data["iban"],
                                                          CounterpartyBankAccount.id != b.id)):  # fmt: skip
        raise HTTPException(status.HTTP_409_CONFLICT, "IBAN-ul există deja la această contrapartidă")
    if body.is_main:
        for o in db.scalars(select(CounterpartyBankAccount).where(CounterpartyBankAccount.counterparty_id == cp_id)):
            o.is_main = False
    for k, v in data.items():
        setattr(b, k, v)
    _audit(db, ctx, "update", "counterparty_bank_accounts", b.id)
    db.commit()
    return b


@router.delete("/counterparties/{cp_id}/bank-accounts/{bank_id}", status_code=204)
def delete_bank(cp_id: uuid.UUID, bank_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    b = _bank(db, ctx, cp_id, bank_id)
    db.delete(b)
    _audit(db, ctx, "delete", "counterparty_bank_accounts", b.id)
    db.commit()


# ───────────────────────── acorduri ─────────────────────────


def _validate_agreement(db: Session, ctx: OrgContext, body: AgreementIn) -> None:
    for key, code in body.accounts.items():
        if key not in service.AGREEMENT_KEYS:
            raise _422(f"Cont de decontare necunoscut: {key} (permise: {', '.join(service.AGREEMENT_KEYS)})")
        if code and db.scalar(select(Account.id).where(Account.organization_id == ctx.organization_id, Account.code == code)) is None:
            raise _422(f"Contul {code} nu există în planul de conturi")
    if body.conventional_units and body.currency == "MDL":
        raise _422("Unitățile convenționale se exprimă într-o valută (nu MDL)")
    if body.valid_until and body.agreement_date and body.valid_until < body.agreement_date:
        raise _422("Data de valabilitate e anterioară datei acordului")
    _owned_grants(db, ctx.organization_id, {body.grant_id})


def _agreement(db: Session, ctx: OrgContext, agreement_id: uuid.UUID) -> CounterpartyAgreement:
    a = db.scalar(select(CounterpartyAgreement).where(CounterpartyAgreement.id == agreement_id,
                                                      CounterpartyAgreement.organization_id == ctx.organization_id))  # fmt: skip
    if a is None:
        raise _404("Acordul nu a fost găsit")
    return a


def _only_default(db: Session, cp_id: uuid.UUID, keep: uuid.UUID) -> None:
    for o in db.scalars(select(CounterpartyAgreement).where(CounterpartyAgreement.counterparty_id == cp_id,
                                                            CounterpartyAgreement.id != keep)):  # fmt: skip
        o.is_default = False


@router.get("/counterparties/{cp_id}/agreements", response_model=list[AgreementOut])
def list_agreements(cp_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    _cp(db, ctx, cp_id)
    return list(db.scalars(select(CounterpartyAgreement).where(CounterpartyAgreement.counterparty_id == cp_id,
                                                               CounterpartyAgreement.organization_id == ctx.organization_id)
                           .order_by(CounterpartyAgreement.agreement_date.desc().nulls_last())))  # fmt: skip


@router.post("/counterparties/{cp_id}/agreements", response_model=AgreementOut, status_code=status.HTTP_201_CREATED)
def add_agreement(cp_id: uuid.UUID, body: AgreementIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _cp(db, ctx, cp_id)
    _validate_agreement(db, ctx, body)
    a = CounterpartyAgreement(organization_id=ctx.organization_id, counterparty_id=cp_id, **body.model_dump())
    db.add(a)
    db.flush()
    if a.is_default:
        _only_default(db, cp_id, a.id)
    _audit(db, ctx, "create", "counterparty_agreements", a.id, number=a.number)
    db.commit()
    return a


@router.put("/agreements/{agreement_id}", response_model=AgreementOut)
def edit_agreement(agreement_id: uuid.UUID, body: AgreementIn, ctx: OrgContext = Depends(get_org_context),
                   db: Session = Depends(get_db)):  # fmt: skip
    ctx.require(POSTING_ROLES)
    a = _agreement(db, ctx, agreement_id)
    _validate_agreement(db, ctx, body)
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    if a.is_default:
        _only_default(db, a.counterparty_id, a.id)
    _audit(db, ctx, "update", "counterparty_agreements", a.id)
    db.commit()
    return a


@router.delete("/agreements/{agreement_id}", status_code=204)
def delete_agreement(agreement_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    a = _agreement(db, ctx, agreement_id)
    if db.scalar(select(L2Document.id).where(L2Document.agreement_id == a.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Acordul e folosit în documente; dezactivați-l în loc să îl ștergeți")
    db.delete(a)
    _audit(db, ctx, "delete", "counterparty_agreements", a.id)
    db.commit()


class ConvertIn(BaseModel):
    amount: Decimal = Field(gt=0)
    rate: Decimal | None = Field(default=None, gt=0, description="cursul zilei (BNM); la u.c. cu curs fix se ia cel din acord")
    to: str = Field(default="mdl", pattern=r"^(mdl|currency)$")


@router.post("/agreements/{agreement_id}/convert")
def convert(agreement_id: uuid.UUID, body: ConvertIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Conversia sumei din valuta / u.c. a acordului în lei (sau invers)."""
    a = _agreement(db, ctx, agreement_id)
    rate = body.rate or a.uc_reference_rate
    if a.currency == "MDL":
        return {"currency": "MDL", "rate": Decimal(1), "result": body.amount}
    if rate is None:
        raise _422("Indicați cursul (acordul nu are curs de referință)")
    try:
        result = service.convert(body.amount, Decimal(rate), body.to)
    except PostingError as exc:
        raise http_error(exc) from None
    return {"currency": a.currency, "conventional_units": a.conventional_units, "uc_rate_basis": a.uc_rate_basis,
            "rate": Decimal(rate), "result": result}  # fmt: skip


# ───────────────────────── documente L2 ─────────────────────────


class LineIn(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    unit: str | None = Field(default=None, max_length=20)
    quantity: Decimal | None = Field(default=None, max_digits=12, decimal_places=3)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=4)
    amount: Decimal = Field(max_digits=15, decimal_places=2)
    vat_rate: Decimal = Field(default=Decimal(0), ge=0, le=100, max_digits=5, decimal_places=2)
    vat_deductible: bool = True
    vat_regime: str = Field(default="taxable", pattern=r"^(taxable|zero|exempt)$")
    account_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    budget_line_id: uuid.UUID | None = None
    cost_item_id: uuid.UUID | None = None
    revenue_type: str | None = Field(default=None, pattern=r"^(economic|organization)$")
    extra: dict = {}


class DocIn(BaseModel):
    kind: str | None = None
    doc_number: str | None = Field(default=None, max_length=30)
    doc_date: date
    counterparty_id: uuid.UUID | None = None
    agreement_id: uuid.UUID | None = None
    related_document_id: uuid.UUID | None = None
    currency: str = Field(default="MDL", min_length=3, max_length=3)
    exchange_rate: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=4)
    payload: dict = {}
    notes: str | None = Field(default=None, max_length=1000)
    lines: list[LineIn] = Field(default_factory=list)


def _next_number(db: Session, org_id: uuid.UUID, kind: str, d: date) -> str:
    n = db.scalar(select(func.count()).select_from(L2Document).join(Document, Document.id == L2Document.document_id)
                  .where(L2Document.organization_id == org_id, L2Document.kind == kind,
                         extract("year", Document.doc_date) == d.year)) or 0  # fmt: skip
    return f"{service.PREFIX[kind]}-{d.year}-{n + 1:04d}"


def _doc_out(db: Session, doc: Document, l2: L2Document) -> dict:
    net, vat = service.totals(l2)
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    return {
        "document_id": doc.id, "id": l2.id, "kind": l2.kind, "kind_label": service.KINDS[l2.kind]["label"],
        "posts": service.KINDS[l2.kind]["posts"], "doc_number": doc.doc_number, "doc_date": doc.doc_date,
        "counterparty_id": doc.counterparty_id, "counterparty_name": cp.name if cp else None,
        "agreement_id": l2.agreement_id, "related_document_id": l2.related_document_id, "currency": doc.currency,
        "exchange_rate": l2.exchange_rate, "payload": l2.payload, "notes": l2.notes, "status": l2.status,
        "is_posted": bool(doc.is_posted), "net": net, "vat": vat, "gross": net + vat,
        "lines": [{"id": ln.id, "description": ln.description, "unit": ln.unit, "quantity": ln.quantity, "unit_price": ln.unit_price,
                   "amount": ln.amount, "vat_rate": ln.vat_rate, "vat_deductible": ln.vat_deductible, "vat_regime": ln.vat_regime, "account_id": ln.account_id,
                   "counterparty_id": ln.counterparty_id, "grant_id": ln.grant_id, "budget_line_id": ln.budget_line_id,
                   "cost_item_id": ln.cost_item_id, "revenue_type": ln.revenue_type, "extra": ln.extra} for ln in l2.lines],
    }  # fmt: skip


def _get(db: Session, ctx: OrgContext, document_id: uuid.UUID, lock: bool = False) -> tuple[Document, L2Document]:
    q = select(Document, L2Document).join(L2Document, L2Document.document_id == Document.id).where(
        Document.id == document_id, Document.organization_id == ctx.organization_id)
    if lock:
        q = q.with_for_update(of=Document)
    row = db.execute(q).first()
    if row is None:
        raise _404("Documentul nu a fost găsit")
    return row[0], row[1]


def _validate(db: Session, ctx: OrgContext, kind: str, body: DocIn) -> None:
    if kind not in service.KINDS:
        raise _422("Tip de document necunoscut")
    org = ctx.organization_id
    if body.counterparty_id:
        _owned(db, Counterparty, org, {body.counterparty_id}, "Contrapartida")
    elif kind in service.NEEDS_COUNTERPARTY:
        raise _422("Alegeți contrapartida")
    if body.agreement_id:
        a = db.scalar(select(CounterpartyAgreement).where(CounterpartyAgreement.id == body.agreement_id,
                                                          CounterpartyAgreement.organization_id == org))  # fmt: skip
        if a is None:
            raise _422("Acordul nu aparține organizației")
        if body.counterparty_id and a.counterparty_id != body.counterparty_id:
            raise _422("Acordul aparține altei contrapartide")
    if body.related_document_id:
        _owned(db, Document, org, {body.related_document_id}, "Documentul de bază")
    if body.currency != "MDL" and not body.exchange_rate:
        raise _422(f"Document în {body.currency}: indicați cursul")
    if kind in ("intake_adjustment", "sales_adjustment") and not body.related_document_id:
        raise _422("Ajustarea cere documentul de bază (factura)")
    if kind == "power_of_attorney" and not (body.payload.get("person_name") and body.payload.get("valid_until")):
        raise _422("Procura cere persoana împuternicită (person_name) și termenul (valid_until)")
    if kind in ("commission_purchase", "commission_sale"):
        pid = body.payload.get("principal_id")
        try:
            _owned(db, Counterparty, org, {uuid.UUID(str(pid))} if pid else set(), "Comitentul")
        except ValueError:
            raise _422("principal_id invalid") from None
        if not pid:
            raise _422("Alegeți comitentul (principal_id)")
    for key in ("customs_account_id", "receipt_account_id", "debit_account_id", "credit_account_id"):
        v = body.payload.get(key)
        if v:
            try:
                _owned(db, Account, org, {uuid.UUID(str(v))}, key)
            except ValueError:
                raise _422(f"{key} invalid") from None
    _owned(db, Account, org, {ln.account_id for ln in body.lines}, "Contul rândului")
    _owned(db, Counterparty, org, {ln.counterparty_id for ln in body.lines}, "Contrapartida rândului")
    _owned_grants(db, org, {ln.grant_id for ln in body.lines})
    bl = {ln.budget_line_id for ln in body.lines if ln.budget_line_id}
    if bl and set(db.scalars(select(BudgetLine.id).join(Grant, Grant.id == BudgetLine.grant_id)
                              .where(BudgetLine.id.in_(bl), Grant.organization_id == org))) != bl:  # fmt: skip
        raise _422("Linia de buget nu aparține organizației")
    ci = {ln.cost_item_id for ln in body.lines if ln.cost_item_id}
    if ci and set(db.scalars(select(CostItem.id).where(CostItem.id.in_(ci), CostItem.organization_id == org))) != ci:
        raise _422("Articolul de cheltuieli nu aparține organizației")
    for ln in body.lines:
        if ln.vat_regime != "taxable" and ln.vat_rate != 0:
            raise _422("Livrarea cu cota 0% sau fără drept de deducere nu poate avea TVA calculată (cota trebuie să fie 0)")
        if ln.vat_regime != "taxable" and kind not in service.SALES_KINDS:
            raise _422("Regimul „fără drept de deducere” / cota 0% se alege doar la vânzări")
        if kind in service.SIGNED_KINDS:
            if ln.amount == 0:
                raise _422("Suma rândului nu poate fi 0")
        elif ln.amount <= 0 and kind not in ("reconciliation_act", "inventory_act", "power_of_attorney"):
            raise _422("Suma rândului trebuie să fie pozitivă")


def _fill(db: Session, ctx: OrgContext, doc: Document, l2: L2Document, body: DocIn) -> None:
    doc.doc_date = body.doc_date
    doc.counterparty_id = body.counterparty_id
    doc.currency = body.currency
    doc.doc_number = body.doc_number or doc.doc_number
    l2.agreement_id = body.agreement_id
    l2.related_document_id = body.related_document_id
    l2.exchange_rate = body.exchange_rate
    l2.payload = body.payload
    l2.notes = body.notes
    l2.lines.clear()
    db.flush()
    for i, ln in enumerate(body.lines):
        l2.lines.append(L2DocumentLine(organization_id=ctx.organization_id, position=i, **ln.model_dump()))
    net, vat = service.totals(l2)
    doc.total_amount = abs(net + vat)


@router.get("/docs")
def list_docs(kind: str | None = None, counterparty_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context),
              db: Session = Depends(get_db)) -> list[dict]:  # fmt: skip
    q = select(Document, L2Document).join(L2Document, L2Document.document_id == Document.id).where(
        Document.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True))
    if kind:
        if kind not in service.KINDS:
            raise _422("Tip de document necunoscut")
        q = q.where(L2Document.kind == kind)
    if counterparty_id:
        q = q.where(Document.counterparty_id == counterparty_id)
    return [_doc_out(db, d, l) for d, l in db.execute(q.order_by(Document.doc_date.desc(), Document.doc_number.desc()).limit(500))]


@router.post("/docs", status_code=status.HTTP_201_CREATED)
def create_doc(body: DocIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    if not body.kind:
        raise _422("Indicați tipul documentului (kind)")
    _validate(db, ctx, body.kind, body)
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id,
                   doc_number=body.doc_number or _next_number(db, ctx.organization_id, body.kind, body.doc_date))  # fmt: skip
    db.add(doc)
    db.flush()
    l2 = L2Document(organization_id=ctx.organization_id, document_id=doc.id, kind=body.kind)
    db.add(l2)
    db.flush()
    _fill(db, ctx, doc, l2, body)
    _audit(db, ctx, "create", "l2_documents", l2.id, kind=l2.kind, number=doc.doc_number)
    db.commit()
    return _doc_out(db, doc, l2)


@router.get("/docs/{document_id}")
def get_doc(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    doc, l2 = _get(db, ctx, document_id)
    return _doc_out(db, doc, l2)


@router.put("/docs/{document_id}")
def update_doc(document_id: uuid.UUID, body: DocIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    doc, l2 = _get(db, ctx, document_id, lock=True)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul e înregistrat; anulați înregistrarea înainte de modificare")
    _validate(db, ctx, l2.kind, body)
    _fill(db, ctx, doc, l2, body)
    _audit(db, ctx, "update", "l2_documents", l2.id, kind=l2.kind)
    db.commit()
    return _doc_out(db, doc, l2)


@router.delete("/docs/{document_id}", status_code=204)
def delete_doc(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    doc, l2 = _get(db, ctx, document_id, lock=True)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul e înregistrat; anulați înregistrarea înainte de ștergere")
    doc.deletion_mark = True
    l2.status = "cancelled"
    _audit(db, ctx, "delete", "l2_documents", l2.id, kind=l2.kind)
    db.commit()


def _lines_preview(db: Session, lines) -> list[dict]:
    ids = {l.debit_account_id for l in lines} | {l.credit_account_id for l in lines}
    code = dict(db.execute(select(Account.id, Account.code).where(Account.id.in_(ids))).all())
    return [{"debit_account": code[l.debit_account_id], "credit_account": code[l.credit_account_id], "amount": l.amount,
             "description": l.description, "currency": l.currency, "currency_amount": l.currency_amount} for l in lines]  # fmt: skip


@router.post("/docs/{document_id}/preview")
def preview(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    doc, l2 = _get(db, ctx, document_id)
    try:
        return _lines_preview(db, service.build_lines(db, ctx.organization_id, doc, l2))
    except PostingError as exc:
        raise http_error(exc) from None


@router.post("/docs/{document_id}/post")
def post(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    doc, l2 = _get(db, ctx, document_id, lock=True)
    try:
        lines, reg = service.build(db, ctx.organization_id, doc, l2)
        entries = post_document(db, organization_id=ctx.organization_id, document_id=doc.id, lines=lines, user_id=ctx.user.id)
        replace_register(db, ctx.organization_id, ctx.user.id, doc, doc.doc_number or "", reg)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    l2.status = "posted"
    _audit(db, ctx, "post", "l2_documents", l2.id, kind=l2.kind, entries=len(entries))
    db.commit()
    return {"document_id": doc.id, "entries": len(entries), "is_posted": True}


@router.post("/docs/{document_id}/unpost", status_code=204)
def unpost(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    doc, l2 = _get(db, ctx, document_id, lock=True)
    try:
        clear_register(db, ctx.organization_id, doc)
        unpost_document(db, organization_id=ctx.organization_id, document_id=doc.id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    l2.status = "draft"
    _audit(db, ctx, "unpost", "l2_documents", l2.id, kind=l2.kind)
    db.commit()


# ───────────────────────── factura de plată → factură ─────────────────────────


@router.post("/docs/{document_id}/convert-to-invoice", status_code=status.HTTP_201_CREATED)
def convert_to_invoice(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Factura de plată (proformă) → factură primită (furnizor) sau factură emisă (cumpărător), ca ciornă neînregistrată."""
    ctx.require(POSTING_ROLES)
    doc, l2 = _get(db, ctx, document_id, lock=True)
    if l2.kind not in ("payment_invoice_in", "payment_invoice_out"):
        raise _422("Doar facturile de plată se convertesc în factură")
    if l2.payload.get("converted_document_id"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Factura de plată a fost deja convertită")
    if not doc.counterparty_id or not l2.lines:
        raise _422("Factura de plată cere contrapartida și rânduri")
    new_doc = Document(organization_id=ctx.organization_id, uploaded_by=ctx.user.id, counterparty_id=doc.counterparty_id,
                       doc_date=doc.doc_date, currency=doc.currency, total_amount=doc.total_amount,
                       type=DocumentType.invoice if l2.kind == "payment_invoice_in" else DocumentType.other)  # fmt: skip
    if l2.kind == "payment_invoice_in":
        new_doc.doc_number = doc.doc_number
        db.add(new_doc)
        db.flush()
        inv = Invoice(document_id=new_doc.id)
        inv.lines = [InvoiceLine(position=i, description=ln.description, quantity=ln.quantity, unit=ln.unit, unit_price=ln.unit_price,
                                 vat_rate=ln.vat_rate, amount=ln.amount, account_id=ln.account_id,
                                 budget_line_id=ln.budget_line_id, cost_item_id=ln.cost_item_id) for i, ln in enumerate(l2.lines)]  # fmt: skip
        db.add(inv)
        kind = "invoice_received"
    else:
        number = str((db.scalar(select(func.count()).select_from(SalesInvoice).where(SalesInvoice.organization_id == ctx.organization_id,
                                                                                      SalesInvoice.series == "")) or 0) + 1)
        while db.scalar(select(SalesInvoice.id).where(SalesInvoice.organization_id == ctx.organization_id,
                                                       SalesInvoice.series == "", SalesInvoice.number == number)):
            number = str(int(number) + 1)
        new_doc.doc_number = number
        db.add(new_doc)
        db.flush()
        si = SalesInvoice(organization_id=ctx.organization_id, document_id=new_doc.id, kind="invoice", series="", number=number,
                          exchange_rate=l2.exchange_rate)  # fmt: skip
        si.lines = [SalesInvoiceLine(organization_id=ctx.organization_id, position=i, description=ln.description, unit=ln.unit,
                                     quantity=ln.quantity, unit_price=ln.unit_price, amount=ln.amount, vat_rate=ln.vat_rate,
                                     vat_regime=ln.vat_regime, vat_amount=service.vat_of(ln.amount, ln.vat_rate), revenue_type=ln.revenue_type or "economic",
                                     account_id=ln.account_id, grant_id=ln.grant_id) for i, ln in enumerate(l2.lines)]  # fmt: skip
        db.add(si)
        kind = "sales_invoice"
    l2.payload = {**l2.payload, "converted_document_id": str(new_doc.id), "converted_kind": kind}
    l2.status = "converted"
    _audit(db, ctx, "convert", "l2_documents", l2.id, to=kind, document_id=str(new_doc.id))
    db.commit()
    return {"document_id": new_doc.id, "kind": kind}


# ───────────────────────── solduri, avansuri, verificare, inventariere ─────────────────────────


@router.get("/balances")
def get_balances(date_from: date = date(1900, 1, 1), date_to: date | None = None, counterparty_id: uuid.UUID | None = None,
                 ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Decontări cu contrapartide: sold inițial / rulaje / sold final pe cont de decontare."""
    if counterparty_id:
        _cp(db, ctx, counterparty_id)
    d_to = date_to or date.today()
    rows = service.balances(db, ctx.organization_id, date_from, d_to, counterparty_id)
    return {"date_from": date_from, "date_to": d_to, "rows": rows, "total": sum((r["closing"] for r in rows), Decimal(0))}


@router.get("/advances")
def advances(as_of: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return service.advances_report(db, ctx.organization_id, as_of or date.today())


@router.get("/reconciliation")
def reconciliation(counterparty_id: uuid.UUID, date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context),
                   db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Calculul actului de verificare (nu salvează): sold inițial, rulaje, sold final pe conturile de decontare."""
    _cp(db, ctx, counterparty_id)
    if date_to < date_from:
        raise _422("Perioadă invalidă")
    return service.reconciliation(db, ctx.organization_id, counterparty_id, date_from, date_to)


@router.get("/inventory")
def inventory(as_of: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    d = as_of or date.today()
    rows = service.inventory(db, ctx.organization_id, d)
    return {"as_of": d, "rows": rows, "total_receivable": sum((r["receivable"] for r in rows), Decimal(0)),
            "total_payable": sum((r["payable"] for r in rows), Decimal(0))}  # fmt: skip


@router.post("/docs/{document_id}/generate-adjustments", status_code=status.HTTP_201_CREATED)
def generate_adjustments(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Din actul de inventariere: pentru rândurile marcate `extra.uncollectible = true` se creează ajustări de creanță
    (scoatere din evidență) ca ciorne; se înregistrează separat."""
    ctx.require(POSTING_ROLES)
    doc, l2 = _get(db, ctx, document_id, lock=True)
    if l2.kind != "inventory_act":
        raise _422("Doar actul de inventariere generează ajustări")
    if l2.payload.get("adjustments_generated"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ajustările au fost deja generate")
    created: list[str] = []
    for ln in l2.lines:
        if not (ln.extra or {}).get("uncollectible") or not ln.counterparty_id:
            continue
        amount = Decimal(str((ln.extra or {}).get("receivable") or ln.amount))
        if amount <= 0:
            continue
        adj = Document(organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id,
                       counterparty_id=ln.counterparty_id, doc_date=doc.doc_date, currency="MDL", total_amount=amount,
                       doc_number=_next_number(db, ctx.organization_id, "receivable_adjustment", doc.doc_date))  # fmt: skip
        db.add(adj)
        db.flush()
        a = L2Document(organization_id=ctx.organization_id, document_id=adj.id, kind="receivable_adjustment",
                       related_document_id=doc.id, payload={"subtype": "write_off", "inventory_act_id": str(l2.id)})  # fmt: skip
        db.add(a)
        db.flush()
        a.lines.append(L2DocumentLine(organization_id=ctx.organization_id, position=0, amount=amount,
                                      description=f"Creanță nerecuperabilă (inventariere {doc.doc_number})"))  # fmt: skip
        created.append(str(adj.id))
    if not created:
        raise _422("Niciun rând marcat ca nerecuperabil (extra.uncollectible)")
    l2.payload = {**l2.payload, "adjustments_generated": created}
    _audit(db, ctx, "generate", "l2_documents", l2.id, adjustments=created)
    db.commit()
    return {"adjustments": created}
