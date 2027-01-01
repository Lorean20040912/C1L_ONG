"""Persoane fizice, contracte (CIM / civil) cu finanțarea și scutirile lor,
rezultatele calculului salariului, plata cumulată a impozitelor și cotele."""

import re
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Department
from app.core import crypto
from app.core.db import get_db
from app.core.enums import ContractType, DocumentType
from app.documents.models import Document, PaymentOrder, PaymentOrderLine
from app.payroll import ipc21, irm19
from app.payroll.calc import (
    CUMUL_BAZA,
    CUMUL_EXTERN,
    CUMUL_INTERN,
    CUMUL_KINDS,
    active_contracts,
    cumul_kind_of,
    ensure_budget_line,
    working_days,
)
from app.month_close.depreciation import month_bounds
from app.payroll.models import (
    Contract, ContractDocument, ContractFunding, ExemptionClaim, IndividualPayment, PayrollEntry, PayrollInput, PayrollPeriod, Person,
)  # fmt: skip
from app.payroll.service import (
    TAX_KINDS,
    _entries_in_payments,
    GroupedPaymentInput,
    create_grouped_payment,
    delete_grouped_payment,
    get_period,
    period_entries,
)
from app.posting.engine import PostingError
from app.posting.router import http_error
from app.taxes.models import TaxRate

router = APIRouter(prefix="/organizations/{organization_id}", tags=["salarii"])

EXEMPTION_KINDS = ("personal", "major_personal", "spouse", "dependents", "disabled_dependents")


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, message)


# ───────────────────────── persoane fizice ─────────────────────────


class PersonIn(BaseModel):
    full_name: str = Field(min_length=2)
    idnp: str
    birth_date: date | None = None
    cpas: str | None = None
    gender: str | None = Field(default=None, pattern="^[FM]$")
    tab_number: str | None = Field(default=None, max_length=20)  # gol = următorul număr liber

    @field_validator("idnp")
    @classmethod
    def _idnp(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"\d{13}", v):
            raise ValueError("IDNP are 13 cifre")
        return v

    @field_validator("cpas")
    @classmethod
    def _cpas(cls, v: str | None) -> str | None:
        from app.payroll.cpas import normalize_cpas

        return normalize_cpas(v)


class PersonOut(BaseModel):
    id: uuid.UUID
    full_name: str
    idnp: str | None = None  # complet doar la GET /persons/{id} (roluri de înregistrare) și la salvare
    idnp_masked: str
    birth_date: date | None
    cpas: str | None
    gender: str | None = None
    tab_number: str | None = None
    cpas_warning: str | None = None  # verificarea blândă a CPAS-ului (nu blochează salvarea)


def _person_out(p: Person, full: bool = False) -> PersonOut:
    from app.payroll.cpas import cpas_warning

    idnp = crypto.decrypt(p.idnp_enc)
    return PersonOut(
        id=p.id,
        full_name=p.full_name,
        idnp=idnp if full else None,
        idnp_masked=crypto.mask(idnp),
        birth_date=p.birth_date,
        cpas=p.cpas,
        gender=p.gender,
        tab_number=p.tab_number,
        cpas_warning=cpas_warning(p.cpas, idnp),
    )


def next_tab_number(db: Session, org: uuid.UUID) -> str:
    """Următorul număr tabelar: cel mai mare număr din cifre + 1, cu zerouri în față (00001, 00002...)."""
    nums = [int(x) for x in db.scalars(select(Person.tab_number).where(Person.organization_id == org)) if x and x.isdigit()]
    return f"{max(nums or [0]) + 1:05d}"


def _tab_number(db: Session, ctx: OrgContext, value: str | None, except_id: uuid.UUID | None = None) -> str:
    v = (value or "").strip() or next_tab_number(db, ctx.organization_id)
    other = db.scalar(select(Person).where(Person.organization_id == ctx.organization_id, Person.tab_number == v, Person.id != except_id) if except_id
                      else select(Person).where(Person.organization_id == ctx.organization_id, Person.tab_number == v))  # fmt: skip
    if other is not None:
        raise _unprocessable(f"Numărul tabelar {v} îl are deja {other.full_name}")
    return v


def _get_person(db: Session, ctx: OrgContext, person_id: uuid.UUID) -> Person:
    person = db.scalar(select(Person).where(Person.id == person_id, Person.organization_id == ctx.organization_id))
    if person is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Persoana nu a fost găsită")
    return person


def _check_idnp_unique(db: Session, ctx: OrgContext, idnp: str, except_id: uuid.UUID | None = None) -> None:
    # IDNP-ul e criptat nedeterminist: comparăm după decriptare (organizațiile au puține persoane)
    for other in db.scalars(select(Person).where(Person.organization_id == ctx.organization_id)):
        if other.id != except_id and crypto.decrypt(other.idnp_enc) == idnp:
            raise _unprocessable(f"Persoana cu acest IDNP există deja: {other.full_name}")


