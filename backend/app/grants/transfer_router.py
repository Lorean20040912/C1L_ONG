"""Mutarea unei cheltuieli de pe un proiect pe altul (sau pe sursele proprii), cu venitul aferent.

O cheltuială înregistrată pe proiectul A (Dt 716 — Kt …) se mută pe proiectul B printr-un document separat, fără să se
atingă documentul inițial:
- cheltuiala: Dt 716 (B, linia B) — Kt 544 și Dt 544 — Kt 716 (A, linia A); pe sursele proprii Dt 718 (genul de
  activitate ales); contul 544 e doar de tranzit și rămâne fără sold;
- venitul lui A se micșorează: Dt 616 (A) — Kt 537 (A) — finanțarea rămâne nefolosită pe A;
- venitul lui B crește: Dt 537 (B) — Kt 616 (B) (doar când B e proiect).
"""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.core.enums import DocumentType
from app.documents.models import Document
from app.grants.models import BudgetLine, Grant
from app.posting.engine import LineInput, PostingError, post_document
from app.posting.router import http_error

router = APIRouter(prefix="/organizations/{organization_id}", tags=["granturi"])


class TransferIn(BaseModel):
    doc_date: date
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    from_grant_id: uuid.UUID
    from_budget_line_id: uuid.UUID | None = None
    to_grant_id: uuid.UUID | None = None  # gol = surse proprii (activitatea economică / alte surse)
    to_budget_line_id: uuid.UUID | None = None
    to_activity_kind_id: uuid.UUID | None = None  # la surse proprii: genul de activitate (ex. subdiviziunea economică)
    reason: str = Field(min_length=3, max_length=240)
    with_income: bool = True  # venitul aferent (616 / 537) se mută odată cu cheltuiala


class TransferOut(BaseModel):
    document_id: uuid.UUID
    doc_number: str
    lines: list[dict]


def _account(db: Session, org: uuid.UUID, *codes: str) -> Account:
    """Primul cont găsit: subcontul uzual (716.1) sau contul sintetic (716)."""
    for code in codes:
        acc = db.scalar(select(Account).where(Account.organization_id == org, Account.code == code))
        if acc is not None and not acc.is_group:
            return acc
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Lipsește contul {codes[0]} în planul de conturi")


def _grant_line(db: Session, org: uuid.UUID, grant_id: uuid.UUID, line_id: uuid.UUID | None) -> tuple[Grant, BudgetLine | None]:
    g = db.scalar(select(Grant).where(Grant.id == grant_id, Grant.organization_id == org))
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proiectul nu a fost găsit")
    bl = None
    if line_id is not None:
        bl = db.scalar(select(BudgetLine).where(BudgetLine.id == line_id, BudgetLine.grant_id == g.id))
        if bl is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Linia de buget nu aparține proiectului")
    return g, bl


def _next_number(db: Session, org: uuid.UUID, year: int) -> str:
    prefix = f"MUT-{year}-"
    used = db.scalars(select(Document.doc_number).where(Document.organization_id == org, Document.doc_number.like(f"{prefix}%")))
    n = max((int(x[len(prefix):]) for x in used if x[len(prefix):].isdigit()), default=0)
    return f"{prefix}{n + 1:03d}"


def transfer_lines(db: Session, org: uuid.UUID, body: TransferIn) -> list[LineInput]:
    src, src_line = _grant_line(db, org, body.from_grant_id, body.from_budget_line_id)
    dst = dst_line = None
    if body.to_grant_id is not None:
        if body.to_grant_id == body.from_grant_id and body.to_budget_line_id == body.from_budget_line_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Proiectul și linia de destinație sunt aceleași cu sursa")
        dst, dst_line = _grant_line(db, org, body.to_grant_id, body.to_budget_line_id)
    expense = _account(db, org, "716.1", "716")
    target_expense = expense if dst is not None else _account(db, org, "718.1", "718")
    income, deferred = _account(db, org, "616.1", "616"), _account(db, org, "537.3", "537")
    via = _account(db, org, "544.3", "544")  # cont de tranzit: se închide în același document
    text = body.reason.strip()
    src_label = f"{src.code}{' ' + src_line.code if src_line else ''}"
    own = dict(activity_kind_id=body.to_activity_kind_id, activity_type="economic") if dst is None and body.to_activity_kind_id else {}
    lines = [
        LineInput(debit_account_id=target_expense.id, credit_account_id=via.id, amount=body.amount, entry_date=body.doc_date,
                  grant_id=dst.id if dst else None, budget_line_id=dst_line.id if dst_line else None,
                  description=f"Cheltuiala preluată de pe {src_label}: {text}", **own),
        LineInput(debit_account_id=via.id, credit_account_id=expense.id, amount=body.amount, entry_date=body.doc_date,
                  grant_id=src.id, budget_line_id=src_line.id if src_line else None, description=f"Cheltuiala scoasă de pe {src_label}: {text}"),
    ]  # fmt: skip
    if body.with_income:
        lines.append(LineInput(debit_account_id=income.id, credit_account_id=deferred.id, amount=body.amount, entry_date=body.doc_date,
                               grant_id=src.id, description=f"Venitul {src.code} micșorat (cheltuiala mutată): {text}"))  # fmt: skip
        if dst is not None:
            lines.append(LineInput(debit_account_id=deferred.id, credit_account_id=income.id, amount=body.amount, entry_date=body.doc_date,
                                   grant_id=dst.id, description=f"Venitul {dst.code} (cheltuiala preluată de pe {src.code}): {text}"))  # fmt: skip
    return lines


@router.post("/grants/transfer-expense", response_model=TransferOut, status_code=status.HTTP_201_CREATED)
def transfer_expense(body: TransferIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> TransferOut:
    """Document „Mutare cheltuială între proiecte”: documentul inițial rămâne neatins."""
    ctx.require(POSTING_ROLES)
    org = ctx.organization_id
    lines = transfer_lines(db, org, body)
    doc = Document(organization_id=org, type=DocumentType.other, doc_number=_next_number(db, org, body.doc_date.year),
                   doc_date=body.doc_date, currency="MDL", total_amount=body.amount, uploaded_by=ctx.user.id)  # fmt: skip
    db.add(doc)
    db.flush()
    try:
        post_document(db, organization_id=org, document_id=doc.id, user_id=ctx.user.id, lines=lines)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    write_audit(db, action="create", entity="documents", entity_id=doc.id, organization_id=org, user_id=ctx.user.id,
                new_values={"operation": "transfer_expense", "amount": str(body.amount), "from": str(body.from_grant_id),
                            "to": str(body.to_grant_id) if body.to_grant_id else "own"})  # fmt: skip
    db.commit()
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.id.in_({x.debit_account_id for x in lines} | {x.credit_account_id for x in lines})))}
    return TransferOut(document_id=doc.id, doc_number=doc.doc_number or "", lines=[
        {"debit": codes[x.debit_account_id], "credit": codes[x.credit_account_id], "amount": str(x.amount), "description": x.description}
        for x in lines])  # fmt: skip
