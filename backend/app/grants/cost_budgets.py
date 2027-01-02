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


# ───────────── importul bugetului din Excel / CSV ─────────────

NAME_HEADERS = ("articol", "articolul", "denumire", "denumirea", "cheltuieli", "categorie", "categoria", "статья", "наименование")
TOTAL_HEADERS = ("buget", "bugetul", "suma", "total", "plan", "anual", "pe an", "сумма", "бюджет", "итого", "план")
MONTHS = (("ian", "янв"), ("feb", "фев"), ("mar", "мар"), ("apr", "апр"), ("mai", "май"), ("iun", "июн"),
          ("iul", "июл"), ("aug", "авг"), ("sep", "сен"), ("oct", "окт"), ("noi", "ноя", "nov"), ("dec", "дек"))  # fmt: skip


def _amount(v) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v)).quantize(Decimal("0.01"))
    s = str(v).strip().replace("\u00a0", "").replace(" ", "").replace("lei", "").replace("MDL", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except Exception:  # noqa: BLE001
        return None


def parse_budget_table(file_name: str, content: bytes) -> tuple[list[tuple[str, Decimal]], list[str]]:
    """Tabelul de buget: o coloană cu articolul și fie o coloană cu suma pe an, fie 12 coloane pe luni (se adună).
    Rândurile „Total” și cele fără sumă se sar. Întoarce [(articol, sumă)] și observațiile."""
    import csv
    import io

    from app.onec_import.formats import ImportFormatError, _decode, _norm

    name = (file_name or "").lower()
    if name.endswith((".xlsx", ".xlsm")) or content[:2] == b"PK":
        from openpyxl import load_workbook

        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            raise ImportFormatError("Fișierul Excel nu poate fi citit (folosiți .xlsx)") from None
        tables = [[list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets]
    else:
        text = _decode(content)
        try:
            delim = csv.Sniffer().sniff(text[:4096], delimiters=";,\t|").delimiter
        except csv.Error:
            delim = ";"
        tables = [[list(r) for r in csv.reader(io.StringIO(text), delimiter=delim)]]
    for rows in tables:
        for hi, head in enumerate(rows[:15]):
            cols = [_norm(c) for c in head]
            name_col = next((i for i, c in enumerate(cols) if c in NAME_HEADERS or any(c.startswith(h) for h in NAME_HEADERS[:3])), None)
            if name_col is None:
                continue
            month_cols = [i for i, c in enumerate(cols) for m in MONTHS if i != name_col and any(c.startswith(x) for x in m)]
            total_col = next((i for i, c in enumerate(cols) if i != name_col and (c in TOTAL_HEADERS or any(c.startswith(h) for h in TOTAL_HEADERS[:3]))), None)
            if total_col is None and len(month_cols) < 2:
                continue
            out, notes = [], []
            for r in rows[hi + 1:]:
                label = str(r[name_col]).strip() if name_col < len(r) and r[name_col] is not None else ""
                if not label or _norm(label).startswith(("total", "итого", "всего")):
                    continue
                if total_col is not None and total_col < len(r) and _amount(r[total_col]) is not None:
                    amount = _amount(r[total_col])
                else:
                    vals = [_amount(r[i]) for i in month_cols if i < len(r)]
                    amount = sum((v for v in vals if v is not None), Decimal(0)) if any(v is not None for v in vals) else None
                if amount is None:
                    notes.append(f"„{label}”: fără sumă, sărit")
                    continue
                if amount < 0:
                    notes.append(f"„{label}”: sumă negativă, sărit")
                    continue
                out.append((label[:200], amount))
            if out:
                return out, notes
    raise ImportFormatError("Nu am găsit tabelul: trebuie o coloană „Articol” și una „Buget” (sau coloane pe luni: ian, feb, …)")


class BudgetImportIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=4)
    year: int = Field(ge=2000, le=2100)
    apply: bool = Field(default=False, description="false = doar arată ce s-ar importa")


class BudgetImportOut(BaseModel):
    rows: list[dict]
    notes: list[str]
    created_items: int
    applied: bool
    budgets: list[BudgetRow] = []


@router.post("/import", response_model=BudgetImportOut)
def import_budget(body: BudgetImportIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Bugetul pe an din Excel / CSV. Articolul se găsește după denumire (fără diacritice și majuscule); cel nou se
    creează. Întâi previzualizare (`apply=false`), apoi aplicare; aplicarea înlocuiește bugetul articolelor din fișier."""
    import base64
    import binascii

    from app.onec_import.formats import ImportFormatError, _norm

    ctx.require(ADMIN_ROLES)
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul nu este codificat corect") from None
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul depășește 5 MB")
    try:
        parsed, notes = parse_budget_table(body.file_name, data)
    except ImportFormatError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    org = ctx.organization_id
    items = {_norm(i.name): i for i in db.scalars(select(CostItem).where(CostItem.organization_id == org))}
    merged: dict[str, tuple[str, Decimal]] = {}
    for label, amount in parsed:  # același articol de două ori: se adună
        k = _norm(label)
        merged[k] = (merged.get(k, (label, Decimal(0)))[0], merged.get(k, (label, Decimal(0)))[1] + amount)
    rows = [{"name": label, "amount": str(amount), "new": k not in items} for k, (label, amount) in merged.items()]
    created = sum(r["new"] for r in rows)
    if not body.apply:
        return BudgetImportOut(rows=rows, notes=notes, created_items=created, applied=False)
    for k, (label, amount) in merged.items():
        item = items.get(k)
        if item is None:
            item = CostItem(organization_id=org, name=label)
            db.add(item)
            db.flush()
            items[k] = item
        b = db.scalar(select(CostBudget).where(CostBudget.organization_id == org, CostBudget.cost_item_id == item.id, CostBudget.year == body.year))
        if b is None:
            db.add(CostBudget(organization_id=org, cost_item_id=item.id, year=body.year, amount=amount))
        else:
            b.amount = amount
    write_audit(db, action="import", entity="cost_budgets", entity_id=None, organization_id=org, user_id=ctx.user.id,
                new_values={"year": body.year, "rows": len(rows), "file": body.file_name})  # fmt: skip
    db.commit()
    return BudgetImportOut(rows=rows, notes=notes, created_items=created, applied=True, budgets=budget_rows(db, org, body.year))
