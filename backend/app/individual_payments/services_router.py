"""„Contract de prestări servicii” → act → plată (Codul fiscal art. 90: impozitul reținut la sursă, cod PL, IPC21 rândul 31).

Două căi, alese de contabil pe fiecare contract (programul nu decide în locul lui):
- **doar impozitul reținut** („plată pentru servicii”, ca documentul 1C „Перечисление за услуги”): actul lunii devine
  documentul „Plată către persoană fizică” (tipul „Servicii de la titular de patentă”, fără rețineri),
  Dt cheltuieli — Kt 544, Dt 544 — Kt 534; plata sumei nete: Bancă / Casă → „Plată către persoană fizică”
  (Dt 544 — Kt 242 / 241). CNAS și CNAM nu se calculează pe această cale;
- **prin salarizare** (contractul civil de până acum): CNAS + CNAM + impozit, cu cotele din `tax_rates` pentru
  contractul civil, Tabelul 2 din IPC21.

Conversia: contractul civil calculat ca salariu trece pe calea „doar impozitul reținut” pentru lunile alese —
întâi previzualizarea (ce se schimbă la impozit, CNAM, CNAS și luna din IPC21), apoi aplicarea.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.enums import ContractType, DocumentType
from app.documents.models import Document, PaymentOrderLine
from app.grants.models import BudgetLine, Grant
from app.individual_payments.posting import compute, post
from app.month_close.depreciation import month_bounds
from app.payroll.models import (
    Contract,
    ContractFunding,
    IndividualPayment,
    PayrollEntry,
    PayrollInput,
    PayrollPeriod,
    Person,
)
from app.posting.engine import PostingError
from app.posting.router import http_error

router = APIRouter(prefix="/organizations/{organization_id}/service-contracts", tags=["prestări servicii"])
CENT = Decimal("0.01")
MODES = {
    "payroll": "Contract de prestări servicii: impozit 12%, CAS 24%, CNAM 9%, fără scutiri (se calculează la Salarii)",
    "services": "Prestator cu patentă de întreprinzător: fără rețineri și fără contribuții (le achită el), nu intră în IPC21",
}
MODE_NOTE = ("Plata pentru servicii către o persoană fizică fără patentă se tratează ca salariu la reținerea impozitului "
             "(Codul fiscal art. 88 alin.(5)): impozit 12%, CAS 24%, CNAM 9%, fără scutiri. Doar titularul de patentă "
             "se plătește fără rețineri; cereți copia patentei valabile în perioada serviciilor.")


class ContractIn(BaseModel):
    person_id: uuid.UUID
    number: str = Field(min_length=1, max_length=40)
    start_date: date
    end_date: date | None = None
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)  # onorariul lunar / suma contractului
    budget_line_id: uuid.UUID | None = None
    mode: str = Field(pattern="^(services|payroll)$")  # alegerea e obligatorie


class ModeIn(BaseModel):
    mode: str = Field(pattern="^(services|payroll)$")
    services_from: date | None = None  # gol = de la începutul contractului
    patent_number: str | None = Field(default=None, max_length=40)
    patent_valid_to: date | None = None


class PatentIn(BaseModel):
    """Patenta reînnoită (alt număr / altă dată de valabilitate)."""

    patent_number: str = Field(min_length=1, max_length=40)
    patent_valid_to: date


class ActIn(BaseModel):
    doc_number: str = Field(min_length=1, max_length=40)
    act_date: date
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)  # suma brută din act
    payment_date: date | None = None
    post: bool = True


class ActOut(BaseModel):
    document_id: uuid.UUID
    doc_number: str | None
    accrual_date: date
    payment_date: date | None
    gross: Decimal
    income_tax: Decimal | None
    net: Decimal | None
    budget_line_id: uuid.UUID | None
    is_posted: bool | None


class ServiceContractOut(BaseModel):
    contract_id: uuid.UUID
    person_id: uuid.UUID
    person_name: str
    number: str | None
    start_date: date
    end_date: date | None
    amount: Decimal
    mode: str
    mode_label: str
    services_from: date | None
    patent_number: str | None = None
    patent_valid_to: date | None = None
    warnings: list[str] = []
    acts: list[ActOut] = []


class PeriodIn(BaseModel):
    date_from: date  # prima lună (orice zi din ea)
    date_to: date  # ultima lună


class MonthRow(BaseModel):
    year: int
    month: int
    status: str  # convert / skip / blocked
    reason: str | None = None
    gross: Decimal = Decimal(0)
    before_income_tax: Decimal = Decimal(0)
    before_cnam: Decimal = Decimal(0)
    before_cnas: Decimal = Decimal(0)
    before_ipc21_month: str | None = None
    after_income_tax: Decimal = Decimal(0)
    after_ipc21_month: str | None = None
    accrual_date: date | None = None
    payment_date: date | None = None
    recalc_payroll: bool = False


class ConvertOut(BaseModel):
    contract_id: uuid.UUID
    person_name: str
    rows: list[MonthRow]
    notes: list[str] = []
    applied: bool = False
    created: list[uuid.UUID] = []


def _mode(c: Contract) -> str:
    return "services" if c.services_from is not None else "payroll"


def _acts(db: Session, c: Contract) -> list[ActOut]:
    rows = db.execute(
        select(Document, IndividualPayment).join(IndividualPayment, IndividualPayment.document_id == Document.id)
        .where(IndividualPayment.contract_id == c.id, Document.deletion_mark.is_not(True)).order_by(IndividualPayment.accrual_date)
    ).all()  # fmt: skip
    return [ActOut(document_id=d.id, doc_number=d.doc_number, accrual_date=p.accrual_date, payment_date=p.payment_date, gross=p.gross,
                   income_tax=p.income_tax, net=p.net, budget_line_id=p.budget_line_id, is_posted=d.is_posted) for d, p in rows]  # fmt: skip


def _patent_warnings(c: Contract, acts: list[ActOut]) -> list[str]:
    if c.services_from is None:
        return []
    if not c.patent_number or c.patent_valid_to is None:
        return ["Lipsesc numărul patentei și data până la care e valabilă: fără ele nu se poate verifica scutirea de rețineri"]
    late = [a.doc_number or str(a.accrual_date) for a in acts if a.accrual_date > c.patent_valid_to]
    if late:
        return [f"Patenta {c.patent_number} e valabilă până la {c.patent_valid_to:%d.%m.%Y}, dar actele {', '.join(late)} sunt de după "
                "această dată: fără patentă valabilă se rețin impozit 12%, CAS 24% și CNAM 9%"]  # fmt: skip
    return []


def _out(db: Session, c: Contract) -> ServiceContractOut:
    mode = _mode(c)
    acts = _acts(db, c)
    return ServiceContractOut(
        contract_id=c.id, person_id=c.person_id, person_name=c.person.full_name, number=c.number, start_date=c.start_date,
        end_date=c.end_date, amount=c.gross_amount, mode=mode, mode_label=MODES[mode], services_from=c.services_from,
        patent_number=c.patent_number, patent_valid_to=c.patent_valid_to, warnings=_patent_warnings(c, acts), acts=acts,
    )  # fmt: skip


def _contract(db: Session, ctx: OrgContext, contract_id: uuid.UUID, lock: bool = False) -> Contract:
    q = (select(Contract).join(Person, Person.id == Contract.person_id)
         .where(Contract.id == contract_id, Person.organization_id == ctx.organization_id, Contract.type == ContractType.civil))  # fmt: skip
    c = db.scalar(q.with_for_update(of=Contract) if lock else q.options(selectinload(Contract.funding)))
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contractul civil nu a fost găsit")
    return c


def _bad(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, msg)


@router.get("/meta")
def meta(ctx: OrgContext = Depends(get_org_context)) -> dict:
    return {"modes": MODES, "note": MODE_NOTE}


@router.get("", response_model=list[ServiceContractOut])
def list_contracts(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[ServiceContractOut]:
    rows = db.scalars(
        select(Contract).join(Person, Person.id == Contract.person_id)
        .where(Person.organization_id == ctx.organization_id, Contract.type == ContractType.civil)
        .order_by(Person.full_name, Contract.start_date)
    )  # fmt: skip
    return [_out(db, c) for c in rows]


@router.post("", response_model=ServiceContractOut, status_code=status.HTTP_201_CREATED)
def create_contract(body: ContractIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ServiceContractOut:
    """Contract de prestări servicii nou (contract civil), cu calea de plată aleasă."""
    ctx.require(POSTING_ROLES)
    org = ctx.organization_id
    person = db.scalar(select(Person).where(Person.id == body.person_id, Person.organization_id == org))
    if person is None:
        raise _bad("Persoana nu aparține organizației")
    if body.end_date and body.end_date < body.start_date:
        raise _bad("Sfârșitul contractului e înaintea începutului")
    c = Contract(person_id=person.id, type=ContractType.civil, is_main_job=False, number=body.number.strip(), start_date=body.start_date,
                 end_date=body.end_date, gross_amount=body.amount, services_from=body.start_date if body.mode == "services" else None)  # fmt: skip
    if body.budget_line_id:
        grant_id = db.scalar(select(Grant.id).join(BudgetLine, BudgetLine.grant_id == Grant.id)
                             .where(BudgetLine.id == body.budget_line_id, Grant.organization_id == org))  # fmt: skip
        if grant_id is None:
            raise _bad("Linia de buget nu aparține organizației")
        c.funding = [ContractFunding(grant_id=grant_id, budget_line_id=body.budget_line_id, share_percent=Decimal(100), valid_from=body.start_date)]
    elif db.scalar(select(Grant.id).where(Grant.organization_id == org).limit(1)) is not None:
        raise _bad("Alegeți linia de buget (proiectul) din care se plătește")
    db.add(c)
    db.flush()
    write_audit(db, action="create", entity="contracts", entity_id=c.id, organization_id=org, user_id=ctx.user.id,
                new_values={"type": "civil", "mode": body.mode, "number": c.number})  # fmt: skip
    db.commit()
    db.refresh(c)
    return _out(db, c)


@router.put("/{contract_id}/mode", response_model=ServiceContractOut)
def set_mode(contract_id: uuid.UUID, body: ModeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ServiceContractOut:
    """Calea de plată a contractului. Lunile deja calculate ca salariu se mută doar cu instrumentul de conversie."""
    ctx.require(POSTING_ROLES)
    c = _contract(db, ctx, contract_id)
    if body.mode == "payroll":
        if db.scalar(select(IndividualPayment.id).where(IndividualPayment.contract_id == c.id).limit(1)) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Contractul are acte plătite ca servicii; ștergeți-le întâi")
        c.services_from = None
    else:
        start = body.services_from or c.start_date
        y, m = start.year, start.month
        calculated = db.scalar(
            select(PayrollEntry.id).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
            .where(PayrollEntry.contract_id == c.id, (PayrollPeriod.year * 100 + PayrollPeriod.month) >= y * 100 + m).limit(1)
        )  # fmt: skip
        if calculated is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Din această lună contractul e deja calculat ca salariu; "
                                                          "folosiți „Mută pe plată pentru servicii” (conversia)")  # fmt: skip
        c.services_from = start
        if body.patent_number:
            c.patent_number = body.patent_number.strip()
        if body.patent_valid_to:
            c.patent_valid_to = body.patent_valid_to
    write_audit(db, action="update", entity="contracts", entity_id=c.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"mode": body.mode, "services_from": str(c.services_from) if c.services_from else None})  # fmt: skip
    db.commit()
    return _out(db, c)


def _shares(db: Session, c: Contract, on: date) -> list[tuple[uuid.UUID | None, Decimal]]:
    rows = [f for f in c.funding if f.valid_from <= on and (f.valid_to is None or f.valid_to >= on)]
    if not rows:
        return [(None, Decimal(100))]
    return [(f.budget_line_id, f.share_percent) for f in rows]


def _split(amount: Decimal, shares: list[tuple[uuid.UUID | None, Decimal]]) -> list[tuple[uuid.UUID | None, Decimal]]:
    total = sum((s for _, s in shares), Decimal(0)) or Decimal(100)
    out, left = [], amount
    for i, (line, share) in enumerate(shares):
        part = left if i == len(shares) - 1 else (amount * share / total).quantize(CENT, ROUND_HALF_UP)
        left -= part
        if part > 0:
            out.append((line, part))
    return out


def _make_payments(db: Session, ctx: OrgContext, c: Contract, number: str, accrual: date, payment: date | None, gross: Decimal,
                   do_post: bool) -> list[uuid.UUID]:  # fmt: skip
    org = ctx.organization_id
    has_grants = db.scalar(select(Grant.id).where(Grant.organization_id == org).limit(1)) is not None
    parts = _split(gross, _shares(db, c, accrual))
    if has_grants and any(line is None for line, _ in parts):
        raise PostingError("Contractul nu are linia de buget pe data actului; completați finanțarea contractului")
    created = []
    for i, (line, part) in enumerate(parts, start=1):
        grant_id = db.scalar(select(BudgetLine.grant_id).where(BudgetLine.id == line)) if line else None
        doc = Document(organization_id=org, type=DocumentType.individual_payment, uploaded_by=ctx.user.id, doc_date=accrual,
                       doc_number=number if len(parts) == 1 else f"{number}/{i}", total_amount=part, currency="MDL")  # fmt: skip
        db.add(doc)
        db.flush()
        p = IndividualPayment(document_id=doc.id, person_id=c.person_id, payment_kind="patent", accrual_date=accrual, payment_date=payment,
                              gross=part, budget_line_id=line, grant_id=grant_id, contract_id=c.id)  # fmt: skip
        compute(db, p)
        db.add(p)
        db.flush()
        if do_post:
            post(db, org, doc.id, ctx.user.id)
        created.append(doc.id)
    return created


@router.put("/{contract_id}/patent", response_model=ServiceContractOut)
def set_patent(contract_id: uuid.UUID, body: PatentIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ServiceContractOut:
    """Patenta prestatorului (sau cea reînnoită): numărul și data până la care e valabilă."""
    ctx.require(POSTING_ROLES)
    c = _contract(db, ctx, contract_id)
    c.patent_number, c.patent_valid_to = body.patent_number.strip(), body.patent_valid_to
    write_audit(db, action="update", entity="contracts", entity_id=c.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"patent_number": c.patent_number, "patent_valid_to": str(c.patent_valid_to)})  # fmt: skip
    db.commit()
    return _out(db, c)


@router.post("/{contract_id}/acts", response_model=ServiceContractOut, status_code=status.HTTP_201_CREATED)
def add_act(contract_id: uuid.UUID, body: ActIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ServiceContractOut:
    """Actul de primire a serviciilor: devine „Plată către persoană fizică” (servicii, cod PL), pe linia contractului."""
    ctx.require(POSTING_ROLES)
    c = _contract(db, ctx, contract_id)
    if c.services_from is None or body.act_date < c.services_from.replace(day=1):
        raise _bad("Contractul se plătește prin salarizare la această dată; actul lunii se trece în „Salariile lunii”")
    if c.patent_valid_to is not None and body.act_date > c.patent_valid_to:
        raise _bad(f"Patenta {c.patent_number or ''} a expirat la {c.patent_valid_to:%d.%m.%Y}: actul se plătește ca prestări "
                   "servicii (impozit, CAS, CNAM) sau înregistrați întâi patenta reînnoită")  # fmt: skip
    try:
        _make_payments(db, ctx, c, body.doc_number.strip(), body.act_date, body.payment_date, body.amount, body.post)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return _out(db, c)


# ───────────── conversia: contract civil calculat ca salariu → plată pentru servicii ─────────────


@dataclass
class _Plan:
    rows: list[MonthRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _months(a: date, b: date) -> list[tuple[int, int]]:
    out, y, m = [], a.year, a.month
    while (y, m) <= (b.year, b.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _ym(d: date | None) -> str | None:
    return f"{d.month:02d}.{d.year}" if d else None


def plan_conversion(db: Session, c: Contract, date_from: date, date_to: date) -> _Plan:
    from app.payroll.calc import act_gross

    plan = _Plan()
    if date_to < date_from:
        raise PostingError("Perioada e inversată")
    months = _months(date_from, date_to)
    if len(months) > 36:
        raise PostingError("Alegeți cel mult 36 de luni odată")
    org = c.person.organization_id
    for y, m in months:
        start, end = month_bounds(y, m)
        row = MonthRow(year=y, month=m, status="convert")
        plan.rows.append(row)
        if c.start_date > end or (c.end_date and c.end_date < start):
            row.status, row.reason = "skip", "contractul nu e activ în lună"
            continue
        period = db.scalar(select(PayrollPeriod).where(PayrollPeriod.organization_id == org, PayrollPeriod.year == y, PayrollPeriod.month == m))
        entry = db.scalar(select(PayrollEntry).where(PayrollEntry.period_id == period.id, PayrollEntry.contract_id == c.id)) if period else None
        inp = db.scalar(select(PayrollInput).where(PayrollInput.contract_id == c.id, PayrollInput.year == y, PayrollInput.month == m))
        if entry is not None:
            row.gross = entry.gross
            row.before_income_tax, row.before_cnam, row.before_cnas = entry.income_tax or 0, entry.cnam_employee or 0, entry.cnas_employer or 0
            paid = entry.paid_on or (period.paid_on if period else None)
            row.before_ipc21_month = _ym(paid) or _ym(date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1))
            row.payment_date = entry.paid_on or (period.paid_on if period else None)
            row.recalc_payroll = True
            if (entry.calc_details or {}).get("source") == "1C":
                row.status, row.reason = "blocked", "luna vine din 1C și a fost deja declarată; nu se mută"
            elif period is not None and period.is_closed:
                row.status, row.reason = "blocked", "luna de salarii e închisă"
            elif db.scalar(select(PaymentOrderLine.id).where(PaymentOrderLine.payroll_entry_id == entry.id).limit(1)) is not None:
                row.status, row.reason = "blocked", "salariul lunii e deja în ordinul de plată; anulați ordinul întâi"
        elif inp is not None and inp.act_amount and inp.act_amount > 0:
            row.gross = act_gross(db, c, inp.act_amount, end)
        else:
            row.status, row.reason = "skip", "fără act în lună"
            continue
        if row.status != "blocked" and db.scalar(
            select(IndividualPayment.id).where(IndividualPayment.contract_id == c.id, IndividualPayment.accrual_date.between(start, end),
                                               IndividualPayment.payment_kind.in_(("services", "patent"))).limit(1)) is not None:  # fmt: skip
            row.status, row.reason = "skip", "luna e deja mutată pe plată pentru servicii"
            continue
        # plata pentru servicii: IPC21 ia luna datei calculării — data plății, dacă se știe (ca luna din IPC21 să rămână)
        row.accrual_date = row.payment_date or end
        row.after_income_tax = Decimal(0)  # titular de patentă: fără rețineri
        row.after_ipc21_month = _ym(row.accrual_date)
    if any(r.status == "convert" and r.recalc_payroll for r in plan.rows):
        plan.notes.append("La lunile deja calculate, calculul salariului se refă automat (contractul iese din salarii).")
    if any(r.before_cnas for r in plan.rows if r.status == "convert"):
        plan.notes.append("CNAS și CNAM calculate ca salariu dispar din lunile mutate; verificați dacă trebuie corectate declarațiile depuse.")
    if any(r.status == "blocked" for r in plan.rows):
        plan.notes.append("Lunile blocate rămân cum sunt (programul nu schimbă ce e declarat, închis sau plătit).")
    return plan


@router.post("/{contract_id}/convert/preview", response_model=ConvertOut)
def convert_preview(contract_id: uuid.UUID, body: PeriodIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ConvertOut:
    c = _contract(db, ctx, contract_id)
    try:
        plan = plan_conversion(db, c, body.date_from, body.date_to)
    except PostingError as exc:
        raise http_error(exc) from None
    return ConvertOut(contract_id=c.id, person_name=c.person.full_name, rows=plan.rows, notes=plan.notes)


@router.post("/{contract_id}/convert", response_model=ConvertOut)
def convert_apply(contract_id: uuid.UUID, body: PeriodIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ConvertOut:
    """Aplică conversia pentru lunile „de mutat”: plata pentru servicii înregistrată, actul lunii scos din salarii,
    calculul salariului refăcut unde luna era calculată."""
    from app.month_close.service import _step, get_run, run_step

    ctx.require(POSTING_ROLES)
    c = _contract(db, ctx, contract_id)
    org = ctx.organization_id
    try:
        plan = plan_conversion(db, c, body.date_from, body.date_to)
        todo = [r for r in plan.rows if r.status == "convert"]
        if not todo:
            raise PostingError("Nicio lună de mutat în perioada aleasă")
        created: list[uuid.UUID] = []
        first = date(todo[0].year, todo[0].month, 1)
        for r in todo:
            inp = db.scalar(select(PayrollInput).where(PayrollInput.contract_id == c.id, PayrollInput.year == r.year, PayrollInput.month == r.month))
            if inp is None:
                inp = PayrollInput(contract_id=c.id, year=r.year, month=r.month)
                db.add(inp)
            inp.act_amount = Decimal(0)  # prestatorul nu mai e ales în salariile lunii
            number = f"{c.number or 'PS'}-{r.year}{r.month:02d}"
            created += _make_payments(db, ctx, c, number, r.accrual_date, r.payment_date, r.gross, True)
        # de la prima lună mutată, contractul merge pe plată pentru servicii (lunile de dinainte rămân neatinse)
        last = todo[-1]
        later = db.scalar(
            select(PayrollEntry.id).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
            .where(PayrollEntry.contract_id == c.id, (PayrollPeriod.year * 100 + PayrollPeriod.month) > last.year * 100 + last.month).limit(1)
        )  # fmt: skip
        blocked_after = any(r.status == "blocked" and (r.year, r.month) > (first.year, first.month) for r in plan.rows)
        if later is None and not blocked_after and (c.services_from is None or c.services_from > first):
            c.services_from = first
        elif c.services_from is None:
            plan.notes.append("Lunile de după perioadă rămân pe salarii (au calcul sau sunt blocate); actele lor noi se trec tot acolo.")
        db.flush()
        for r in todo:
            if not r.recalc_payroll:
                continue
            run = get_run(db, org, r.year, r.month)
            if _step(run, "payroll").get("status") == "done":
                run_step(db, org, r.year, r.month, "payroll", ctx.user.id, cascade=False)
            else:  # rândul calculat fără pasul lunii: se scoate doar rândul contractului
                period = db.scalar(select(PayrollPeriod).where(PayrollPeriod.organization_id == org, PayrollPeriod.year == r.year, PayrollPeriod.month == r.month))
                entry = db.scalar(select(PayrollEntry).where(PayrollEntry.period_id == period.id, PayrollEntry.contract_id == c.id))
                if entry is not None:
                    db.delete(entry)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    write_audit(db, action="convert", entity="contracts", entity_id=c.id, organization_id=org, user_id=ctx.user.id,
                new_values={"to": "services", "months": [f"{r.year}-{r.month:02d}" for r in todo], "documents": len(created)})  # fmt: skip
    db.commit()
    return ConvertOut(contract_id=c.id, person_name=c.person.full_name, rows=plan.rows, notes=plan.notes, applied=True, created=created)
