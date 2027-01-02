"""Partida simplă (ÎI, GȚ): registrul-jurnal de venituri și cheltuieli (docs/13 §4)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.audit.service import write_audit
from app.catalogs.models import Account
from app.posting.models import EntryLine
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.enums import AccountingMethod
from app.documents.models import Document
from app.simple_ledger.models import SimpleLedgerEntry, SimpleLedgerOverride
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/simple-ledger", tags=["partidă simplă"])


class EntryIn(BaseModel):
    document_id: uuid.UUID
    entry_date: date
    kind: Literal["income", "expense"]
    category: str = Field(min_length=1)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    is_deductible: bool = True
    description: str | None = None


class EntryOut(EntryIn):
    id: int
    auto: bool = False  # din încasările / plățile documentelor (casa, banca); se schimbă din document


class Journal(BaseModel):
    entries: list[EntryOut]
    income: Decimal
    expense: Decimal
    deductible_expense: Decimal
    result: Decimal  # venituri − cheltuieli deductibile (baza impozabilă înainte de ajustări)


def _out(e: SimpleLedgerEntry) -> EntryOut:
    return EntryOut(
        id=e.id,
        document_id=e.document_id,
        entry_date=e.entry_date,
        kind=e.kind,  # type: ignore[arg-type]
        category=e.category,
        amount=e.amount,
        is_deductible=bool(e.is_deductible),
        description=e.description,
    )


CASH = "24"  # casa și conturile bancare (241, 242, 243 și subconturile)
# nu sunt venituri / cheltuieli: aportul și retragerile titularului (clasa 3), împrumuturile primite / rambursate,
# soldurile inițiale (contrapartida tehnică 000)
NOT_INCOME_EXPENSE = ("0", "3", "41", "51")


def _from_documents(db: Session, org_id: uuid.UUID, date_from: date | None, date_to: date | None) -> list[EntryOut]:
    """Partida simplă (docs/13 §4): venit = încasare, cheltuială = plată. Rândurile vin din documentele înregistrate
    (încasări de la clienți, plăți către furnizori, salarii, impozite) care mișcă casa sau banca; transferurile
    între casă și bancă nu sunt nici venit, nici cheltuială."""
    method = db.scalar(select(Organization.accounting_method).where(Organization.id == org_id))
    if method != AccountingMethod.single_entry:
        return []
    debit, credit = aliased(Account), aliased(Account)
    q = (
        select(EntryLine, debit, credit)
        .join(debit, debit.id == EntryLine.debit_account_id)
        .join(credit, credit.id == EntryLine.credit_account_id)
        .where(EntryLine.organization_id == org_id, debit.code.startswith(CASH) != credit.code.startswith(CASH))
    )
    if date_from:
        q = q.where(EntryLine.entry_date >= date_from)
    if date_to:
        q = q.where(EntryLine.entry_date <= date_to)
    manual = set(db.scalars(select(SimpleLedgerEntry.document_id).where(SimpleLedgerEntry.organization_id == org_id)))
    overrides = {o.entry_line_id: o for o in db.scalars(select(SimpleLedgerOverride).where(SimpleLedgerOverride.organization_id == org_id))}
    out = []
    for line, d, k in db.execute(q).all():
        income = d.code.startswith(CASH)
        other = k if income else d
        if other.code.startswith(NOT_INCOME_EXPENSE) or line.document_id in manual:
            continue  # rândul manual legat de document îl înlocuiește pe cel automat
        own = overrides.get(line.id)
        out.append(EntryOut(
            id=-line.id, document_id=line.document_id, entry_date=line.entry_date, kind="income" if income else "expense",
            category=(own.category if own and own.category else _category(other.code, other.name)), amount=line.amount,
            is_deductible=own.is_deductible if own else _default_deductible(other.code), description=line.description, auto=True,
        ))  # fmt: skip
    return out


# denumiri pe înțelesul titularului în locul codului de cont (prefixul cel mai lung câștigă)
CATEGORY_NAMES = {
    "221": "Încasări de la clienți",
    "22": "Încasări de la clienți",
    "23": "Alte încasări",
    "6": "Alte venituri",
    "61": "Vânzări",
    "521": "Plăți către furnizori",
    "52": "Plăți către furnizori",
    "531": "Salarii",
    "533": "Contribuții (CNAS, CNAM)",
    "534": "Impozite",
    "53": "Impozite și contribuții",
    "21": "Mărfuri și materiale",
    "12": "Mijloace fixe",
    "11": "Imobilizări necorporale",
    "714": "Comisioane bancare și alte cheltuieli",
    "7": "Alte cheltuieli",
}


def _category(code: str, name: str) -> str:
    for n in range(len(code), 0, -1):
        if code[:n] in CATEGORY_NAMES:
            return CATEGORY_NAMES[code[:n]]
    return name


def _default_deductible(code: str) -> bool:
    """Implicit deductibile; plata impozitului pe venit al titularului (pe 534, ca și impozitul reținut din salarii)
    se marchează „nedeductibilă” pe rând (`PUT /auto/{id}`) — din înregistrare nu se pot deosebi."""
    return True


class AutoIn(BaseModel):
    category: str | None = Field(default=None, max_length=200)
    is_deductible: bool = True


@router.put("/auto/{line_id}", response_model=EntryOut)
def set_auto(line_id: int, body: AutoIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> EntryOut:
    """Categoria și deductibilitatea unui rând automat (id-ul rândului = −id-ul înregistrării contabile)."""
    ctx.require(POSTING_ROLES)
    _require_single_entry(db, ctx)
    line_id = abs(line_id)
    line = db.scalar(select(EntryLine).where(EntryLine.id == line_id, EntryLine.organization_id == ctx.organization_id))
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rândul nu a fost găsit")
    own = db.get(SimpleLedgerOverride, (ctx.organization_id, line_id))
    if own is None:
        own = SimpleLedgerOverride(organization_id=ctx.organization_id, entry_line_id=line_id)
        db.add(own)
    own.category = (body.category or "").strip() or None
    own.is_deductible = body.is_deductible
    db.flush()
    write_audit(db, action="update", entity="simple_ledger_overrides", organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"entry_line_id": line_id, **body.model_dump()})  # fmt: skip
    db.commit()
    row = next((e for e in _from_documents(db, ctx.organization_id, line.entry_date, line.entry_date) if e.id == -line_id), None)
    if row is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Rândul nu e o încasare / plată din registru")
    return row


def _require_single_entry(db: Session, ctx: OrgContext) -> None:
    method = db.scalar(select(Organization.accounting_method).where(Organization.id == ctx.organization_id))
    if method != AccountingMethod.single_entry:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Organizația ține partidă dublă, nu registru-jurnal")


@router.get("", response_model=Journal)
def journal(
    date_from: date | None = None,
    date_to: date | None = None,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> Journal:
    return build_journal(db, ctx.organization_id, date_from, date_to)


def build_journal(db: Session, org_id: uuid.UUID, date_from: date | None, date_to: date | None) -> Journal:
    q = select(SimpleLedgerEntry).where(SimpleLedgerEntry.organization_id == org_id)
    if date_from:
        q = q.where(SimpleLedgerEntry.entry_date >= date_from)
    if date_to:
        q = q.where(SimpleLedgerEntry.entry_date <= date_to)
    rows = [_out(e) for e in db.scalars(q.order_by(SimpleLedgerEntry.entry_date, SimpleLedgerEntry.id)).all()]
    rows += _from_documents(db, org_id, date_from, date_to)
    rows.sort(key=lambda e: (e.entry_date, e.auto, e.id))
    income = sum((e.amount for e in rows if e.kind == "income"), Decimal("0"))
    expense = sum((e.amount for e in rows if e.kind == "expense"), Decimal("0"))
    deductible = sum((e.amount for e in rows if e.kind == "expense" and e.is_deductible), Decimal("0"))
    return Journal(
        entries=rows,
        income=income,
        expense=expense,
        deductible_expense=deductible,
        result=income - deductible,
    )


@router.post("/entries", response_model=EntryOut, status_code=status.HTTP_201_CREATED)
def add_entry(body: EntryIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> EntryOut:
    ctx.require(POSTING_ROLES)
    _require_single_entry(db, ctx)
    doc = db.scalar(
        select(Document.id).where(Document.id == body.document_id, Document.organization_id == ctx.organization_id)
    )
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu a fost găsit")
    entry = SimpleLedgerEntry(organization_id=ctx.organization_id, **body.model_dump())
    db.add(entry)
    db.flush()
    write_audit(
        db,
        action="create",
        entity="simple_ledger_entries",
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        new_values={"id": entry.id, "kind": body.kind, "amount": str(body.amount), "date": body.entry_date.isoformat()},
    )
    db.commit()
    return _out(entry)


@router.delete("/entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entry(entry_id: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    _require_single_entry(db, ctx)
    entry = db.scalar(
        select(SimpleLedgerEntry).where(
            SimpleLedgerEntry.id == entry_id, SimpleLedgerEntry.organization_id == ctx.organization_id
        )
    )
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Înregistrarea nu a fost găsită")
    write_audit(
        db,
        action="delete",
        entity="simple_ledger_entries",
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        old_values={"id": entry.id, "kind": entry.kind, "amount": str(entry.amount)},
    )
    db.delete(entry)
    db.commit()
