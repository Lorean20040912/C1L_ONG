"""API lotul L5: salariu și cadre (cap. 9 din ghidul 1C)."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.l5 import borderou, reports, service
from app.l5.models import (
    Absence, AccountingParam, Garnishment, HrOrder, PaySheet, PdConsent, PersonAccount, SalaryProject,
)
from app.payroll.models import Person
from app.posting.engine import PostingError
from app.posting.router import http_error

router = APIRouter(prefix="/organizations/{organization_id}/l5", tags=["salarii și cadre (L5)"])


def _run(db: Session, work):
    try:
        result = work()
        db.commit()
        return result
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ───────────── 9.2 parametri ─────────────


class ParamIn(BaseModel):
    scope: str
    ref_key: str = ""
    valid_from: date
    expense_account: str = Field(min_length=3)
    method: str = "accrual"
    cost_item_id: uuid.UUID | None = None
    budget_line_id: uuid.UUID | None = None
    note: str | None = None


class ParamOut(Out):
    id: uuid.UUID
    scope: str
    ref_key: str
    valid_from: date
    expense_account: str
    method: str
    cost_item_id: uuid.UUID | None
    budget_line_id: uuid.UUID | None
    note: str | None


@router.get("/accounting-params", response_model=list[ParamOut])
def list_params(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return list(db.scalars(select(AccountingParam).where(AccountingParam.organization_id == ctx.organization_id)
                           .order_by(AccountingParam.scope, AccountingParam.ref_key, AccountingParam.valid_from.desc())))


@router.put("/accounting-params", response_model=ParamOut)
def put_param(body: ParamIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        p = AccountingParam(organization_id=ctx.organization_id, **body.model_dump())
        service.check_param(db, ctx.organization_id, p)
        existing = db.scalar(select(AccountingParam).where(
            AccountingParam.organization_id == ctx.organization_id, AccountingParam.scope == p.scope,
            AccountingParam.ref_key == p.ref_key, AccountingParam.valid_from == p.valid_from))
        if existing:
            for k, v in body.model_dump().items():
                setattr(existing, k, v)
            existing.ref_key = p.ref_key
            p = existing
        else:
            db.add(p)
        db.flush()
        return p

    return _run(db, work)


@router.delete("/accounting-params/{row_id}", status_code=204)
def delete_param(row_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    row = db.scalar(select(AccountingParam).where(AccountingParam.id == row_id, AccountingParam.organization_id == ctx.organization_id))
    if row is None:
        raise HTTPException(404, "Parametrul nu a fost găsit")
    db.delete(row)
    db.commit()


@router.get("/accounting-params/resolve", response_model=ParamOut | None)
def resolve_param(on_date: date, income_code: str | None = None, person_id: uuid.UUID | None = None,
                  department_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return service.resolve_param(db, ctx.organization_id, on_date, income_code=income_code, person_id=person_id, department_id=department_id)


# ───────────── 9.3 cadre ─────────────


class HrOrderIn(BaseModel):
    kind: str = Field(pattern="^(hire|transfer|dismissal)$")
    order_date: date
    person_id: uuid.UUID
    number: str | None = None
    contract_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    position: str | None = None
    gross_amount: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    cumul_kind: str | None = None
    external_employer: str | None = None
    reason: str | None = None
    unused_leave_days: Decimal | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, max_length=3)
    salary_currency_amount: Decimal | None = Field(default=None, gt=0)
    end_date: date | None = None


class HrOrderOut(Out):
    id: uuid.UUID
    kind: str
    number: str | None
    order_date: date
    person_id: uuid.UUID
    contract_id: uuid.UUID | None
    new_contract_id: uuid.UUID | None
    department_id: uuid.UUID | None
    position: str | None
    gross_amount: Decimal | None
    cumul_kind: str | None
    reason: str | None
    unused_leave_days: Decimal | None
    leave_compensation: Decimal | None


@router.get("/hr-orders", response_model=list[HrOrderOut])
def list_hr_orders(person_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(HrOrder).where(HrOrder.organization_id == ctx.organization_id).order_by(HrOrder.order_date.desc(), HrOrder.created_at.desc())
    if person_id:
        q = q.where(HrOrder.person_id == person_id)
    return list(db.scalars(q))


@router.post("/hr-orders", response_model=HrOrderOut, status_code=201)
def create_hr_order(body: HrOrderIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _run(db, lambda: service.create_hr_order(db, ctx.organization_id, ctx.user.id, **body.model_dump()))


# ───────────── 9.4 absențe ─────────────


class AbsenceIn(BaseModel):
    kind: str
    contract_id: uuid.UUID
    start_date: date
    end_date: date
    number: str | None = None
    amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    contribution_years: Decimal | None = Field(default=None, ge=0)
    note: str | None = None
    percent: Decimal | None = Field(default=None, gt=0, le=100)  # staționare: % din salariul tarifar


class AbsenceOut(Out):
    id: uuid.UUID
    kind: str
    number: str | None
    contract_id: uuid.UUID
    start_date: date
    end_date: date
    calendar_days: int
    base_total: Decimal | None
    base_days: Decimal | None
    avg_daily: Decimal | None
    percent: Decimal | None
    amount: Decimal
    employer_amount: Decimal
    cnas_amount: Decimal
    details: dict | None
    note: str | None


@router.get("/absences", response_model=list[AbsenceOut])
def list_absences(year: int | None = None, month: int | None = None, kind: str | None = None,
                  ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(Absence).where(Absence.organization_id == ctx.organization_id).order_by(Absence.start_date.desc())
    if kind:
        q = q.where(Absence.kind == kind)
    rows = list(db.scalars(q))
    if year:
        def hit(a):
            return any((y, m) == (year, month) if month else y == year for y, m in service.month_range(a.start_date, a.end_date))
        rows = [a for a in rows if hit(a)]
    return rows


@router.post("/absences", response_model=AbsenceOut, status_code=201)
def create_absence(body: AbsenceIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    d = body.model_dump()
    d["start"], d["end"] = d.pop("start_date"), d.pop("end_date")
    return _run(db, lambda: service.create_absence(db, ctx.organization_id, ctx.user.id, **d))


@router.post("/absences/preview", response_model=AbsenceOut)
def preview_absence(body: AbsenceIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Calculul fără înregistrare (media zilnică și sumele)."""
    d = body.model_dump()
    d["start"], d["end"] = d.pop("start_date"), d.pop("end_date")
    try:
        ab = service.create_absence(db, ctx.organization_id, ctx.user.id, **d)
        out = AbsenceOut.model_validate(ab)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.rollback()
    return out


