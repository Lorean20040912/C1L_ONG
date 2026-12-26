"""Costul de producție pe perioadă: ce s-a produs (rapoartele de producție înregistrate), costul pe unitate față de
prețul planificat și structura costurilor trecute pe 811 (materiale, salarii, amortizare, indirecte, altele)."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.auth.deps import OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.depozit.models import DepDoc, DepLine
from app.documents.models import Document
from app.posting.models import EntryLine
from app.stocks.models import StockItem

router = APIRouter(prefix="/organizations/{organization_id}/depozit", tags=["depozit"])
Q2 = Decimal("0.01")

# grupele de cost după contul creditat la Dt 811 (planul de conturi RM)
GROUPS = (
    ("materials", "Materiale și materie primă", ("211", "213", "217")),
    ("salary", "Salarii și contribuții", ("531", "533", "534")),
    ("amortization", "Amortizare și uzură", ("124", "114", "125")),
    ("overhead", "Costuri indirecte repartizate", ("821",)),
    ("services", "Servicii, energie, chirie", ("521", "522", "544")),
)
OTHER = ("other", "Alte costuri")


def group_of(code: str) -> tuple[str, str]:
    for key, label, prefixes in GROUPS:
        if code.startswith(prefixes):
            return key, label
    return OTHER


class ProductRow(BaseModel):
    stock_item_id: uuid.UUID
    code: str | None
    name: str
    unit: str | None
    quantity: Decimal
    cost: Decimal
    unit_cost: Decimal | None
    planned_price: Decimal | None
    variance_percent: Decimal | None  # costul pe unitate față de prețul planificat (+ = mai scump)
    reports: int


class StructureRow(BaseModel):
    key: str
    label: str
    amount: Decimal
    percent: Decimal


class CostReport(BaseModel):
    date_from: date
    date_to: date
    products: list[ProductRow]
    structure: list[StructureRow]
    costs_811: Decimal  # tot ce s-a trecut pe 811 în perioadă
    produced: Decimal  # costul produselor emise (Kt 811 → 216 etc.)
    left_811: Decimal  # soldul 811 la sfârșitul perioadei (producție în curs / nerepartizat)
    notes: list[str]


def production_cost(db: Session, org: uuid.UUID, date_from: date, date_to: date) -> CostReport:
    rows = db.execute(
        select(DepLine.stock_item_id, DepLine.quantity, DepLine.amount, DepLine.price, DepDoc.id)
        .join(DepDoc, DepDoc.id == DepLine.dep_doc_id).join(Document, Document.id == DepDoc.document_id)
        .where(DepDoc.organization_id == org, DepDoc.kind == "prod_report", Document.is_posted.is_(True),
               Document.doc_date >= date_from, Document.doc_date <= date_to, DepLine.stock_item_id.is_not(None),
               DepLine.extra["role"].astext == "output")
    ).all()  # fmt: skip
    acc: dict[uuid.UUID, dict] = defaultdict(lambda: {"q": Decimal(0), "c": Decimal(0), "pq": Decimal(0), "pv": Decimal(0), "docs": set()})
    for item, qty, amount, price, doc in rows:
        a = acc[item]
        a["q"] += Decimal(qty or 0)
        a["c"] += Decimal(amount or 0)
        a["docs"].add(doc)
        if price and qty:
            a["pq"] += Decimal(qty)
            a["pv"] += Decimal(qty) * Decimal(price)
    items = {i.id: i for i in db.scalars(select(StockItem).where(StockItem.id.in_(list(acc))))} if acc else {}
    products = []
    for item_id, a in acc.items():
        it = items.get(item_id)
        unit_cost = (a["c"] / a["q"]).quantize(Q2) if a["q"] else None
        planned = (a["pv"] / a["pq"]).quantize(Q2) if a["pq"] else None
        var = ((unit_cost - planned) * 100 / planned).quantize(Decimal("0.1")) if unit_cost is not None and planned else None
        products.append(ProductRow(stock_item_id=item_id, code=getattr(it, "code", None), name=it.name if it else "?",
                                   unit=getattr(it, "unit", None), quantity=a["q"], cost=a["c"].quantize(Q2), unit_cost=unit_cost,
                                   planned_price=planned, variance_percent=var, reports=len(a["docs"])))  # fmt: skip
    products.sort(key=lambda p: -p.cost)

    dr, kr = aliased(Account), aliased(Account)
    base = (select(kr.code, func.sum(EntryLine.amount)).join(dr, dr.id == EntryLine.debit_account_id)
            .join(kr, kr.id == EntryLine.credit_account_id)
            .where(EntryLine.organization_id == org, EntryLine.entry_date >= date_from, EntryLine.entry_date <= date_to))  # fmt: skip
    by_group: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    costs = Decimal(0)
    for code, amount in db.execute(base.where(dr.code.startswith("811"), ~kr.code.startswith("811")).group_by(kr.code)).all():
        by_group[group_of(code)] += Decimal(amount)
        costs += Decimal(amount)
    produced = Decimal(db.scalar(
        select(func.coalesce(func.sum(EntryLine.amount), 0)).join(dr, dr.id == EntryLine.debit_account_id)
        .join(kr, kr.id == EntryLine.credit_account_id)
        .where(EntryLine.organization_id == org, EntryLine.entry_date >= date_from, EntryLine.entry_date <= date_to,
               kr.code.startswith("811"), ~dr.code.startswith("811"))))  # fmt: skip
    dsum = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).join(dr, dr.id == EntryLine.debit_account_id)
                     .where(EntryLine.organization_id == org, EntryLine.entry_date <= date_to, dr.code.startswith("811")))  # fmt: skip
    ksum = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).join(kr, kr.id == EntryLine.credit_account_id)
                     .where(EntryLine.organization_id == org, EntryLine.entry_date <= date_to, kr.code.startswith("811")))  # fmt: skip
    left = Decimal(dsum) - Decimal(ksum)
    order = [g[0] for g in GROUPS] + [OTHER[0]]
    structure = [StructureRow(key=k, label=lbl, amount=v.quantize(Q2), percent=(v * 100 / costs).quantize(Decimal("0.1")) if costs else Decimal(0))
                 for (k, lbl), v in sorted(by_group.items(), key=lambda kv: order.index(kv[0][0])) if v]  # fmt: skip
    notes = []
    if not products:
        notes.append("În perioadă nu sunt rapoarte de producție înregistrate (Depozit → Producție → Raport de producție).")
    if left > 0 and products:
        notes.append(f"Pe 811 au rămas {left.quantize(Q2)} lei nerepartizați: producție în curs sau costuri care n-au intrat "
                     "în produse (lăsați suma produsului goală în raport ca să fie calculată automat).")  # fmt: skip
    for p in products:
        if p.variance_percent is not None and abs(p.variance_percent) >= 10:
            more = "mai scump" if p.variance_percent > 0 else "mai ieftin"
            notes.append(f"{p.name}: costul pe unitate e cu {abs(p.variance_percent)}% {more} decât prețul planificat.")
    return CostReport(date_from=date_from, date_to=date_to, products=products, structure=structure, costs_811=costs.quantize(Q2),
                      produced=produced.quantize(Q2), left_811=left.quantize(Q2), notes=notes)  # fmt: skip


@router.get("/production-cost", response_model=CostReport)
def get_production_cost(date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    if date_to < date_from:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Data de sfârșit e înaintea celei de început")
    return production_cost(db, ctx.organization_id, date_from, date_to)
