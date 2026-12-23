"""Bugetul pe articole de cheltuieli: plan anual, cât s-a cheltuit (din înregistrări), cât a rămas — „încape sau nu”."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import extract, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.grants.models import CostBudget, CostItem
from app.posting.models import EntryLine

router = APIRouter(prefix="/organizations/{organization_id}/cost-budgets", tags=["bugete pe cheltuieli"])
ZERO = Decimal(0)


class BudgetRow(BaseModel):
    cost_item_id: uuid.UUID
    name: str
    plan: Decimal | None
    spent: Decimal
    left: Decimal | None
    percent: int | None
    over: bool


def spent_by_item(db: Session, org: uuid.UUID, year: int, until: date | None = None) -> dict[uuid.UUID, Decimal]:
    """Cheltuit pe articol în an: rândurile cu articolul care au debit pe active, stocuri, cheltuieli sau costuri (clasele
    1, 2, 7, 8). Fără TVA (534) și fără recunoașterea venitului din grant (Dt 537 — Kt 6xx), ca să nu se numere de două ori."""
    dr = aliased(Account)
    q = (select(EntryLine.cost_item_id, func.sum(EntryLine.amount)).join(dr, dr.id == EntryLine.debit_account_id)
         .where(EntryLine.organization_id == org, EntryLine.cost_item_id.is_not(None),
                extract("year", EntryLine.entry_date) == year,
                or_(*[dr.code.startswith(c) for c in ("1", "2", "7", "8")]))
         .group_by(EntryLine.cost_item_id))  # fmt: skip
    if until:
        q = q.where(EntryLine.entry_date <= until)
    return {k: Decimal(v) for k, v in db.execute(q).all()}


def budget_rows(db: Session, org: uuid.UUID, year: int) -> list[BudgetRow]:
    items = db.scalars(select(CostItem).where(CostItem.organization_id == org).order_by(CostItem.name)).all()
    plans = {b.cost_item_id: b.amount for b in db.scalars(select(CostBudget).where(CostBudget.organization_id == org, CostBudget.year == year))}
    spent = spent_by_item(db, org, year)
    out = []
    for it in items:
        plan, s = plans.get(it.id), spent.get(it.id, ZERO)
        if plan is None and s == 0:
            continue
        out.append(BudgetRow(cost_item_id=it.id, name=it.name, plan=plan, spent=s, left=None if plan is None else plan - s,
                             percent=None if not plan else int(s * 100 / plan), over=plan is not None and s > plan))  # fmt: skip
    # articolele fără plan și fără cheltuieli se arată și ele, ca să li se poată pune bugetul
    shown = {r.cost_item_id for r in out}
    out += [BudgetRow(cost_item_id=it.id, name=it.name, plan=None, spent=ZERO, left=None, percent=None, over=False)
            for it in items if it.id not in shown]  # fmt: skip
    return out


@router.get("", response_model=list[BudgetRow])
def list_budgets(year: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return budget_rows(db, ctx.organization_id, year or date.today().year)


class BudgetIn(BaseModel):
    cost_item_id: uuid.UUID
    year: int = Field(ge=2000, le=2100)
    amount: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2, description="gol = fără buget")


@router.put("", response_model=list[BudgetRow])
def set_budget(body: BudgetIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    item = db.get(CostItem, body.cost_item_id)
    if item is None or item.organization_id != ctx.organization_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Articolul de cheltuieli nu aparține organizației")
    row = db.scalar(select(CostBudget).where(CostBudget.organization_id == ctx.organization_id, CostBudget.cost_item_id == item.id,
                                             CostBudget.year == body.year))  # fmt: skip
    if body.amount is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(CostBudget(organization_id=ctx.organization_id, cost_item_id=item.id, year=body.year, amount=body.amount))
    else:
        row.amount = body.amount
    write_audit(db, action="update", entity="cost_budgets", entity_id=item.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"year": body.year, "amount": str(body.amount) if body.amount is not None else None})  # fmt: skip
    db.commit()
    return budget_rows(db, ctx.organization_id, body.year)


def invoice_budget_warnings(db: Session, org: uuid.UUID, invoice_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    """Pentru fiecare factură: articolele ei de cheltuieli peste buget (în anul facturii)."""
    from app.documents.models import Document, Invoice, InvoiceLine

    if not invoice_ids:
        return {}
    rows = db.execute(select(Document.id, Document.doc_date, InvoiceLine.cost_item_id).join(Invoice, Invoice.document_id == Document.id)
                      .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
                      .where(Document.id.in_(invoice_ids), InvoiceLine.cost_item_id.is_not(None))).all()  # fmt: skip
    years: dict[int, list[BudgetRow]] = {}
    out: dict[uuid.UUID, list[str]] = defaultdict(list)
    for doc_id, when, item in rows:
        y = (when or date.today()).year
        if y not in years:
            years[y] = budget_rows(db, org, y)
        r = next((x for x in years[y] if x.cost_item_id == item), None)
        if r and r.over:
            msg = f"{r.name}: peste buget cu {(r.spent - (r.plan or ZERO)):.2f}"
            if msg not in out[doc_id]:
                out[doc_id].append(msg)
    return dict(out)
