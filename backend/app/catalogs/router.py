import re
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.bank.models import BankAccount
from app.catalogs.models import Account, Counterparty
from app.core import iban as ib
from app.core.db import get_db
from app.core.enums import AccountKind
from app.grants.models import BudgetLine, BudgetVersion, Grant

router = APIRouter(prefix="/organizations/{organization_id}", tags=["cataloage"])


class AccountOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    parent_id: uuid.UUID | None
    account_kind: AccountKind
    is_group: bool | None

    model_config = {"from_attributes": True}


@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[Account]:
    """Planul de conturi al organizației curente."""
    return list(
        db.scalars(select(Account).where(Account.organization_id == ctx.organization_id).order_by(Account.code))
    )


# ───────────── contrapartide ─────────────


class CounterpartyIn(BaseModel):
    name: str = Field(min_length=1)
    idno: str | None = Field(default=None, pattern=r"^\d{13}$")
    vat_code: str | None = None
    vat_payer: bool | None = None  # implicit din registrul SFS
    bank_code: str | None = None
    address: str | None = None


class CounterpartyOut(CounterpartyIn):
    id: uuid.UUID

    model_config = {"from_attributes": True}


@router.get("/counterparties", response_model=list[CounterpartyOut])
def list_counterparties(
    q: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[Counterparty]:
    query = select(Counterparty).where(Counterparty.organization_id == ctx.organization_id)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Counterparty.name.ilike(like), Counterparty.idno.like(like)))
    return list(db.scalars(query.order_by(Counterparty.name).limit(200)))


class RegistryHit(BaseModel):
    """Firma găsită în registrele publice (ASP / SFS), încă neintrodusă ca contrapartidă."""

    idno: str
    name: str
    legal_form: str | None
    entity_label: str
    address: str | None
    director: str | None
    active: bool
    liquidated_on: date | None
    vat_payer: bool | None
    vat_registered_on: date | None
    vat_as_of: date | None
    registry_as_of: date | None


class LookupOut(BaseModel):
    matches: list[CounterpartyOut]
    exact: bool  # IDNO complet (13 cifre) găsit exact
    external_source: bool = False  # IDNO găsit în registrele publice (`registry`)
    registry: RegistryHit | None = None