@router.get("/persons", response_model=list[PersonOut])
def list_persons(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    persons = db.scalars(
        select(Person).where(Person.organization_id == ctx.organization_id).order_by(Person.full_name)
    )
    return [_person_out(p) for p in persons]


@router.get("/persons/{person_id}", response_model=PersonOut)
def get_person(person_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """IDNP-ul complet doar pentru cine poate modifica persoana (formularul de editare)."""
    ctx.require(POSTING_ROLES)
    return _person_out(_get_person(db, ctx, person_id), full=True)


@router.post("/persons", response_model=PersonOut, status_code=status.HTTP_201_CREATED)
def create_person(body: PersonIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _check_idnp_unique(db, ctx, body.idnp)
    person = Person(
        organization_id=ctx.organization_id,
        full_name=body.full_name.strip(),
        idnp_enc=crypto.encrypt(body.idnp),
        birth_date=body.birth_date,
        cpas=body.cpas,
        gender=body.gender,
        tab_number=_tab_number(db, ctx, body.tab_number),
    )
    db.add(person)
    db.flush()
    write_audit(
        db,
        action="create",
        entity="persons",
        entity_id=person.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        new_values={"full_name": person.full_name},  # IDNP-ul nu intră în audit
    )
    db.commit()
    return _person_out(person, full=True)


@router.put("/persons/{person_id}", response_model=PersonOut)
def update_person(
    person_id: uuid.UUID, body: PersonIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
):
    ctx.require(POSTING_ROLES)
    person = _get_person(db, ctx, person_id)
    _check_idnp_unique(db, ctx, body.idnp, person.id)
    old = {"full_name": person.full_name, "cpas": person.cpas}
    person.full_name = body.full_name.strip()
    person.idnp_enc = crypto.encrypt(body.idnp)
    person.birth_date = body.birth_date
    person.cpas = body.cpas
    person.gender = body.gender
    person.tab_number = _tab_number(db, ctx, body.tab_number or person.tab_number, person.id)
    write_audit(
        db,
        action="update",
        entity="persons",
        entity_id=person.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        old_values=old,
        new_values={"full_name": person.full_name, "cpas": person.cpas},
    )
    db.commit()
    return _person_out(person, full=True)


@router.delete("/persons/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(person_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    person = _get_person(db, ctx, person_id)
    used = db.scalar(select(func.count()).select_from(Contract).where(Contract.person_id == person.id)) or 0
    used += db.scalar(
        select(func.count()).select_from(IndividualPayment).where(IndividualPayment.person_id == person.id)
    ) or 0
    if used:
        raise HTTPException(status.HTTP_409_CONFLICT, "Persoana are contracte sau plăți; nu se poate șterge")
    db.delete(person)
    write_audit(
        db, action="delete", entity="persons", entity_id=person_id, organization_id=ctx.organization_id, user_id=ctx.user.id
    )
    db.commit()


# ───────────────────────── contracte ─────────────────────────


class FundingIn(BaseModel):
    grant_id: uuid.UUID
    budget_line_id: uuid.UUID | None = None
    cnas_budget_line_id: uuid.UUID | None = None  # contribuția CNAS pe altă linie (gol = linia proiectului / a salariului)
    share_percent: Decimal = Field(gt=0, le=100, max_digits=5, decimal_places=2)
    valid_from: date
    valid_to: date | None = None


class ExemptionIn(BaseModel):
    """Cererea de scutire: personală, majorată, soț/soție (art. 34), persoane întreținute (art. 35), cu sau fără dizabilități."""

    kind: str
    dependents_count: int = Field(default=0, ge=0, le=20)
    valid_from: date
    valid_to: date | None = None
    spouse_has_exemption: bool = False  # soțul/soția beneficiază de scutire personală
    dependent_income: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)


class ContractIn(BaseModel):
    person_id: uuid.UUID
    type: ContractType
    is_main_job: bool = False
    # baza / intern / extern; dacă lipsește, se deduce din is_main_job (de bază ↔ extern)
    cumul_kind: str | None = None
    external_employer: str | None = None  # angajatorul de bază la cumul extern
    department_id: uuid.UUID | None = None
    special_function_code: str | None = None
    number: str | None = None
    start_date: date
    end_date: date | None = None
    gross_amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    amount_basis: str = Field(default="gross", pattern="^(gross|total)$")  # total = brut + CNAS angajator
    position: str | None = Field(default=None, max_length=200)
    work_rate: Decimal = Field(default=Decimal(1), gt=0, le=Decimal("1.5"), max_digits=5, decimal_places=4)
    schedule_id: uuid.UUID | None = None
    parent_contract_id: uuid.UUID | None = None  # acord adițional la acest CIM
    exemption_carrier: bool = False  # cumul intern: scutirile se aplică aici, nu la contractul de bază
    fixed_salary: bool = False  # salariu fix după buget: concediul se plătește din salariul lunii
    funding: list[FundingIn] = []
    exemptions: list[ExemptionIn] = []


class ContractOut(BaseModel):
    id: uuid.UUID
    person_id: uuid.UUID
    person_name: str
    type: ContractType
    is_main_job: bool
    cumul_kind: str | None
    external_employer: str | None
    department_id: uuid.UUID | None
    special_function_code: str | None
    number: str | None
    start_date: date
    end_date: date | None
    gross_amount: Decimal
    amount_basis: str = "gross"
    position: str | None = None
    work_rate: Decimal = Decimal(1)
    schedule_id: uuid.UUID | None = None
    parent_contract_id: uuid.UUID | None = None
    exemption_carrier: bool = False
    fixed_salary: bool = False
    document_id: uuid.UUID | None = None  # documentul cu originalul semnat (scanul contractului)
    funding: list[FundingIn]
    exemptions: list[ExemptionIn]


def _contract_out(c: Contract) -> ContractOut:
    return ContractOut(
        id=c.id,
        person_id=c.person_id,
        person_name=c.person.full_name,
        type=c.type,
        is_main_job=bool(c.is_main_job),
        cumul_kind=c.cumul_kind,
        external_employer=c.external_employer,
        department_id=c.department_id,
        special_function_code=c.special_function_code,
        number=c.number,
        start_date=c.start_date,
        end_date=c.end_date,
        gross_amount=c.gross_amount,
        amount_basis=c.amount_basis or "gross",
        position=c.position,
        work_rate=c.work_rate if c.work_rate is not None else Decimal(1),
        schedule_id=c.schedule_id,
        parent_contract_id=c.parent_contract_id,
        exemption_carrier=bool(c.exemption_carrier),
        fixed_salary=bool(c.fixed_salary),
        document_id=c.document_id,
        funding=[
            FundingIn(
                grant_id=f.grant_id,
                budget_line_id=f.budget_line_id,
                cnas_budget_line_id=f.cnas_budget_line_id,
                share_percent=f.share_percent,
                valid_from=f.valid_from,
                valid_to=f.valid_to,
            )
            for f in c.funding
        ],
        exemptions=[
            ExemptionIn(
                kind=e.kind, dependents_count=e.dependents_count or 0, valid_from=e.valid_from, valid_to=e.valid_to,
                spouse_has_exemption=bool(e.spouse_has_exemption), dependent_income=e.dependent_income,
            )
            for e in c.exemptions
        ],
    )


def _contracts_query(ctx: OrgContext):
    return (
        select(Contract)
        .join(Person, Person.id == Contract.person_id)
        .where(Person.organization_id == ctx.organization_id)
        .options(selectinload(Contract.person), selectinload(Contract.funding), selectinload(Contract.exemptions))
    )


def _get_contract(db: Session, ctx: OrgContext, contract_id: uuid.UUID) -> Contract:
    contract = db.scalar(_contracts_query(ctx).where(Contract.id == contract_id))
    if contract is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contractul nu a fost găsit")
    return contract


def _overlap(a_from: date, a_to: date | None, b_from: date, b_to: date | None) -> bool:
    return a_from <= (b_to or date.max) and b_from <= (a_to or date.max)


def _validate_exemption(db: Session, e: ExemptionIn) -> None:
    if e.kind not in EXEMPTION_KINDS:
        raise _unprocessable(f"Tip de scutire necunoscut: {e.kind}")
    if e.valid_to and e.valid_to < e.valid_from:
        raise _unprocessable("Scutirea: data de sfârșit e înaintea începutului")
    if e.kind in ("dependents", "disabled_dependents") and e.dependents_count < 1:
        raise _unprocessable("Indicați numărul persoanelor întreținute")
    if e.kind == "spouse" and e.spouse_has_exemption:
        raise _unprocessable(
            "Scutirea pentru soț/soție se acordă doar dacă soțul/soția nu beneficiază de scutire personală (art. 34 alin. 2)"
        )
    if e.kind in ("spouse", "dependents", "disabled_dependents") and e.dependent_income is not None:
        ceiling = db.scalar(
            select(TaxRate.value)
            .where(TaxRate.code == "DEPENDENT_INCOME_CEILING", TaxRate.valid_from <= e.valid_from)
            .order_by(TaxRate.valid_from.desc())
            .limit(1)
        )
        if ceiling is not None and e.dependent_income > ceiling:
            raise _unprocessable(
                f"Persoana întreținută are venit de {e.dependent_income} lei/an; limita este {ceiling} lei/an "
                "(fără alocațiile de stat pentru dizabilități)"
            )


class ExemptionRulesOut(BaseModel):
    year: int
    amounts: dict[str, Decimal | None]  # valoarea anuală după tipul de scutire
    income_ceiling: Decimal | None  # plafonul venitului anual pentru scutirile personale
    dependent_income_ceiling: Decimal | None


@router.get("/exemption-rules", response_model=ExemptionRulesOut)
def exemption_rules(year: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Valorile scutirilor și plafoanele valabile în anul cerut (pentru formularul cererii de scutire)."""
    from app.payroll.calc import CEILING_CODE, DEPENDENT_INCOME_CODE, EXEMPTION_KINDS as CODES

    on = date(year, 12, 31)

    def value(code: str) -> Decimal | None:
        return db.scalar(
            select(TaxRate.value)
            .where(TaxRate.code == code, TaxRate.valid_from <= on, or_(TaxRate.valid_to.is_(None), TaxRate.valid_to >= on))
            .order_by(TaxRate.valid_from.desc())
            .limit(1)
        )

    return ExemptionRulesOut(
        year=year,
        amounts={kind: value(code) for kind, code in CODES.items()},
        income_ceiling=value(CEILING_CODE),
        dependent_income_ceiling=value(DEPENDENT_INCOME_CODE),
    )


def _validate_contract(db: Session, ctx: OrgContext, body: ContractIn, contract_id: uuid.UUID | None) -> None:
    _get_person(db, ctx, body.person_id)
    if body.end_date and body.end_date < body.start_date:
        raise _unprocessable("Data sfârșitului contractului e înaintea începutului")
    if body.department_id and db.scalar(
        select(Department.id).where(
            Department.id == body.department_id, Department.organization_id == ctx.organization_id
        )
    ) is None:
        raise _unprocessable("Subdiviziunea nu aparține organizației")
    if body.type == ContractType.civil and (body.is_main_job or body.cumul_kind):
        raise _unprocessable("Locul de muncă de bază și cumulul există doar la CIM")
    if body.cumul_kind is not None and body.cumul_kind not in CUMUL_KINDS:
        raise _unprocessable("Felul contractului: bază, cumul intern sau cumul extern")
    kind = cumul_kind_of(body.type, body.is_main_job, body.cumul_kind)
    if kind != CUMUL_EXTERN and body.external_employer:
        raise _unprocessable("Angajatorul de bază se completează doar la cumul extern")
    if kind == CUMUL_BAZA:
        others = db.scalars(
            _contracts_query(ctx).where(
                Contract.person_id == body.person_id,
                Contract.type == ContractType.cim,
                Contract.is_main_job.is_(True),
                Contract.id != (contract_id or uuid.uuid4()),
            )
        ).all()
        if any(_overlap(o.start_date, o.end_date, body.start_date, body.end_date) for o in others):
            raise _unprocessable("Persoana are deja un CIM de bază în aceeași perioadă (scutirea se acordă o singură dată)")
    if body.schedule_id is not None:
        from app.payroll.models import WorkSchedule

        if db.scalar(select(WorkSchedule.id).where(WorkSchedule.id == body.schedule_id, WorkSchedule.organization_id == ctx.organization_id)) is None:
            raise _unprocessable("Graficul de lucru nu aparține organizației")
    if body.parent_contract_id is not None:
        parent = db.scalar(_contracts_query(ctx).where(Contract.id == body.parent_contract_id))
        if parent is None or parent.type != ContractType.cim or parent.person_id != body.person_id or parent.id == contract_id:
            raise _unprocessable("Acordul adițional se face la un CIM al aceleiași persoane")
    if body.exemption_carrier:
        if kind != CUMUL_INTERN:
            raise _unprocessable("Scutirile se pot muta doar pe un contract de cumul intern (la același angajator)")
        carriers = db.scalars(
            _contracts_query(ctx).where(
                Contract.person_id == body.person_id, Contract.exemption_carrier.is_(True), Contract.id != (contract_id or uuid.uuid4())
            )
        ).all()
        if any(_overlap(o.start_date, o.end_date, body.start_date, body.end_date) for o in carriers):
            raise _unprocessable("Alt contract al persoanei poartă deja scutirile în aceeași perioadă")
    # scutirile: doar la CIM, doar la locul de bază (CF art. 33–35)
    if body.exemptions and kind != CUMUL_BAZA:
        raise _unprocessable("Scutirile se acordă doar la contractul individual de muncă de bază")
    for e in body.exemptions:
        _validate_exemption(db, e)
    # finanțarea: granturile organizației, linia din grant, fără dublă finanțare (≤ 100% la orice dată)
    try:
        for f in body.funding:
            ensure_budget_line(db, ctx.organization_id, f.grant_id, f.budget_line_id)
            ensure_budget_line(db, ctx.organization_id, f.grant_id, f.cnas_budget_line_id)
    except PostingError as exc:
        raise _unprocessable(str(exc)) from None
    for f in body.funding:
        if f.valid_to and f.valid_to < f.valid_from:
            raise _unprocessable("Finanțarea: data de sfârșit e înaintea începutului")
        on = f.valid_from
        total = sum(
            (g.share_percent for g in body.funding if g.valid_from <= on and (g.valid_to is None or g.valid_to >= on)),
            Decimal(0),
        )
        if total > 100:
            raise _unprocessable(f"Finanțarea depășește 100% la {on:%d.%m.%Y} ({total}%) — dublă finanțare")


def _apply_contract(contract: Contract, body: ContractIn) -> None:
    for key in ("person_id", "type", "department_id", "special_function_code", "number"):
        setattr(contract, key, getattr(body, key))
    contract.cumul_kind = cumul_kind_of(body.type, body.is_main_job, body.cumul_kind)
    contract.is_main_job = contract.cumul_kind == CUMUL_BAZA
    contract.external_employer = (body.external_employer or None) if contract.cumul_kind == CUMUL_EXTERN else None
    contract.start_date = body.start_date
    contract.end_date = body.end_date
    contract.gross_amount = body.gross_amount
    contract.amount_basis = body.amount_basis
    contract.position = (body.position or "").strip() or None
    contract.work_rate = body.work_rate
    contract.schedule_id = body.schedule_id
    contract.parent_contract_id = body.parent_contract_id
    contract.exemption_carrier = body.exemption_carrier and contract.cumul_kind == CUMUL_INTERN
    contract.fixed_salary = body.fixed_salary and body.type == ContractType.cim
    contract.funding = [ContractFunding(**f.model_dump()) for f in body.funding]
    contract.exemptions = [ExemptionClaim(person_id=body.person_id, **e.model_dump()) for e in body.exemptions]


@router.get("/contracts", response_model=list[ContractOut])
def list_contracts(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return [_contract_out(c) for c in db.scalars(_contracts_query(ctx).order_by(Person.full_name, Contract.start_date))]


@router.get("/contracts/choices")
def contract_choices(on: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    """Contractele de muncă (CIM) de ales în concedii, boală, ordine: cu subdiviziunea și proiectul (linia) din ziua
    aleasă, ca „Ionescu Ana — Grădinița” să se deosebească de „Ionescu Ana — proiect X”. Civilele nu intră."""
    from app.grants.models import BudgetLine, Grant

    day = on or date.today()
    depts = dict(db.execute(select(Department.id, Department.name).where(Department.organization_id == ctx.organization_id)).all())
    grants = {g.id: g for g in db.scalars(select(Grant).where(Grant.organization_id == ctx.organization_id))}
    lines = dict(db.execute(select(BudgetLine.id, BudgetLine.code).join(Grant, Grant.id == BudgetLine.grant_id)
                            .where(Grant.organization_id == ctx.organization_id)).all())  # fmt: skip
    out = []
    for c in db.scalars(_contracts_query(ctx).where(Contract.type == ContractType.cim).order_by(Person.full_name, Contract.start_date)):
        live = [f for f in c.funding if f.valid_from <= day and (f.valid_to is None or f.valid_to >= day)]
        if not live and c.funding:
            live = [max(c.funding, key=lambda f: f.valid_from)]  # în afara perioadei: ultima finanțare
        projects = []
        for f in live:
            g = grants.get(f.grant_id)
            if g is None:
                continue
            label = (g.title if g.funding_type == "economic" else g.code) or g.code
            if f.budget_line_id and lines.get(f.budget_line_id):
                label += f" · linia {lines[f.budget_line_id]}"
            if f.share_percent and f.share_percent < 100:
                label += f" ({f.share_percent.normalize():f}%)"
            projects.append(label)
        out.append({"id": str(c.id), "person_id": str(c.person_id), "person_name": c.person.full_name, "number": c.number,
                    "start_date": c.start_date.isoformat(), "end_date": c.end_date.isoformat() if c.end_date else None,
                    "active": c.start_date <= day and (c.end_date is None or c.end_date >= day),
                    "kind": {"intern": "cumul intern", "extern": "cumul extern"}.get(c.cumul_kind or "",
                                                                                   "de bază" if c.is_main_job or c.cumul_kind == "baza" else "cumul"),
                    "position": c.position, "department": depts.get(c.department_id) if c.department_id else None,
                    "projects": projects})  # fmt: skip
    return out


@router.get("/contracts/{contract_id}", response_model=ContractOut)
def get_contract(contract_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _contract_out(_get_contract(db, ctx, contract_id))


@router.post("/contracts/{contract_id}/document", response_model=ContractOut)
def contract_document(contract_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Documentul „Contract” (fără înregistrări) la care se atașează originalul semnat; îl creează o singură dată."""
    ctx.require(POSTING_ROLES)
    c = _get_contract(db, ctx, contract_id)
    if c.document_id is None:
        doc = Document(organization_id=ctx.organization_id, type=DocumentType.contract, doc_number=c.number, doc_date=c.start_date,
                       total_amount=c.gross_amount, currency="MDL", uploaded_by=ctx.user.id)  # fmt: skip
        db.add(doc)
        db.flush()
        c.document_id = doc.id
        write_audit(db, action="create", entity="documents", entity_id=doc.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                    new_values={"type": "contract", "contract_id": str(c.id)})  # fmt: skip
        db.commit()
    return _contract_out(_get_contract(db, ctx, contract_id))


class ContractDocIn(BaseModel):
    doc_number: str = Field(min_length=1, max_length=60)
    doc_date: date
    total_amount: Decimal | None = Field(default=None, ge=0)


class ContractDocOut(BaseModel):
    id: uuid.UUID
    type: str | None
    doc_number: str | None
    doc_date: date | None
    total_amount: Decimal | None


def _contract_docs(db: Session, c: Contract) -> list[ContractDocOut]:
    docs = db.scalars(
        select(Document).join(ContractDocument, ContractDocument.document_id == Document.id)
        .where(ContractDocument.contract_id == c.id).order_by(Document.doc_date, Document.doc_number)
    ).all()  # fmt: skip
    return [ContractDocOut(id=d.id, type=d.type.value if d.type else None, doc_number=d.doc_number, doc_date=d.doc_date,
                           total_amount=d.total_amount) for d in docs]  # fmt: skip


@router.get("/contracts/{contract_id}/documents", response_model=list[ContractDocOut])
def contract_documents(contract_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Actele de recepție și celelalte documente ale contractului (doar originale, fără înregistrări)."""
    return _contract_docs(db, _get_contract(db, ctx, contract_id))


@router.post("/contracts/{contract_id}/documents", response_model=list[ContractDocOut], status_code=status.HTTP_201_CREATED)
def add_contract_document(contract_id: uuid.UUID, body: ContractDocIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Un act de recepție al contractului, pentru originalul semnat (plata se face separat, prin calcul / ordin)."""
    ctx.require(POSTING_ROLES)
    c = _get_contract(db, ctx, contract_id)
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.act, doc_number=body.doc_number.strip(), doc_date=body.doc_date,
                   total_amount=body.total_amount, currency="MDL", uploaded_by=ctx.user.id)  # fmt: skip
    db.add(doc)
    db.flush()
    db.add(ContractDocument(contract_id=c.id, document_id=doc.id))
    write_audit(db, action="create", entity="documents", entity_id=doc.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"type": "act", "contract_id": str(c.id)})  # fmt: skip
    db.commit()
    return _contract_docs(db, c)


@router.get("/contracts/{contract_id}/net-to-gross")
def contract_net_to_gross(contract_id: uuid.UUID, year: int, month: int, net: Decimal, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Salariul brut pentru un net dorit (1C „Calculul salariului de la net la brut”)."""
    from app.payroll.net_to_gross import net_to_gross

    if not (1 <= month <= 12) or net <= 0:
        raise HTTPException(status_code=422, detail="Luna 1–12 și netul pozitiv")
    r = net_to_gross(db, _get_contract(db, ctx, contract_id), year, month, net)
    return {"gross": str(r.gross), "cnam": str(r.cnam), "income_tax": str(r.income_tax), "net": str(r.net), "formula": r.formula}


@router.get("/salary-calculator")
def salary_calculator(
    amount: Decimal, basis: str = "gross", on_date: date | None = None, personal: bool = True, major: bool = False,
    dependents: int = 0, it_park: bool | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db),
) -> dict:  # fmt: skip
    """Calculator brut – net – total pe o lună (fără cumul anual): una din cele trei sume dă celelalte două."""
    from app.payroll.calc import it_park_resident
    from app.payroll.salary_calc import calculate

    if amount <= 0 or basis not in ("net", "gross", "total") or not (0 <= dependents <= 20):
        raise HTTPException(status_code=422, detail="Suma pozitivă; baza: net, gross sau total")
    on = on_date or date.today()
    if it_park is None:
        it_park = it_park_resident(db, ctx.organization_id, on)
    try:
        r = calculate(db, amount=amount, basis=basis, on=on, personal=personal, major=major, dependents=dependents, it_park=it_park)
    except PostingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    out = {k: str(getattr(r, k)) for k in ("gross", "cnas", "cnam", "exemptions", "taxable", "income_tax", "net", "total")}
    return {**out, "rates": r.rates, "it_park": it_park}


@router.post("/contracts", response_model=ContractOut, status_code=status.HTTP_201_CREATED)
def create_contract(body: ContractIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _validate_contract(db, ctx, body, None)
    contract = Contract()
    _apply_contract(contract, body)
    db.add(contract)
    db.flush()
    write_audit(
        db,
        action="create",
        entity="contracts",
        entity_id=contract.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        new_values={"type": body.type.value, "gross_amount": str(body.gross_amount), "number": body.number},
    )
    db.commit()
    return _contract_out(_get_contract(db, ctx, contract.id))


@router.put("/contracts/{contract_id}", response_model=ContractOut)
def update_contract(
    contract_id: uuid.UUID, body: ContractIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
):
    """Modificarea se aplică calculelor viitoare; lunile calculate rămân înghețate în payroll_entries."""
    ctx.require(POSTING_ROLES)
    contract = _get_contract(db, ctx, contract_id)
    _validate_contract(db, ctx, body, contract.id)
    calculated = db.scalar(select(func.count()).select_from(PayrollEntry).where(PayrollEntry.contract_id == contract.id))
    if calculated and body.person_id != contract.person_id:
        # lunile calculate citesc persoana prin contract: nu o schimbăm retroactiv
        raise HTTPException(status.HTTP_409_CONFLICT, "Contractul are salarii calculate: persoana nu se mai schimbă (încheiați un contract nou)")
    if body.type != contract.type:
        # tipul (CIM / civil) se poate îndrepta cât timp nicio lună calculată aici nu e închisă (lunile aduse din 1C
        # păstrează cifrele din 1C); lunile deschise se recalculează
        closed_here = [
            e for e, closed in db.execute(
                select(PayrollEntry, PayrollPeriod.is_closed).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                .where(PayrollEntry.contract_id == contract.id)
            ).all() if closed and (e.calc_details or {}).get("source") != "1C"
        ]  # fmt: skip
        if closed_here:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "Contractul are luni calculate și închise: tipul nu se mai schimbă (încheiați un contract nou)")  # fmt: skip
    old = {"type": contract.type.value, "gross_amount": str(contract.gross_amount), "end_date": str(contract.end_date)}
    _apply_contract(contract, body)
    db.flush()
    write_audit(
        db,
        action="update",
        entity="contracts",
        entity_id=contract.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        old_values=old,
        new_values={"type": body.type.value, "gross_amount": str(body.gross_amount), "end_date": str(body.end_date)},
    )
    db.commit()
    return _contract_out(_get_contract(db, ctx, contract.id))


@router.post("/contracts/{contract_id}/exemptions", response_model=ContractOut, status_code=status.HTTP_201_CREATED)
def add_exemption(
    contract_id: uuid.UUID, body: ExemptionIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
):
    """Adaugă o cerere de scutire (personală, soț/soție, persoane întreținute) la CIM de bază."""
    ctx.require(POSTING_ROLES)
    contract = _get_contract(db, ctx, contract_id)
    if not (contract.type == ContractType.cim and contract.is_main_job):
        raise _unprocessable("Scutirile se acordă doar la contractul individual de muncă de bază")
    _validate_exemption(db, body)
    contract.exemptions.append(ExemptionClaim(person_id=contract.person_id, **body.model_dump()))
    db.flush()
    write_audit(
        db, action="create", entity="exemption_claims", entity_id=contract.id, organization_id=ctx.organization_id,
        user_id=ctx.user.id, new_values=body.model_dump(mode="json"),
    )  # fmt: skip
    db.commit()
    return _contract_out(_get_contract(db, ctx, contract.id))


@router.delete("/contracts/{contract_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_contract(contract_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    contract = _get_contract(db, ctx, contract_id)
    if db.scalar(select(func.count()).select_from(PayrollEntry).where(PayrollEntry.contract_id == contract.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Contractul are salarii calculate; nu se poate șterge")
    db.delete(contract)
    write_audit(
        db,
        action="delete",
        entity="contracts",
        entity_id=contract_id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
    )
    db.commit()


# ───────────────────────── rezultatele calculului ─────────────────────────


class PayrollEntryOut(BaseModel):
    id: uuid.UUID
    contract_id: uuid.UUID
    contract_type: ContractType
    contract_number: str | None
    person_id: uuid.UUID
    person_name: str
    income_code: str
    period_start: date | None
    period_end: date | None
    gross: Decimal
    cnas_employer: Decimal | None
    cnam_employee: Decimal | None
    personal_exemption: Decimal | None
    dependents_exemption: Decimal | None
    taxable_income: Decimal | None
    income_tax: Decimal | None
    net: Decimal | None
    sick_benefit: Decimal | None = None
    calc_details: dict | None
    paid_on: date | None = None  # data îndreptării către plată a rândului (IPC21 în luna ei)


class PayrollPeriodOut(BaseModel):
    year: int
    month: int
    calculated: bool
    is_closed: bool
    paid_on: date | None = None  # data plății salariului (gol = luna următoare)
    has_payments: bool = False  # există ordine pe calculul lunii: calculul nu se mai reface până nu se șterg
    entries: list[PayrollEntryOut]
    totals: dict[str, Decimal]


@router.get("/payroll/{year}/{month}", response_model=PayrollPeriodOut)
def payroll_period(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Statul de plată al lunii (rezultatele înghețate ale pasului „Calculul salariului”)."""
    period = get_period(db, ctx.organization_id, year, month)
    rows = period_entries(db, ctx.organization_id, year, month)
    entries = [
        PayrollEntryOut(
            id=r.entry.id,
            contract_id=r.contract.id,
            contract_type=r.contract.type,
            contract_number=r.contract.number,
            person_id=r.person.id,
            person_name=r.person.full_name,
            **{
                k: getattr(r.entry, k)
                for k in (
                    "income_code", "period_start", "period_end", "gross", "cnas_employer", "cnam_employee",
                    "personal_exemption", "dependents_exemption", "taxable_income", "income_tax", "net", "sick_benefit", "calc_details", "paid_on",
                )
            },
        )  # fmt: skip
        for r in rows
    ]
    totals = {
        k: sum((getattr(e, k) or Decimal(0) for e in entries), Decimal(0))
        for k in ("gross", "cnas_employer", "cnam_employee", "income_tax", "net")
    }
    return PayrollPeriodOut(
        year=year,
        month=month,
        calculated=bool(entries),
        is_closed=bool(period and period.is_closed),
        paid_on=period.paid_on if period else None,
        has_payments=bool(period and _entries_in_payments(db, period)),
        entries=entries,
        totals=totals,
    )


class PaidOnIn(BaseModel):
    paid_on: date | None = Field(default=None, description="data plății salariului lunii; gol = luna următoare")


@router.put("/payroll/{year}/{month}/paid-on", response_model=PayrollPeriodOut)
def set_paid_on(year: int, month: int, body: PaidOnIn, ctx: OrgContext = Depends(get_org_context),
                db: Session = Depends(get_db)):  # fmt: skip
    """Data plății: scutirile se dau o dată pe luna plății (dacă salariile a două luni se plătesc în aceeași lună,
    a doua lună nu mai primește scutiri) — se pune înainte de calcul."""
    ctx.require(POSTING_ROLES)
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna nu este validă")
    if body.paid_on is not None and body.paid_on < date(year, month, 1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Salariul nu se poate plăti înainte de luna lui")
    period = get_period(db, ctx.organization_id, year, month)
    if period is None:
        period = PayrollPeriod(organization_id=ctx.organization_id, year=year, month=month)
        db.add(period)
    period.paid_on = body.paid_on
    db.commit()
    return payroll_period(year, month, ctx, db)


class GroupedPaymentIn(BaseModel):
    tax_kind: str
    bank_account_id: uuid.UUID
    doc_number: str | None = None  # gol: următorul număr de ordin
    doc_date: date
    grant_id: uuid.UUID | None = None
    purpose_limit: int = Field(default=210, ge=50, le=1000, description="OTP — 210; MAIB — 2 × 220 (DE1 + DE2)")
    beneficiary_name: str | None = None
    beneficiary_iban: str | None = None
    beneficiary_idno: str | None = None
    counterparty_id: uuid.UUID | None = Field(default=None, description="beneficiarul (de ex. Ministerul Finanțelor)")
    counterparty_bank_account_id: uuid.UUID | None = None
    is_urgent: bool = False


class GroupedLineOut(BaseModel):
    person_id: uuid.UUID | None
    person_name: str | None
    grant_id: uuid.UUID | None
    amount: Decimal


class GroupedPaymentOut(BaseModel):
    document_id: uuid.UUID
    doc_number: str | None
    doc_date: date | None
    tax_kind: str | None
    amount: Decimal | None
    purpose: str | None
    is_posted: bool | None
    beneficiary_name: str | None = None
    beneficiary_iban: str | None = None
    lines: list[GroupedLineOut]


def _grouped_out(db: Session, doc, order) -> GroupedPaymentOut:
    names = dict(
        db.execute(
            select(Person.id, Person.full_name).where(Person.id.in_({ln.person_id for ln in order.lines}))
        ).all()
    )
    return GroupedPaymentOut(
        document_id=doc.id,
        doc_number=doc.doc_number,
        doc_date=doc.doc_date,
        tax_kind=order.tax_kind,
        amount=doc.total_amount,
        purpose=order.purpose,
        is_posted=doc.is_posted,
        beneficiary_name=order.beneficiary_name,
        beneficiary_iban=order.beneficiary_iban,
        lines=[
            GroupedLineOut(
                person_id=ln.person_id, person_name=names.get(ln.person_id), grant_id=ln.grant_id, amount=ln.amount
            )
            for ln in order.lines
        ],
    )


@router.get("/payroll/{year}/{month}/grouped-payments", response_model=list[GroupedPaymentOut])
def list_grouped_payments(
    year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
):
    entry_ids = [r.entry.id for r in period_entries(db, ctx.organization_id, year, month)]
    if not entry_ids:
        return []
    order_ids = select(PaymentOrderLine.payment_order_id).where(PaymentOrderLine.payroll_entry_id.in_(entry_ids))
    rows = db.execute(
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(
            Document.organization_id == ctx.organization_id,
            PaymentOrder.kind == "grouped_tax",
            PaymentOrder.id.in_(order_ids),
            Document.deletion_mark.is_not(True),
        )
        .order_by(Document.doc_date, Document.doc_number)
    ).all()
    return [_grouped_out(db, doc, order) for doc, order in rows]


@router.post(
    "/payroll/{year}/{month}/grouped-payments", response_model=GroupedPaymentOut, status_code=status.HTTP_201_CREATED
)
def create_grouped(
    year: int,
    month: int,
    body: GroupedPaymentIn,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
):
    """Plata cumulată (docs/09 §3): un ordin pe tip de obligație (și, opțional, pe grant), cu rânduri pe persoane."""
    ctx.require(POSTING_ROLES)
    if body.tax_kind not in TAX_KINDS:
        raise _unprocessable("Tipul plății: income_tax, cnas, cnam sau net_salary")
    from app.documents.payments_router import next_number

    data = body.model_dump()
    data["doc_number"] = (body.doc_number or "").strip() or next_number(db, ctx.organization_id)
    try:
        doc, order = create_grouped_payment(
            db, ctx.organization_id, GroupedPaymentInput(year=year, month=month, **data), ctx.user.id
        )
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    if body.tax_kind == "net_salary":
        from app.storage.service import payroll_paid

        payroll_paid(db, ctx.organization_id, year, month)
    return _grouped_out(db, doc, order)


@router.delete("/grouped-payments/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_grouped(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    try:
        delete_grouped_payment(db, ctx.organization_id, document_id, ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()


# ───────────────────────── pontaj și indemnizații de boală ─────────────────────────


class PayrollInputIn(BaseModel):
    worked_days: int | None = Field(default=None, ge=0, le=31, description="CIM: zile lucrate; gol = toate zilele lucrătoare")
    sick_benefit: Decimal = Field(default=Decimal(0), ge=0, max_digits=15, decimal_places=2)
    act_amount: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2,
                                       description="contract civil: suma din actul lunii; gol sau 0 = prestatorul nu e ales în lună")  # fmt: skip


class PayrollInputOut(BaseModel):
    contract_id: uuid.UUID
    person_name: str
    contract_type: ContractType
    contract_number: str | None
    working_days: int  # zilele lucrătoare ale perioadei contractului în lună
    worked_days: int | None
    sick_benefit: Decimal
    act_amount: Decimal | None = None
    contract_amount: Decimal | None = None  # suma lunară din contract (brut sau total, ca în contract)
    amount_basis: str = "gross"


def _available_days(contract: Contract, start: date, end: date, db: Session | None = None) -> int:
    """Zilele graficului de lucru al contractului în perioada lui din lună."""
    from sqlalchemy.orm import object_session

    from app.payroll.schedule import schedule_days

    return schedule_days(db or object_session(contract), contract, max(start, contract.start_date), min(end, contract.end_date) if contract.end_date else end)


@router.get("/payroll-inputs/{year}/{month}", response_model=list[PayrollInputOut])
def list_payroll_inputs(
    year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[PayrollInputOut]:
    start, end = month_bounds(year, month)
    contracts = active_contracts(db, ctx.organization_id, start, end)
    saved = {
        i.contract_id: i
        for i in db.scalars(
            select(PayrollInput).where(
                PayrollInput.year == year,
                PayrollInput.month == month,
                PayrollInput.contract_id.in_([c.id for c in contracts]),
            )
        )
    }
    return [
        PayrollInputOut(
            contract_id=c.id, person_name=c.person.full_name, contract_type=c.type, contract_number=c.number,
            working_days=_available_days(c, start, end),
            worked_days=saved[c.id].worked_days if c.id in saved else None,
            sick_benefit=saved[c.id].sick_benefit if c.id in saved else Decimal(0),
            act_amount=saved[c.id].act_amount if c.id in saved else None,
            contract_amount=c.gross_amount, amount_basis=c.amount_basis or "gross",
        )  # fmt: skip
        for c in contracts
    ]


@router.put("/payroll-inputs/{year}/{month}/{contract_id}", response_model=PayrollInputOut)
def put_payroll_input(
    year: int,
    month: int,
    contract_id: uuid.UUID,
    body: PayrollInputIn,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> PayrollInputOut:
    """Pontajul și indemnizația se aplică la următorul calcul al lunii (pasul „Calculul salariului”)."""
    ctx.require(POSTING_ROLES)
    contract = _get_contract(db, ctx, contract_id)
    start, end = month_bounds(year, month)
    if contract.start_date > end or (contract.end_date and contract.end_date < start):
        raise _unprocessable("Contractul nu este activ în luna aleasă")
    available = _available_days(contract, start, end)
    if body.act_amount is not None and contract.type == ContractType.cim:
        raise _unprocessable("Suma din act se pune doar la contractele civile")
    if body.worked_days is not None:
        if contract.type != ContractType.cim:
            raise _unprocessable("Pontajul se aplică doar contractelor individuale de muncă")
        if body.worked_days > available:
            raise _unprocessable(f"Perioada contractului în lună are doar {available} zile lucrătoare")
    period = get_period(db, ctx.organization_id, year, month)
    if period is not None and period.is_closed:
        raise _unprocessable(f"Salariile pe {month:02d}.{year} sunt închise")
    row = db.scalar(
        select(PayrollInput).where(
            PayrollInput.contract_id == contract.id, PayrollInput.year == year, PayrollInput.month == month
        )
    )
    old = ({"worked_days": row.worked_days, "sick_benefit": str(row.sick_benefit),
            "act_amount": None if row.act_amount is None else str(row.act_amount)} if row else None)  # fmt: skip
    if row is None:
        row = PayrollInput(contract_id=contract.id, year=year, month=month)
        db.add(row)
    row.worked_days, row.sick_benefit, row.act_amount = body.worked_days, body.sick_benefit, body.act_amount
    db.flush()
    write_audit(
        db, action="update", entity="payroll_inputs", entity_id=row.id, organization_id=ctx.organization_id,
        user_id=ctx.user.id, old_values=old, new_values={"worked_days": body.worked_days, "sick_benefit": str(body.sick_benefit),
                                                         "act_amount": None if body.act_amount is None else str(body.act_amount)},
    )  # fmt: skip
    db.commit()
    return PayrollInputOut(
        contract_id=contract.id, person_name=contract.person.full_name, contract_type=contract.type,
        contract_number=contract.number, working_days=available, worked_days=row.worked_days, sick_benefit=row.sick_benefit,
        act_amount=row.act_amount, contract_amount=contract.gross_amount, amount_basis=contract.amount_basis or "gross",
    )  # fmt: skip


# ───────────────────────── cotele ─────────────────────────


class TaxRateOut(BaseModel):
    id: uuid.UUID
    code: str
    applies_to: ContractType | None
    value: Decimal
    is_percent: bool | None
    valid_from: date
    valid_to: date | None
    legal_basis: str | None

    model_config = {"from_attributes": True}


@router.get("/tax-rates", response_model=list[TaxRateOut])
def list_tax_rates(
    on_date: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
):
    """Cotele cu valabilitate (comune tuturor organizațiilor); `on_date` = doar cele în vigoare la dată."""
    query = select(TaxRate).order_by(TaxRate.code, TaxRate.valid_from)
    if on_date:
        query = query.where(TaxRate.valid_from <= on_date, or_(TaxRate.valid_to.is_(None), TaxRate.valid_to >= on_date))
    return list(db.scalars(query))


# ───────────────────────── IPC21 ─────────────────────────


class Table1RowOut(BaseModel):
    row: str
    code: str
    title: str
    c4: Decimal
    c5: Decimal
    c6: Decimal


class NominalRowOut(BaseModel):
    no: int
    person_id: uuid.UUID
    full_name: str
    idnp_masked: str
    cpas: str | None
    period_start: date | None
    period_end: date | None
    insured_category: str | None
    tariff: Decimal
    function_code: str | None
    base: Decimal
    sick_benefit: Decimal
    contribution: Decimal


class Ipc21Out(BaseModel):
    year: int
    month: int
    table1: list[Table1RowOut]
    total: Table1RowOut
    control_sum: Decimal
    annex: list[dict]
    nominal: list[NominalRowOut]
    tariffs: list[dict]
    breakdown: list[dict]
    errors: list[str]


@router.get("/reports/ipc21/{year}/{month}", response_model=Ipc21Out)
def ipc21_report(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    try:
        r = ipc21.build(db, ctx.organization_id, year, month)
    except PostingError as exc:
        raise http_error(exc) from None
    return Ipc21Out(
        year=year,
        month=month,
        table1=[Table1RowOut(**vars(x)) for x in r.table1],
        total=Table1RowOut(**vars(r.total)),
        control_sum=r.control_sum,
        annex=r.annex,
        nominal=[
            NominalRowOut(**{k: v for k, v in vars(n).items() if k != "idnp"}, idnp_masked=crypto.mask(n.idnp))
            for n in r.nominal
        ],
        tariffs=r.tariffs,
        breakdown=r.breakdown,
        errors=r.errors,
    )


@router.get("/reports/ipc21/{year}/{month}/xml")
def ipc21_xml(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Fișierul XML; cu erori de verificare (docs/05 §5) nu se exportă."""
    ctx.require(POSTING_ROLES)
    try:
        r = ipc21.build(db, ctx.organization_id, year, month)
    except PostingError as exc:
        raise http_error(exc) from None
    if r.errors:
        raise _unprocessable("IPC21 are erori de verificare: " + "; ".join(r.errors))
    write_audit(
        db,
        action="export",
        entity="tax_reports",
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        new_values={"form": "IPC21", "period": f"{month:02d}.{year}"},
    )
    db.commit()
    return Response(
        content=ipc21.to_xml(r),
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="IPC21_{year}_{month:02d}.xml"'},
    )


class Irm19RowOut(BaseModel):
    no: int
    full_name: str
    idnp: str
    cpas: str | None
    category: str
    date_from: date | None
    date_to: date | None
    event_code: str | None
    event_label: str | None
    reason_code: str | None
    reason: str | None
    event_date: date


class Irm19Out(BaseModel):
    year: int
    month: int
    rows: list[Irm19RowOut]
    errors: list[str]


@router.get("/reports/irm19/{year}/{month}", response_model=Irm19Out)
def irm19_view(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """IRM19 pentru ecran: angajări (01/05) și încetări (02) cu temeiul și data evenimentului."""
    if not 1 <= month <= 12:
        raise _unprocessable("Luna trebuie să fie între 1 și 12")
    r = irm19.build(db, ctx.organization_id, year, month)
    rows = [Irm19RowOut(no=x.no, full_name=x.full_name, idnp=x.idnp, cpas=x.cpas, category=x.category, date_from=x.date_from,
                        date_to=x.date_to, event_code=x.event_code, event_label=irm19.EVENTS.get(x.event_code or ""),
                        reason_code=x.reason_code, reason=x.reason, event_date=x.event_date) for x in r.rows]
    return Irm19Out(year=year, month=month, rows=rows, errors=r.errors)


@router.get("/reports/irm19/{year}/{month}/xml")
def irm19_xml(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """IRM19 — angajările lunii; cu erori de verificare nu se exportă."""
    ctx.require(POSTING_ROLES)
    if not 1 <= month <= 12:
        raise _unprocessable("Luna trebuie să fie între 1 și 12")
    r = irm19.build(db, ctx.organization_id, year, month)
    if r.errors:
        raise _unprocessable("IRM19 are erori de verificare: " + "; ".join(r.errors))
    write_audit(
        db,
        action="export",
        entity="tax_reports",
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        new_values={"form": "IRM19", "period": f"{month:02d}.{year}"},
    )
    db.commit()
    return Response(
        content=irm19.to_xml(r),
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="IRM19_{year}_{month:02d}.xml"'},
    )


# ───────────────────────── decontările cu bugetul pe salarii ─────────────────────────


class TaxFixIn(BaseModel):
    document_id: uuid.UUID
    tax_kind: str = Field(pattern="^(income_tax|cnas|cnam)$")
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


class TaxDiffIn(BaseModel):
    tax_kind: str = Field(pattern="^(income_tax|cnas|cnam)$")
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    bank_account_id: uuid.UUID
    doc_date: date


@router.get("/tax-settlements/{year}")
def tax_settlements(year: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    """Impozitele pe salarii calculate vs. plătite, pe lună, cu greșelile găsite în ordinele de plată."""
    from app.payroll.tax_settle import settlements

    return [{
        "year": s.year, "month": s.month, "tax_kind": s.tax_kind, "calculated": str(s.calculated), "paid": str(s.paid),
        "difference": str(s.difference), "issues": s.issues,
        "orders": [{"document_id": str(o.document_id), "number": o.number, "date": o.doc_date.isoformat() if o.doc_date else None,
                    "amount": str(o.amount), "kind": o.kind, "is_posted": o.is_posted, "purpose": o.purpose} for o in s.orders],
    } for s in settlements(db, ctx.organization_id, year)]  # fmt: skip


@router.post("/tax-settlements/reclassify")
def tax_reclassify(body: TaxFixIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Corectează ordinul: devine plată de impozitul și luna corectă, repartizată pe persoane, și se reînregistrează."""
    from app.payroll.tax_settle import reclassify

    ctx.require(POSTING_ROLES)
    try:
        doc = reclassify(db, ctx.organization_id, body.document_id, body.tax_kind, body.year, body.month, ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    db.commit()
    return {"document_id": str(doc.id), "is_posted": bool(doc.is_posted)}


@router.post("/tax-settlements/difference", status_code=status.HTTP_201_CREATED)
def tax_difference(body: TaxDiffIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Ordinul de plată (ciornă) pentru suma rămasă neplătită din impozitul lunii."""
    from app.payroll.tax_settle import difference_order

    ctx.require(POSTING_ROLES)
    try:
        doc = difference_order(db, ctx.organization_id, body.year, body.month, body.tax_kind, body.bank_account_id, body.doc_date, ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    db.commit()
    return {"document_id": str(doc.id), "amount": str(doc.total_amount)}