@router.delete("/absences/{absence_id}", status_code=204)
def delete_absence(absence_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _run(db, lambda: service.delete_absence(db, ctx.organization_id, ctx.user.id, absence_id))


# ───────────── 9.4.4 popriri ─────────────


class GarnishmentIn(BaseModel):
    person_id: uuid.UUID
    number: str | None = None
    issuer: str | None = None
    kind: str = "debt"
    method: str
    value: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    max_percent: Decimal = Field(default=Decimal(50), gt=0, le=100)
    total_limit: Decimal | None = Field(default=None, gt=0)
    valid_from: date
    valid_to: date | None = None
    beneficiary_name: str | None = None
    beneficiary_iban: str | None = None
    is_active: bool = True


class GarnishmentOut(GarnishmentIn, Out):
    id: uuid.UUID
    withheld: Decimal


@router.get("/garnishments", response_model=list[GarnishmentOut])
def list_garnishments(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return list(db.scalars(select(Garnishment).where(Garnishment.organization_id == ctx.organization_id).order_by(Garnishment.valid_from.desc())))


@router.post("/garnishments", response_model=GarnishmentOut, status_code=201)
def create_garnishment(body: GarnishmentIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        g = Garnishment(organization_id=ctx.organization_id, **body.model_dump())
        service.check_garnishment(db, ctx.organization_id, g)
        db.add(g)
        db.flush()
        return g

    return _run(db, work)


@router.put("/garnishments/{row_id}", response_model=GarnishmentOut)
def update_garnishment(row_id: uuid.UUID, body: GarnishmentIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        g = db.scalar(select(Garnishment).where(Garnishment.id == row_id, Garnishment.organization_id == ctx.organization_id))
        if g is None:
            raise LookupError("Foaia executivă nu a fost găsită")
        for k, v in body.model_dump().items():
            setattr(g, k, v)
        service.check_garnishment(db, ctx.organization_id, g)
        db.flush()
        return g

    return _run(db, work)


# ───────────── 9.7 proiect salarial, conturi personale ─────────────


class ProjectIn(BaseModel):
    name: str = Field(min_length=2)
    bank_account_id: uuid.UUID
    agreement_number: str | None = None
    agreement_date: date | None = None
    commission_percent: Decimal | None = Field(default=None, ge=0, le=100)
    file_format: str = "dbf"
    is_active: bool = True


class ProjectOut(ProjectIn, Out):
    id: uuid.UUID


@router.get("/salary-projects", response_model=list[ProjectOut])
def list_projects(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return list(db.scalars(select(SalaryProject).where(SalaryProject.organization_id == ctx.organization_id).order_by(SalaryProject.name)))


@router.post("/salary-projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        p = SalaryProject(organization_id=ctx.organization_id, **body.model_dump())
        service.check_salary_project(db, ctx.organization_id, p)
        if db.scalar(select(SalaryProject.id).where(SalaryProject.organization_id == ctx.organization_id, SalaryProject.name == p.name)):
            raise PostingError("Există deja un proiect salarial cu acest nume")
        db.add(p)
        db.flush()
        return p

    return _run(db, work)


class PersonAccountIn(BaseModel):
    project_id: uuid.UUID
    person_id: uuid.UUID
    iban: str
    card_number: str | None = None
    opened_on: date | None = None
    is_active: bool = True


class PersonAccountOut(PersonAccountIn, Out):
    id: uuid.UUID


@router.get("/person-accounts", response_model=list[PersonAccountOut])
def list_person_accounts(project_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(PersonAccount).where(PersonAccount.organization_id == ctx.organization_id)
    if project_id:
        q = q.where(PersonAccount.project_id == project_id)
    return list(db.scalars(q))


@router.put("/person-accounts", response_model=PersonAccountOut)
def put_person_account(body: PersonAccountIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        pa = PersonAccount(organization_id=ctx.organization_id, **body.model_dump())
        service.check_person_account(db, ctx.organization_id, pa)
        existing = db.scalar(select(PersonAccount).where(PersonAccount.project_id == pa.project_id, PersonAccount.person_id == pa.person_id))
        if existing:
            for k, v in body.model_dump().items():
                setattr(existing, k, v)
            existing.iban = pa.iban
            pa = existing
        else:
            db.add(pa)
        db.flush()
        return pa

    return _run(db, work)


# ───────────── borderouri ─────────────


class SheetIn(BaseModel):
    kind: str = Field(pattern="^(cash|bank)$")
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    sheet_date: date
    number: str | None = None
    project_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    note: str | None = None


class SheetLineOut(Out):
    id: uuid.UUID
    person_id: uuid.UUID
    person_name: str | None = None
    net: Decimal
    garnishment: Decimal
    amount: Decimal
    status: str
    iban: str | None
    paid_date: date | None
    payment_document_id: uuid.UUID | None


class SheetOut(Out):
    id: uuid.UUID
    kind: str
    year: int
    month: int
    number: str | None
    sheet_date: date
    status: str
    project_id: uuid.UUID | None
    department_id: uuid.UUID | None
    total: Decimal
    note: str | None
    lines: list[SheetLineOut] = []


def _sheet_out(db: Session, s: PaySheet, with_lines: bool = True) -> SheetOut:

    out = SheetOut.model_validate(s)
    if with_lines:
        lines = service.sheet_lines(db, s.id)
        names = dict(db.execute(select(Person.id, Person.full_name).where(Person.id.in_({ln.person_id for ln in lines}))).all()) if lines else {}
        out.lines = sorted((SheetLineOut.model_validate(ln).model_copy(update={"person_name": names.get(ln.person_id)}) for ln in lines),
                           key=lambda x: x.person_name or "")
    return out


@router.get("/pay-sheets", response_model=list[SheetOut])
def list_sheets(year: int | None = None, month: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(PaySheet).where(PaySheet.organization_id == ctx.organization_id).order_by(PaySheet.year.desc(), PaySheet.month.desc(), PaySheet.created_at.desc())
    if year:
        q = q.where(PaySheet.year == year)
    if month:
        q = q.where(PaySheet.month == month)
    return [_sheet_out(db, s, with_lines=False) for s in db.scalars(q)]


@router.get("/pay-sheets/{sheet_id}", response_model=SheetOut)
def get_sheet(sheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _run(db, lambda: _sheet_out(db, service.get_sheet(db, ctx.organization_id, sheet_id)))


@router.post("/pay-sheets", response_model=SheetOut, status_code=201)
def create_sheet(body: SheetIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _run(db, lambda: _sheet_out(db, service.build_sheet(db, ctx.organization_id, ctx.user.id, **body.model_dump())))


@router.post("/pay-sheets/{sheet_id}/issue", response_model=SheetOut)
def issue_sheet(sheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """9.5 Îndreptarea salariului spre plată."""
    ctx.require(POSTING_ROLES)
    return _run(db, lambda: _sheet_out(db, service.issue_sheet(db, ctx.organization_id, ctx.user.id, sheet_id)))


class PayIn(BaseModel):
    pay_date: date
    line_ids: list[uuid.UUID] | None = None


@router.post("/pay-sheets/{sheet_id}/pay", response_model=SheetOut)
def pay_sheet(sheet_id: uuid.UUID, body: PayIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Plata prin casierie (RKO) sau transferul prin bancă (9.6.2–9.6.3, 9.7.4–9.7.5)."""
    ctx.require(POSTING_ROLES)

    def work():
        service.pay_sheet(db, ctx.organization_id, ctx.user.id, sheet_id, pay_date=body.pay_date, line_ids=body.line_ids)
        return _sheet_out(db, service.get_sheet(db, ctx.organization_id, sheet_id))

    return _run(db, work)


@router.post("/pay-sheets/{sheet_id}/payments/{document_id}/cancel", response_model=SheetOut)
def cancel_payment(sheet_id: uuid.UUID, document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _run(db, lambda: _sheet_out(db, service.cancel_payment(db, ctx.organization_id, ctx.user.id, sheet_id, document_id)))


@router.post("/pay-sheets/{sheet_id}/deposit", response_model=SheetOut)
def deposit(sheet_id: uuid.UUID, body: PayIn | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """9.6.4 Depunerea sumelor neridicate."""
    ctx.require(POSTING_ROLES)

    def work():
        service.deposit_lines(db, ctx.organization_id, ctx.user.id, sheet_id, body.line_ids if body else None)
        return _sheet_out(db, service.get_sheet(db, ctx.organization_id, sheet_id))

    return _run(db, work)


@router.delete("/pay-sheets/{sheet_id}", status_code=204)
def delete_sheet(sheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _run(db, lambda: service.delete_sheet(db, ctx.organization_id, ctx.user.id, sheet_id))


@router.get("/pay-sheets/{sheet_id}/file")
def sheet_file(sheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """9.7.3 Fișierul de transfer către bancă."""
    name, data = _run(db, lambda: service.sheet_file(db, ctx.organization_id, sheet_id))
    return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ───────────── rapoarte ─────────────


@router.get("/reports/{report}/{year}/{month}.xlsx")
def r_xlsx(report: str, year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Raportul de salarii în Excel (aceleași coloane ca pe ecran, totaluri cu formule)."""
    from app.core import xlsx
    from app.l5 import reports_xlsx

    if not 1 <= month <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna trebuie să fie între 1 și 12")
    if report == "borderou-calcul":
        return r_borderou(year, month, "xlsx", None, ctx, db)
    wb = _run(db, lambda: reports_xlsx.build(db, ctx.organization_id, report, year, month))
    return xlsx.send(wb, f"{reports_xlsx.TITLES[report]} {month:02d}-{year}" if report != "unpaid" else reports_xlsx.TITLES[report])


@router.get("/reports/statement/{year}/{month}")
def r_statement(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _run(db, lambda: reports.statement(db, ctx.organization_id, year, month))


@router.get("/reports/borderou-calcul/{year}/{month}.{fmt}")
def r_borderou(year: int, month: int, fmt: str, nr: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Borderou de calcul în formă tipărită: Excel (`xlsx`) sau PDF."""
    if fmt not in ("xlsx", "pdf", "json"):
        raise HTTPException(status_code=404, detail="Format necunoscut")
    d = borderou.build(db, ctx.organization_id, year, month, nr)
    if fmt == "json":  # pentru tiparul din pagină
        conv = lambda v: str(v) if isinstance(v, Decimal) else v  # noqa: E731
        return {**{k: conv(v) for k, v in d.items() if k not in ("rows", "totals")},
                "rows": [{k: conv(v) for k, v in r.items()} for r in d["rows"]], "totals": {k: conv(v) for k, v in d["totals"].items()}}
    if fmt == "xlsx":
        data, mt = borderou.to_xlsx(d), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data, mt = borderou.to_pdf(d), "application/pdf"
    return Response(data, media_type=mt, headers={"Content-Disposition": f'attachment; filename="borderou-calcul-{year}-{month:02d}.{fmt}"'})


@router.get("/reports/payslip/{person_id}/{year}")
def r_payslip(person_id: uuid.UUID, year: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _run(db, lambda: reports.payslip(db, ctx.organization_id, person_id, year))


@router.get("/reports/contributions/{year}/{month}")
def r_contributions(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _run(db, lambda: reports.contributions(db, ctx.organization_id, year, month))


@router.get("/reports/cost-by-project/{year}/{month}")
def r_cost(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _run(db, lambda: reports.cost_by_project(db, ctx.organization_id, year, month))


@router.get("/reports/leave-balance/{year}/{month}")
def r_leave(year: int, month: int, days_per_year: int = 28, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.leave_balance(db, ctx.organization_id, year, month, days_per_year)


@router.get("/reports/hired-dismissed/{year}/{month}")
def r_hired(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.hired_dismissed(db, ctx.organization_id, year, month)


@router.get("/reports/sick-register/{year}/{month}")
def r_sick(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.sick_register(db, ctx.organization_id, year, month)


@router.get("/reports/accruals/{year}/{month}")
def r_accruals(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.accruals_analysis(db, ctx.organization_id, year, month)


@router.get("/reports/labor-cost/{year}/{month}")
def r_labor_cost(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.labor_cost_analysis(db, ctx.organization_id, year, month)


@router.get("/reports/exemptions/{year}/{month}")
def r_exemptions(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.exemptions_control(db, ctx.organization_id, year, month)


@router.get("/reports/unpaid")
def r_unpaid(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.unpaid(db, ctx.organization_id)


class MealIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    nominal: Decimal = Field(gt=0)
    contribution_rate: Decimal = Field(default=Decimal(0), ge=0, le=100)
    expense_account: str = "713"
    contribution_account: str = "533"
    grant_id: uuid.UUID | None = None
    post: bool = False


@router.post("/meal-tickets")
def meal_tickets(body: MealIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Tichete de masă (1C „Calculul tichetelor de masă”): calcul pe zilele lucrate; cu `post` se înregistrează Dt cheltuială — Kt 532.2.1."""
    from app.l5 import meal

    def work():
        rows = meal.calc(db, ctx.organization_id, body.year, body.month, body.nominal, body.contribution_rate)
        doc_id = None
        if body.post:
            ctx.require(POSTING_ROLES)
            doc_id = meal.post(db, ctx.organization_id, ctx.user.id, body.year, body.month, rows, body.expense_account, body.contribution_account, body.grant_id)
        return {"document_id": str(doc_id) if doc_id else None,
                "rows": [{"person_id": str(r.person_id), "name": r.name, "days": r.days, "tickets": r.tickets, "amount": str(r.amount), "contribution": str(r.contribution)} for r in rows],
                "total": str(sum((r.amount for r in rows), Decimal(0)))}

    return _run(db, work)


class ReserveIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    method: str = Field(default="obligations", pattern="^(obligations|normative)$")
    normative_pct: Decimal | None = Field(default=None, gt=0, le=100)
    days_per_year: int = Field(default=28, ge=1, le=60)
    expense_account: str = "713"
    grant_id: uuid.UUID | None = None
    post: bool = False


@router.post("/vacation-reserve")
def vacation_reserve(body: ReserveIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Rezerva de concedii (1C „Certificat-calcul Rezerve de concedii”); cu `post` se înregistrează Dt cheltuială — Kt 538.1.1 / 538.1.2."""
    from app.l5 import vacation_reserve as vr

    def work():
        p = vr.plan(db, ctx.organization_id, body.year, body.month, method=body.method, normative_pct=body.normative_pct, days_per_year=body.days_per_year)
        doc_id = None
        if body.post:
            ctx.require(POSTING_ROLES)
            doc_id = vr.post(db, ctx.organization_id, ctx.user.id, body.year, body.month, p, body.expense_account, body.grant_id)
        s = lambda v: str(v)  # noqa: E731
        return {"method": p.method, "document_id": str(doc_id) if doc_id else None, "required": s(p.required), "required_contrib": s(p.required_contrib),
                "balance": s(p.balance), "balance_contrib": s(p.balance_contrib), "charge": s(p.charge), "charge_contrib": s(p.charge_contrib),
                "rows": [{"person_id": str(r.person_id), "name": r.name, "remaining_days": s(r.remaining_days), "avg_daily": s(r.avg_daily),
                          "reserve": s(r.reserve), "contributions": s(r.contributions)} for r in p.rows]}

    return _run(db, work)


@router.get("/reports/m1/{year}/{quarter}")
def r_m1(year: int, quarter: int, vacancies: int = 0, overtime_hours: Decimal = Decimal(0),
         ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """M1 (BNS, Ordinul nr.26/2026): capitolul I din salarii și absențe; capitolul II pentru trimestrul III."""
    from app.l5 import m1

    if quarter not in (1, 2, 3, 4):
        raise HTTPException(422, "Trimestrul trebuie să fie 1–4")
    return m1.build(db, ctx.organization_id, year, quarter, max(vacancies, 0), max(overtime_hours, Decimal(0)))


@router.get("/reports/m3/{year}")
def r_m3(request: Request, year: int, training: Decimal = Decimal(0), other_costs: Decimal = Decimal(0),
         ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """M3 (BNS, Ordinul nr.135/2025): capitolele I, II, III și V din salarii și absențe; sumele fără sursă în aplicație
    (în natură, concedieri, cheltuielile din Cap. V rd.6–11) vin ca parametri."""
    from app.l5 import m3

    keys = ("in_kind", "dismissal", "other_social", "r6", "r7", "r8", "r9", "r10", "r11")
    inputs = {}
    for k in keys:
        raw = request.query_params.get(k)
        if raw:
            try:
                inputs[k] = Decimal(raw.replace(",", "."))
            except ArithmeticError as exc:
                raise HTTPException(422, f"Suma greșită: {k}") from exc
    return m3.build(db, ctx.organization_id, year, training, other_costs, inputs)


@router.get("/reports/salary-certificate/{person_id}")
def r_certificate(person_id: uuid.UUID, start: date, end: date, fmt: str = "json", ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Certificat privind salariul (1C „Справка по зарплате”): JSON sau PDF (`fmt=pdf`)."""
    from app.l5 import certificate

    if end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Perioada nu este validă")
    try:
        d = certificate.data(db, ctx.organization_id, person_id, start, end)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    if fmt == "pdf":
        return Response(certificate.to_pdf(d), media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="certificat-salariu.pdf"'})
    return d


# ---------------- acorduri la prelucrarea datelor personale (1C СогласиеНаОбработкуПерсональныхДанных) ----------------
class ConsentIn(BaseModel):
    person_id: uuid.UUID
    number: str | None = None
    received_date: date
    valid_until: date | None = None
    responsible: str | None = None
    operator_address: str | None = None
    subject_address: str | None = None
    id_document: str | None = None
    comment: str | None = None


class ConsentOut(Out):
    id: uuid.UUID
    person_id: uuid.UUID
    number: str | None = None
    received_date: date
    valid_until: date | None = None
    responsible: str | None = None
    operator_address: str | None = None
    subject_address: str | None = None
    has_id_document: bool = False
    comment: str | None = None
    revoked_date: date | None = None

    @classmethod
    def of(cls, c: PdConsent) -> "ConsentOut":
        return cls.model_validate({**{k: getattr(c, k) for k in cls.model_fields if k != "has_id_document"}, "has_id_document": bool(c.id_document_enc)})


def _consent_fields(body: ConsentIn) -> dict:
    """Câmpurile de salvat; datele b/i se criptează (conțin IDNP)."""
    from app.core import crypto

    d = body.model_dump(exclude={"id_document"})
    if body.id_document:
        d["id_document_enc"] = crypto.encrypt(body.id_document)
    return d


class RevokeIn(BaseModel):
    revoked_date: date


def _consent(db: Session, org: uuid.UUID, row_id: uuid.UUID) -> PdConsent:
    c = db.scalar(select(PdConsent).where(PdConsent.id == row_id, PdConsent.organization_id == org))
    if c is None:
        raise LookupError("Acordul nu a fost găsit")
    return c


def _check_consent(db: Session, org: uuid.UUID, body: ConsentIn, row_id: uuid.UUID | None = None) -> None:
    if body.valid_until and body.valid_until < body.received_date:
        raise HTTPException(422, "Termenul de valabilitate a acordului contravine cu data primirii.")
    if db.scalar(select(Person.id).where(Person.id == body.person_id, Person.organization_id == org)) is None:
        raise HTTPException(422, "Persoana nu aparține organizației")
    q = select(PdConsent.id).where(PdConsent.organization_id == org, PdConsent.person_id == body.person_id, PdConsent.received_date == body.received_date)
    if row_id is not None:
        q = q.where(PdConsent.id != row_id)
    if db.scalar(q) is not None:
        raise HTTPException(422, "Pentru data indicată deja este înregistrat acordul.")


@router.get("/pd-consents", response_model=list[ConsentOut])
def list_consents(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return [ConsentOut.of(c) for c in db.scalars(select(PdConsent).where(PdConsent.organization_id == ctx.organization_id).order_by(PdConsent.received_date.desc()))]


@router.post("/pd-consents", response_model=ConsentOut, status_code=201)
def create_consent(body: ConsentIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _check_consent(db, ctx.organization_id, body)

    def work():
        c = PdConsent(organization_id=ctx.organization_id, created_by=ctx.user.id, **_consent_fields(body))
        db.add(c)
        db.flush()
        return ConsentOut.of(c)

    return _run(db, work)


@router.put("/pd-consents/{row_id}", response_model=ConsentOut)
def update_consent(row_id: uuid.UUID, body: ConsentIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _check_consent(db, ctx.organization_id, body, row_id)

    def work():
        c = _consent(db, ctx.organization_id, row_id)
        for k, v in _consent_fields(body).items():
            setattr(c, k, v)
        db.flush()
        return ConsentOut.of(c)

    return _run(db, work)


@router.post("/pd-consents/{row_id}/revoke", response_model=ConsentOut)
def revoke_consent(row_id: uuid.UUID, body: RevokeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Retragerea acordului (1C ОтзывСогласияНаОбработкуПерсональныхДанных)."""
    ctx.require(POSTING_ROLES)

    def work():
        c = _consent(db, ctx.organization_id, row_id)
        if body.revoked_date < c.received_date:
            raise HTTPException(422, "Data retragerii este anterioară datei primirii acordului")
        c.revoked_date = body.revoked_date
        db.flush()
        return ConsentOut.of(c)

    return _run(db, work)


@router.delete("/pd-consents/{row_id}", status_code=204)
def delete_consent(row_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _run(db, lambda: db.delete(_consent(db, ctx.organization_id, row_id)))


@router.get("/reports/pd-consents/active")
def r_consents_active(on: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.consents_active(db, ctx.organization_id, on)


@router.get("/reports/pd-consents/expiring")
def r_consents_expiring(start: date, end: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return reports.consents_expiring(db, ctx.organization_id, start, end)


@router.get("/pd-consents/{row_id}/pdf")
def consent_pdf(row_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Formularul tipărit al acordului (1C ПФ_MXL_СогласиеНаОбработкуПерсональныхДанных)."""
    from app.l5 import consent_pdf as cp

    try:
        c = _consent(db, ctx.organization_id, row_id)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    return Response(cp.to_pdf(db, c), media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="acord-date-personale.pdf"'})