@router.get("/counterparties/lookup", response_model=LookupOut)
def lookup_counterparty(
    q: str = "", ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> LookupOut:
    """Autocompletare: la 13 cifre caută IDNO exact; altfel potrivire parțială pe denumire (și pe IDNO parțial)."""
    q = q.strip()
    if len(q) < 2:
        return LookupOut(matches=[], exact=False)
    base = select(Counterparty).where(Counterparty.organization_id == ctx.organization_id)
    if re.fullmatch(r"\d{13}", q):
        found = list(db.scalars(base.where(Counterparty.idno == q)))
        if found:
            return LookupOut(matches=found, exact=True)
        from app.registry.service import lookup as registry_lookup

        info = registry_lookup(db, q)
        hit = RegistryHit(**{k: v for k, v in info.as_dict().items() if k in RegistryHit.model_fields}) if info else None
        return LookupOut(matches=[], exact=False, external_source=hit is not None, registry=hit)
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    cond = Counterparty.name.ilike(like, escape="\\")
    if q.isdigit():
        cond = or_(cond, Counterparty.idno.like(like, escape="\\"))
    rows = db.scalars(base.where(cond).order_by(Counterparty.name).limit(10))
    return LookupOut(matches=list(rows), exact=False)


@router.post("/counterparties", response_model=CounterpartyOut, status_code=status.HTTP_201_CREATED)
def create_counterparty(
    body: CounterpartyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> Counterparty:
    ctx.require(POSTING_ROLES)
    if body.idno and db.scalar(
        select(Counterparty.id).where(
            Counterparty.organization_id == ctx.organization_id, Counterparty.idno == body.idno
        )
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Contrapartida cu acest IDNO există deja")
    cp = Counterparty(organization_id=ctx.organization_id, **body.model_dump())
    if cp.idno:  # adresa și conducătorul din registrul ASP, dacă lipsesc
        from app.registry.service import lookup as registry_lookup

        if info := registry_lookup(db, cp.idno):
            cp.address = cp.address or info.address
            cp.director = cp.director or (info.director.title() if info.director else None)
            if cp.vat_payer is None and info.vat_payer is not None:
                cp.vat_payer = info.vat_payer
    db.add(cp)
    db.flush()
    write_audit(
        db,
        action="create",
        entity="counterparties",
        entity_id=cp.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
    )
    db.commit()
    return cp


# ───────────── granturi și linii de buget (pentru selecție în documente) ─────────────


class BudgetLineOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    planned_amount: Decimal

    model_config = {"from_attributes": True}


class GrantOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    funding_type: str | None
    currency: str
    is_closed: bool | None
    budget_lines: list[BudgetLineOut]
    cnas_budget_line_id: uuid.UUID | None = None


@router.get("/grants", response_model=list[GrantOut])
def list_grants(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[GrantOut]:
    grants = db.scalars(select(Grant).where(Grant.organization_id == ctx.organization_id).order_by(Grant.code)).all()
    # doar liniile versiunii în vigoare (și cele ale granturilor fără versiuni)
    lines = db.scalars(
        select(BudgetLine)
        .outerjoin(BudgetVersion, BudgetVersion.id == BudgetLine.budget_version_id)
        .where(
            BudgetLine.grant_id.in_([g.id for g in grants]),
            (BudgetLine.budget_version_id.is_(None)) | (BudgetVersion.is_current.is_(True)),
        )
        .order_by(BudgetLine.code)
    ).all()
    by_grant: dict = {}
    for line in lines:
        by_grant.setdefault(line.grant_id, []).append(BudgetLineOut.model_validate(line))
    return [
        GrantOut(
            id=g.id,
            code=g.code,
            title=g.title,
            funding_type=g.funding_type,
            currency=g.currency,
            is_closed=g.is_closed,
            budget_lines=by_grant.get(g.id, []),
            cnas_budget_line_id=g.cnas_budget_line_id,
        )
        for g in grants
    ]


# ───────────── conturi bancare ─────────────


class BankAccountIn(BaseModel):
    iban: str = Field(min_length=10, max_length=40)
    bank_name: str | None = None
    bank_code: str | None = None
    currency: str = Field(default="MDL", min_length=3, max_length=3)
    account_id: uuid.UUID
    grant_id: uuid.UUID | None = None


class BankAccountOut(BaseModel):
    id: uuid.UUID
    iban: str
    bank_name: str | None
    currency: str
    account_id: uuid.UUID | None
    grant_id: uuid.UUID | None


def _bank_out(b: BankAccount) -> BankAccountOut:
    return BankAccountOut(
        id=b.id,
        iban=b.iban,
        bank_name=b.bank_name,
        currency=b.currency,
        account_id=b.account_id,
        grant_id=b.grant_id,
    )


BANK_ACCOUNT_CODES = ("242", "243", "244")  # 241 e Casa — nu cont bancar


@router.get("/iban/{iban}")
def iban_info(iban: str, ctx: OrgContext = Depends(get_org_context)) -> dict:
    """Verifică IBAN-ul și spune banca (din codul de la pozițiile 5–6 pentru Moldova)."""
    return ib.as_dict(iban)


@router.get("/bank-accounts", response_model=list[BankAccountOut])
def list_bank_accounts(
    ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[BankAccountOut]:
    rows = db.scalars(
        select(BankAccount).where(BankAccount.organization_id == ctx.organization_id).order_by(BankAccount.currency)
    )
    return [_bank_out(b) for b in rows]


@router.post("/bank-accounts", response_model=BankAccountOut, status_code=status.HTTP_201_CREATED)
def create_bank_account(
    body: BankAccountIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> BankAccountOut:
    ctx.require(ADMIN_ROLES)
    if err := ib.error(body.iban):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, err)
    info = ib.info(body.iban)
    currency = body.currency.upper()
    account = db.scalar(
        select(Account).where(Account.id == body.account_id, Account.organization_id == ctx.organization_id)
    )
    if account is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contul contabil nu aparține organizației")
    if not account.code.startswith(BANK_ACCOUNT_CODES):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Contul bancar se leagă de 242 (MDL), 243 (valută) sau 244 (conturi speciale); 241 este Casa",
        )
    if account.is_group:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Contul {account.code} are subconturi — alegeți subcontul")
    if currency == "MDL" and account.code.startswith("243"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contul în MDL se leagă de 242, nu de 243 (valută)")
    if currency != "MDL" and account.code.startswith("242"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Contul în {currency} se leagă de 243, nu de 242 (MDL)")
    if any(b.iban == info.iban for b in db.scalars(select(BankAccount).where(BankAccount.organization_id == ctx.organization_id))):
        raise HTTPException(status.HTTP_409_CONFLICT, "Acest IBAN este deja adăugat")
    if (
        body.grant_id
        and db.scalar(select(Grant.id).where(Grant.id == body.grant_id, Grant.organization_id == ctx.organization_id))
        is None
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Grantul nu aparține organizației")
    if currency != "MDL" and not account.is_currency:
        account.is_currency = True  # soldul în valută se reevaluează la închiderea lunii
    bank = BankAccount(
        organization_id=ctx.organization_id,
        bank_name=body.bank_name or info.bank_name,
        bank_code=body.bank_code or info.bic,
        currency=currency,
        account_id=body.account_id,
        grant_id=body.grant_id,
    )
    bank.iban = body.iban
    db.add(bank)
    db.flush()
    write_audit(
        db,
        action="create",
        entity="bank_accounts",
        entity_id=bank.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
    )
    db.commit()
    return _bank_out(bank)
