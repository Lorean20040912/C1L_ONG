"""Modelul ONG (NKO): setări, cursul liniei bugetare, linii pe salarii, documente și rapoarte (instrucțiunea 1C)."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.enums import PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.grants.models import BudgetLine, CostItem, Grant
from app.nko import service
from app.nko.models import (
    BudgetLineRate,
    Closing537,
    CostDistribution,
    CostDistributionLine,
    FundingAccrual,
    FundingAccrualLine,
    PayrollBudgetLine,
    ReportVariant,
)
from app.payroll.models import Person
from app.posting.engine import PostingError
from app.posting.router import http_error
from app.storage.service import reconcile_document

router = APIRouter(prefix="/organizations/{organization_id}/nko", tags=["ONG (NKO)"])


def _commit(db: Session, work):
    try:
        result = work()
        db.commit()
        return result
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from exc


def _audit(db: Session, ctx: OrgContext, action: str, entity: str, entity_id, new=None, old=None) -> None:
    write_audit(
        db, action=action, entity=entity, entity_id=entity_id, organization_id=ctx.organization_id,
        user_id=ctx.user.id, new_values=new, old_values=old,
    )  # fmt: skip


def _line(db: Session, ctx: OrgContext, line_id: uuid.UUID | None) -> BudgetLine:
    line = db.scalar(
        select(BudgetLine)
        .join(Grant, Grant.id == BudgetLine.grant_id)
        .where(BudgetLine.id == line_id, Grant.organization_id == ctx.organization_id)
    )
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Linia bugetară nu a fost găsită")
    return line


def _grant(db: Session, ctx: OrgContext, grant_id: uuid.UUID) -> Grant:
    grant = db.scalar(select(Grant).where(Grant.id == grant_id, Grant.organization_id == ctx.organization_id))
    if grant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proiectul nu a fost găsit")
    return grant


# ───────────── politica contabilă ONG ─────────────


class NkoSettingsOut(BaseModel):
    expense_method: str
    on_date: date


@router.get("/settings", response_model=NkoSettingsOut)
def nko_settings(on_date: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Politica contabilă ONG în vigoare: metoda de consum a surselor țintă (`nko_expense_method` din politică)."""
    day = on_date or date.today()
    return NkoSettingsOut(expense_method=service.expense_method(db, ctx.organization_id, day), on_date=day)


# ───────────── cursul liniei bugetare ─────────────


class RateIn(BaseModel):
    valid_from: date
    rate: Decimal = Field(gt=0, max_digits=12, decimal_places=4)


class RateOut(RateIn):
    id: uuid.UUID


@router.get("/budget-lines/{line_id}/rates", response_model=list[RateOut])
def list_rates(line_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    _line(db, ctx, line_id)
    return db.scalars(
        select(BudgetLineRate).where(BudgetLineRate.budget_line_id == line_id).order_by(BudgetLineRate.valid_from.desc())
    ).all()


@router.put("/budget-lines/{line_id}/rates", response_model=RateOut)
def put_rate(line_id: uuid.UUID, body: RateIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Cursul istoric al liniei, valabil de la data dată (o înregistrare pe dată)."""
    ctx.require(POSTING_ROLES)
    _line(db, ctx, line_id)
    row = db.scalar(
        select(BudgetLineRate).where(BudgetLineRate.budget_line_id == line_id, BudgetLineRate.valid_from == body.valid_from)
    )
    if row is None:
        row = BudgetLineRate(organization_id=ctx.organization_id, budget_line_id=line_id, valid_from=body.valid_from, rate=body.rate)
        db.add(row)
    else:
        row.rate = body.rate
    db.flush()
    _audit(db, ctx, "update", "nko_budget_line_rates", row.id, new=body.model_dump(mode="json"))
    db.commit()
    return row


@router.delete("/budget-lines/{line_id}/rates/{rate_id}", status_code=204)
def delete_rate(line_id: uuid.UUID, rate_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _line(db, ctx, line_id)
    row = db.scalar(select(BudgetLineRate).where(BudgetLineRate.id == rate_id, BudgetLineRate.budget_line_id == line_id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cursul nu a fost găsit")
    _audit(db, ctx, "delete", "nko_budget_line_rates", row.id)
    db.delete(row)
    db.commit()


# ───────────── linia bugetară a salariilor ─────────────


class PayrollLineIn(BaseModel):
    scope: str = Field(pattern="^(income_type|person|department|organization|department_line)$")
    ref_key: str = ""  # cod venit / id persoană / id subdiviziune; gol pentru organizație
    budget_line_id: uuid.UUID
    valid_from: date


class PayrollLineOut(PayrollLineIn):
    id: uuid.UUID


@router.get("/payroll-budget-lines", response_model=list[PayrollLineOut])
def list_payroll_lines(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return db.scalars(
        select(PayrollBudgetLine)
        .where(PayrollBudgetLine.organization_id == ctx.organization_id)
        .order_by(PayrollBudgetLine.scope, PayrollBudgetLine.ref_key, PayrollBudgetLine.valid_from.desc())
    ).all()


@router.put("/payroll-budget-lines", response_model=PayrollLineOut)
def put_payroll_line(body: PayrollLineIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Linia bugetară a salariilor (istorică), pe tip de calcul / angajat / subdiviziune / organizație /
    subdiviziune–linie bugetară; prioritatea e cea din instrucțiune."""
    ctx.require(POSTING_ROLES)
    _line(db, ctx, body.budget_line_id)
    if body.scope == "organization":
        body.ref_key = ""
    elif not body.ref_key:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți tipul de calcul, angajatul sau subdiviziunea")
    if body.scope == "person":
        try:
            person_id = uuid.UUID(body.ref_key)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Angajat nevalid") from exc
        if db.scalar(select(Person.id).where(Person.id == person_id, Person.organization_id == ctx.organization_id)) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Angajatul nu a fost găsit")
    if body.scope in ("department", "department_line"):
        from app.catalogs.models import Department

        try:
            dep_id = uuid.UUID(body.ref_key)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Subdiviziune nevalidă") from exc
        if db.scalar(select(Department.id).where(Department.id == dep_id, Department.organization_id == ctx.organization_id)) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Subdiviziunea nu a fost găsită")
    row = db.scalar(
        select(PayrollBudgetLine).where(
            PayrollBudgetLine.organization_id == ctx.organization_id, PayrollBudgetLine.scope == body.scope,
            PayrollBudgetLine.ref_key == body.ref_key, PayrollBudgetLine.valid_from == body.valid_from,
        )
    )  # fmt: skip
    if row is None:
        row = PayrollBudgetLine(organization_id=ctx.organization_id, **body.model_dump())
        db.add(row)
    else:
        row.budget_line_id = body.budget_line_id
    db.flush()
    _audit(db, ctx, "update", "nko_payroll_budget_lines", row.id, new=body.model_dump(mode="json"))
    db.commit()
    return row


@router.delete("/payroll-budget-lines/{row_id}", status_code=204)
def delete_payroll_line(row_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    row = db.scalar(
        select(PayrollBudgetLine).where(PayrollBudgetLine.id == row_id, PayrollBudgetLine.organization_id == ctx.organization_id)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Înregistrarea nu a fost găsită")
    _audit(db, ctx, "delete", "nko_payroll_budget_lines", row.id)
    db.delete(row)
    db.commit()


class ResolvedLineOut(BaseModel):
    budget_line_id: uuid.UUID | None
    grant_id: uuid.UUID | None


@router.get("/payroll-budget-lines/resolve", response_model=ResolvedLineOut)
def resolve_payroll_line(
    on_date: date,
    income_code: str | None = None,
    person_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
):
    line_id = service.resolve_payroll_line(
        db, ctx.organization_id, on_date, income_code=income_code, person_id=person_id, department_id=department_id
    )
    line = db.get(BudgetLine, line_id) if line_id else None
    return ResolvedLineOut(budget_line_id=line_id, grant_id=line.grant_id if line else None)


# ───────────── plăți „pe proiect” (metoda de casă) ─────────────


class PaymentProjectIn(BaseModel):
    grant_id: uuid.UUID | None = None  # gol = fără „Cheltuieli pe proiect”
    budget_line_id: uuid.UUID | None = None


class PaymentRowOut(BaseModel):
    document_id: uuid.UUID
    doc_number: str | None
    doc_date: date
    amount: Decimal | None
    purpose: str | None
    beneficiary_name: str | None
    grant_id: uuid.UUID | None
    budget_line_id: uuid.UUID | None


@router.get("/payments", response_model=list[PaymentRowOut])
def list_payments(
    date_from: date | None = None,
    date_to: date | None = None,
    marked: bool | None = None,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
):
    """Plățile de ieșire cu marcajul „pe proiect” (`marked`: true = doar marcate, false = doar nemarcate)."""
    query = (
        select(PaymentOrder, Document)
        .join(Document, Document.id == PaymentOrder.document_id)
        .where(
            Document.organization_id == ctx.organization_id,
            PaymentOrder.direction == PaymentDirection.outgoing,
            Document.deletion_mark.is_not(True),
        )
        .order_by(Document.doc_date.desc(), Document.doc_number)
        .limit(500)
    )
    if date_from:
        query = query.where(Document.doc_date >= date_from)
    if date_to:
        query = query.where(Document.doc_date <= date_to)
    if marked is True:
        query = query.where(PaymentOrder.nko_grant_id.is_not(None))
    elif marked is False:
        query = query.where(PaymentOrder.nko_grant_id.is_(None))
    return [
        PaymentRowOut(
            document_id=o.document_id, doc_number=d.doc_number, doc_date=d.doc_date, amount=d.total_amount, purpose=o.purpose,
            beneficiary_name=o.beneficiary_name, grant_id=o.nko_grant_id, budget_line_id=o.nko_budget_line_id,
        )
        for o, d in db.execute(query).all()
    ]


@router.put("/payments/{document_id}/project", response_model=PaymentProjectIn)
def set_payment_project(
    document_id: uuid.UUID, body: PaymentProjectIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
):
    """Marchează o plată de ieșire ca „Cheltuieli pe proiect”: intră în registrul de casă al proiectului."""
    ctx.require(POSTING_ROLES)
    order = db.scalar(
        select(PaymentOrder)
        .join(Document, Document.id == PaymentOrder.document_id)
        .where(PaymentOrder.document_id == document_id, Document.organization_id == ctx.organization_id)
    )
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plata nu a fost găsită")
    if order.direction != PaymentDirection.outgoing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Doar plățile de ieșire pot fi cheltuieli pe proiect")
    if body.grant_id is None:
        order.nko_grant_id = order.nko_budget_line_id = None
    else:
        _grant(db, ctx, body.grant_id)
        if body.budget_line_id is not None:
            line = _line(db, ctx, body.budget_line_id)
            if line.grant_id != body.grant_id:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Linia bugetară nu aparține proiectului")
        order.nko_grant_id, order.nko_budget_line_id = body.grant_id, body.budget_line_id
    db.flush()
    _audit(db, ctx, "update", "payment_orders", order.id, new=body.model_dump(mode="json"))
    reconcile_document(db, document_id)
    db.commit()
    return body


# ───────────── „Calcul surse țintă” ─────────────


class AccrualRowIn(BaseModel):
    donor_id: uuid.UUID | None = None
    currency_amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)  # în lei, editabil


class AccrualIn(BaseModel):
    grant_id: uuid.UUID
    doc_date: date
    rows: list[AccrualRowIn] | None = None  # gol = „Completează” (donorii proiectului)


class AccrualRowOut(BaseModel):
    donor_id: uuid.UUID | None
    donor_name: str | None = None
    currency: str
    currency_amount: Decimal
    rate: Decimal
    amount: Decimal


class AccrualOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    grant_id: uuid.UUID
    doc_date: date
    total: Decimal
    debt_balance: Decimal
    rows: list[AccrualRowOut]


def _accrual_out(db: Session, ctx: OrgContext, h: FundingAccrual) -> AccrualOut:
    rows = db.scalars(select(FundingAccrualLine).where(FundingAccrualLine.accrual_id == h.id)).all()
    return AccrualOut(
        id=h.id, document_id=h.document_id, grant_id=h.grant_id, doc_date=h.doc_date,
        total=sum((r.amount for r in rows), Decimal(0)),
        debt_balance=service.debt_balance(db, ctx.organization_id, h.grant_id, date.max),
        rows=[AccrualRowOut(donor_id=r.donor_id, currency=r.currency, currency_amount=r.currency_amount, rate=r.rate, amount=r.amount) for r in rows],
    )  # fmt: skip


@router.get("/funding-accruals/fill", response_model=list[AccrualRowOut])
def accrual_fill(grant_id: uuid.UUID, on_date: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Butonul „Completează”: donorii proiectului, suma în valută și în lei la cursul zilei."""
    grant = _grant(db, ctx, grant_id)
    try:
        rows = service.accrual_fill(db, ctx.organization_id, grant, on_date)
    except PostingError as exc:
        raise http_error(exc) from exc
    return [AccrualRowOut(**r.__dict__) for r in rows]


@router.get("/funding-accruals", response_model=list[AccrualOut])
def list_accruals(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(FundingAccrual).where(FundingAccrual.organization_id == ctx.organization_id).order_by(FundingAccrual.doc_date.desc())
    ).all()
    return [_accrual_out(db, ctx, h) for h in rows]


@router.post("/funding-accruals", response_model=AccrualOut, status_code=201)
def create_accrual(body: AccrualIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    grant = _grant(db, ctx, body.grant_id)
    rows = None
    if body.rows:
        fill = service.accrual_fill(db, ctx.organization_id, grant, body.doc_date) if grant.currency != "MDL" else None
        rate = fill[0].rate if fill else Decimal(1)
        rows = [
            service.AccrualRow(r.donor_id, None, grant.currency, r.currency_amount, rate, r.amount) for r in body.rows
        ]

    def work():
        header = service.create_accrual(db, ctx.organization_id, body.grant_id, body.doc_date, ctx.user.id, rows)
        _audit(db, ctx, "create", "nko_funding_accruals", header.id, new=body.model_dump(mode="json"))
        return header

    return _accrual_out(db, ctx, _commit(db, work))


@router.delete("/funding-accruals/{accrual_id}", status_code=204)
def cancel_accrual(accrual_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        service.cancel_accrual(db, ctx.organization_id, accrual_id, ctx.user.id)
        _audit(db, ctx, "delete", "nko_funding_accruals", accrual_id)

    _commit(db, work)


# ───────────── „Distribuirea cheltuielilor pe proiecte” ─────────────


class DistributionIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    cost_item_id: uuid.UUID
    method: str = Field(pattern="^(equal_receipts_month|equal_receipts_cumulative|direct_expenses|direct_expenses_item)$")
    amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)  # implicit: tot ce s-a acumulat


class DistributionRowOut(BaseModel):
    grant_id: uuid.UUID
    grant_code: str
    budget_line_id: uuid.UUID
    budget_line_code: str
    base: Decimal
    coefficient: Decimal
    amount: Decimal


class DistributionPlanOut(BaseModel):
    pool: Decimal
    amount: Decimal
    rows: list[DistributionRowOut]
    errors: list[str]


class DistributionOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    year: int
    month: int
    cost_item_id: uuid.UUID
    method: str
    amount: Decimal
    rows: list[DistributionRowOut] = []


def _cost_item(db: Session, ctx: OrgContext, item_id: uuid.UUID) -> CostItem:
    item = db.scalar(select(CostItem).where(CostItem.id == item_id, CostItem.organization_id == ctx.organization_id))
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Articolul de cheltuieli nu a fost găsit")
    return item


@router.post("/cost-distributions/preview", response_model=DistributionPlanOut)
def preview_distribution(body: DistributionIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    _cost_item(db, ctx, body.cost_item_id)
    existing = db.scalar(
        select(CostDistribution).where(
            CostDistribution.organization_id == ctx.organization_id, CostDistribution.year == body.year,
            CostDistribution.month == body.month, CostDistribution.cost_item_id == body.cost_item_id,
        )
    )  # fmt: skip
    try:
        plan = service.distribution_plan(
            db, ctx.organization_id, body.year, body.month, body.cost_item_id, body.method, body.amount,
            existing.document_id if existing else None,
        )  # fmt: skip
    except PostingError as exc:
        raise http_error(exc) from exc
    return DistributionPlanOut(
        pool=plan.pool, amount=plan.amount, errors=plan.errors,
        rows=[DistributionRowOut(grant_id=r.grant.id, grant_code=r.grant.code, budget_line_id=r.line.id,
                                 budget_line_code=r.line.code, base=r.base, coefficient=r.coefficient, amount=r.amount)
              for r in plan.rows],
    )  # fmt: skip


def _distribution_out(db: Session, h: CostDistribution) -> DistributionOut:
    rows = db.execute(
        select(CostDistributionLine, Grant, BudgetLine)
        .join(Grant, Grant.id == CostDistributionLine.grant_id)
        .join(BudgetLine, BudgetLine.id == CostDistributionLine.budget_line_id)
        .where(CostDistributionLine.distribution_id == h.id)
        .order_by(Grant.code, BudgetLine.code)
    ).all()
    return DistributionOut(
        id=h.id, document_id=h.document_id, year=h.year, month=h.month, cost_item_id=h.cost_item_id, method=h.method,
        amount=h.amount,
        rows=[DistributionRowOut(grant_id=g.id, grant_code=g.code, budget_line_id=b.id, budget_line_code=b.code,
                                 base=ln.base, coefficient=ln.coefficient, amount=ln.amount) for ln, g, b in rows],
    )  # fmt: skip


@router.post("/cost-distributions", response_model=DistributionOut, status_code=201)
def create_distribution(body: DistributionIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _cost_item(db, ctx, body.cost_item_id)

    def work():
        header = service.distribute(
            db, ctx.organization_id, body.year, body.month, body.cost_item_id, body.method, ctx.user.id, body.amount
        )
        _audit(db, ctx, "create", "nko_cost_distributions", header.id, new=body.model_dump(mode="json"))
        return header

    return _distribution_out(db, _commit(db, work))


@router.get("/cost-distributions", response_model=list[DistributionOut])
def list_distributions(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(CostDistribution)
        .where(CostDistribution.organization_id == ctx.organization_id)
        .order_by(CostDistribution.year.desc(), CostDistribution.month.desc())
    ).all()
    return [_distribution_out(db, h) for h in rows]


@router.delete("/cost-distributions/{distribution_id}", status_code=204)
def cancel_distribution(distribution_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        service.cancel_distribution(db, ctx.organization_id, distribution_id, ctx.user.id)
        _audit(db, ctx, "delete", "nko_cost_distributions", distribution_id)

    _commit(db, work)


# ───────────── „Închiderea contului 537” ─────────────


class CloseRowOut(BaseModel):
    grant_id: uuid.UUID
    grant_code: str
    budget_line_id: uuid.UUID
    budget_line_code: str
    amount: Decimal
    currency: str | None = None
    currency_amount: Decimal | None = None
    rate: Decimal | None = None


class ClosePlanOut(BaseModel):
    total: Decimal
    rows: list[CloseRowOut]
    notes: list[str]


class ClosingOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    year: int
    month: int
    total: Decimal


def _close_rows(plan: service.ClosePlan) -> list[CloseRowOut]:
    return [
        CloseRowOut(grant_id=r.grant.id, grant_code=r.grant.code, budget_line_id=r.line.id, budget_line_code=r.line.code,
                    amount=r.amount, currency=r.currency, currency_amount=r.currency_amount, rate=r.rate)
        for r in plan.rows
    ]  # fmt: skip


@router.get("/closing-537/{year}/{month}", response_model=ClosePlanOut)
def preview_closing(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    if not 1 <= month <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna trebuie să fie între 1 și 12")
    existing = db.scalar(
        select(Closing537).where(Closing537.organization_id == ctx.organization_id, Closing537.year == year, Closing537.month == month)
    )
    try:
        plan = service.closing_plan(db, ctx.organization_id, year, month, existing.document_id if existing else None)
    except PostingError as exc:
        raise http_error(exc) from exc
    return ClosePlanOut(total=plan.total, rows=_close_rows(plan), notes=plan.notes)


@router.post("/closing-537/{year}/{month}", response_model=ClosingOut, status_code=201)
def run_closing(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    if not 1 <= month <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna trebuie să fie între 1 și 12")

    def work():
        header = service.close_537(db, ctx.organization_id, year, month, ctx.user.id)
        _audit(db, ctx, "create", "nko_closings", header.id, new={"year": year, "month": month, "total": str(header.total)})
        return header

    h = _commit(db, work)
    return ClosingOut(id=h.id, document_id=h.document_id, year=h.year, month=h.month, total=h.total)


@router.delete("/closing-537/{closing_id}", status_code=204)
def cancel_closing(closing_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        service.cancel_closing(db, ctx.organization_id, closing_id, ctx.user.id)
        _audit(db, ctx, "delete", "nko_closings", closing_id)

    _commit(db, work)


# ───────────── rapoarte ─────────────


class StatementOut(BaseModel):
    group_by: str
    method: str
    rows: list[dict]


@router.get("/reports/project-statement", response_model=StatementOut)
def project_statement(
    start: date,
    end: date,
    group_by: str = "project",
    method: str | None = None,
    grant_id: list[uuid.UUID] | None = None,
    columns: str | None = None,
    variant_id: uuid.UUID | None = None,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
):
    """„Fișa pe proiecte” (`group_by=project`: încasări și cheltuieli) sau pe linii bugetare
    (`group_by=budget_line`: cheltuieli). `columns` (listă separată prin virgulă) și `variant_id` aleg varianta."""
    if variant_id is not None:
        variant = db.scalar(
            select(ReportVariant).where(ReportVariant.id == variant_id, ReportVariant.organization_id == ctx.organization_id)
        )
        if variant is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Varianta nu a fost găsită")
        cfg = variant.config or {}
        group_by = cfg.get("group_by", group_by)
        method = method or cfg.get("method")
        columns = columns or ",".join(cfg.get("columns", []))
    if end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Data de sfârșit este înaintea celei de început")
    if method is not None and method not in service.METHODS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Metoda poate fi „cash” sau „accrual”")
    for gid in grant_id or []:
        _grant(db, ctx, gid)
    try:
        rows = service.project_statement(
            db, ctx.organization_id, start, end, group_by=group_by, method=method, grant_ids=grant_id,
            columns=columns.split(",") if columns else None,
        )  # fmt: skip
    except PostingError as exc:
        raise http_error(exc) from exc
    return StatementOut(group_by=group_by, method=method or service.expense_method(db, ctx.organization_id, end), rows=rows)


class VariantIn(BaseModel):
    report: str = Field(pattern="^project-statement$")
    name: str = Field(min_length=1, max_length=80)
    group_by: str = Field(default="project", pattern="^(project|budget_line)$")
    method: str | None = Field(default=None, pattern="^(cash|accrual)$")
    columns: list[str] = []


class VariantOut(VariantIn):
    id: uuid.UUID


def _variant_out(v: ReportVariant) -> VariantOut:
    cfg = v.config or {}
    return VariantOut(
        id=v.id, report=v.report, name=v.name, group_by=cfg.get("group_by", "project"),
        method=cfg.get("method"), columns=cfg.get("columns", []),
    )  # fmt: skip


@router.get("/report-variants", response_model=list[VariantOut])
def list_variants(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(ReportVariant).where(ReportVariant.organization_id == ctx.organization_id).order_by(ReportVariant.name)
    ).all()
    return [_variant_out(v) for v in rows]


@router.put("/report-variants", response_model=VariantOut)
def put_variant(body: VariantIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Variantă proprie de raport (grupare, metodă, coloane); aceeași denumire o suprascrie."""
    ctx.require(POSTING_ROLES)
    bad = [c for c in body.columns if c not in service.COLUMNS]
    if bad:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Coloană necunoscută: {bad[0]}")
    config = {"group_by": body.group_by, "method": body.method, "columns": body.columns}
    row = db.scalar(
        select(ReportVariant).where(
            ReportVariant.organization_id == ctx.organization_id, ReportVariant.report == body.report, ReportVariant.name == body.name
        )
    )
    if row is None:
        row = ReportVariant(organization_id=ctx.organization_id, report=body.report, name=body.name, config=config, created_by=ctx.user.id)
        db.add(row)
    else:
        row.config = config
    db.flush()
    _audit(db, ctx, "update", "nko_report_variants", row.id, new=body.model_dump(mode="json"))
    db.commit()
    return _variant_out(row)


@router.delete("/report-variants/{variant_id}", status_code=204)
def delete_variant(variant_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    row = db.scalar(select(ReportVariant).where(ReportVariant.id == variant_id, ReportVariant.organization_id == ctx.organization_id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Varianta nu a fost găsită")
    _audit(db, ctx, "delete", "nko_report_variants", row.id)
    db.delete(row)
    db.commit()
