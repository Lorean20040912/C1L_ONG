"""Operațiuni manuale, șabloane, stornare, certificate de decontare (1C 10.1, 10.3.12).

Conturile se dau prin cod (planul oficial, Ordin 119/2013) și se caută în planul organizației.
Funcțiile nu fac commit. Motorul (`posting.engine`) acceptă doar sume pozitive, de aceea stornarea
este o contra-înregistrare: același document cu Dt/Kt inversate, legat de original.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Account, Counterparty, Department
from app.core.enums import DocumentType, SubcontoType
from app.documents.models import Document
from app.l6.models import ManualOperation, OperationTemplate
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document, unpost_document
from app.posting.models import EntryLine, EntryLineAnalytics
from app.posting.rules import policy_in_force

CENT = Decimal("0.01")


@dataclass
class LineSpec:
    debit: str
    credit: str
    amount: Decimal
    description: str | None = None
    grant_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None  # analitica contului de decontări (Dt și/sau Kt)
    department_id: uuid.UUID | None = None  # subdiviziunea / locul de cost (secția, comanda) — 811, 812, 821


def account_by_code(db: Session, organization_id: uuid.UUID, code: str) -> Account:
    account = db.scalar(
        select(Account).where(
            Account.organization_id == organization_id, Account.code == code, Account.is_group.is_not(True)
        )
    )
    if account is None:
        raise PostingError(f"Contul {code} lipsește din planul de conturi")
    return account


def setting_account(db: Session, organization_id: uuid.UUID, on_date: date, key: str, default: str) -> str:
    """Cont ales în Setări (politica contabilă, `settings.<key>`), altfel cel implicit."""
    policy = policy_in_force(db, organization_id, on_date)
    return ((policy.settings or {}).get(key) if policy else None) or default


def new_document(
    db: Session, organization_id: uuid.UUID, number: str | None, doc_date: date, user_id: uuid.UUID | None,
    counterparty_id: uuid.UUID | None = None, total: Decimal | None = None,
) -> Document:
    doc = Document(
        organization_id=organization_id, type=DocumentType.other, doc_number=number, doc_date=doc_date,
        uploaded_by=user_id, counterparty_id=counterparty_id, total_amount=total,
    )
    db.add(doc)
    db.flush()
    return doc


def check_counterparty(db: Session, organization_id: uuid.UUID, counterparty_id: uuid.UUID | None) -> None:
    if counterparty_id is not None and db.scalar(
        select(Counterparty.id).where(Counterparty.id == counterparty_id, Counterparty.organization_id == organization_id)
    ) is None:
        raise PostingError("Contrapartida nu aparține organizației")


def line_inputs(db: Session, organization_id: uuid.UUID, specs: list[LineSpec], entry_date: date) -> list[LineInput]:
    out: list[LineInput] = []
    for i, s in enumerate(specs, start=1):
        amount = Decimal(s.amount).quantize(CENT)
        if amount <= 0:
            raise PostingError(f"Rândul {i}: suma trebuie să fie pozitivă")
        if s.debit == s.credit:
            raise PostingError(f"Rândul {i}: contul debitor și cel creditor coincid")
        check_counterparty(db, organization_id, s.counterparty_id)
        if s.department_id is not None and db.scalar(
            select(Department.id).where(Department.id == s.department_id, Department.organization_id == organization_id)
        ) is None:
            raise PostingError(f"Rândul {i}: subdiviziunea nu aparține organizației")
        analytics = (
            [AnalyticsInput(side=side, subconto_type=SubcontoType.counterparty, ref_id=s.counterparty_id) for side in "DK"]
            if s.counterparty_id
            else []
        )
        out.append(
            LineInput(
                debit_account_id=account_by_code(db, organization_id, s.debit).id,
                credit_account_id=account_by_code(db, organization_id, s.credit).id,
                amount=amount, entry_date=entry_date, grant_id=s.grant_id, description=s.description, analytics=analytics,
                department_id=s.department_id,
            )
        )
    return out


def create_operation(
    db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, *, kind: str, doc_date: date,
    specs: list[LineSpec], number: str | None = None, note: str | None = None, basis: str | None = None,
    counterparty_id: uuid.UUID | None = None, template_id: uuid.UUID | None = None,
    storno_of_id: uuid.UUID | None = None,
) -> ManualOperation:
    if not specs:
        raise PostingError("Operațiunea nu are rânduri")
    if template_id is not None and db.scalar(
        select(OperationTemplate.id).where(OperationTemplate.id == template_id, OperationTemplate.organization_id == organization_id)
    ) is None:
        raise PostingError("Șablonul nu aparține organizației")
    check_counterparty(db, organization_id, counterparty_id)
    total = sum((Decimal(s.amount) for s in specs), Decimal(0)).quantize(CENT)
    lines = line_inputs(db, organization_id, specs, doc_date)
    doc = new_document(db, organization_id, number, doc_date, user_id, counterparty_id, total)
    post_document(db, organization_id=organization_id, document_id=doc.id, lines=lines, user_id=user_id,
                  rule_refs=[f"l6.{kind}"])  # fmt: skip
    op = ManualOperation(
        organization_id=organization_id, document_id=doc.id, kind=kind, doc_date=doc_date, amount=total,
        storno_of_id=storno_of_id, template_id=template_id, counterparty_id=counterparty_id,
        basis=basis, note=note, created_by=user_id,
    )
    db.add(op)
    db.flush()
    return op


def get_operation(db: Session, organization_id: uuid.UUID, operation_id: uuid.UUID) -> ManualOperation:
    op = db.scalar(select(ManualOperation).where(ManualOperation.id == operation_id, ManualOperation.organization_id == organization_id))
    if op is None:
        raise LookupError("Operațiunea nu a fost găsită")
    return op


def operation_entries(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> list[EntryLine]:
    return list(db.scalars(select(EntryLine).where(EntryLine.organization_id == organization_id, EntryLine.document_id == document_id).order_by(EntryLine.line_no)))


def storno_operation(
    db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, operation_id: uuid.UUID,
    doc_date: date | None = None, note: str | None = None,
) -> ManualOperation:
    """Stornarea (1C 10.1.2): document nou cu aceleași rânduri, Dt ↔ Kt inversate; originalul rămâne înregistrat."""
    original = get_operation(db, organization_id, operation_id)
    if original.status != "posted":
        raise PostingError("Se storno-ază doar o operațiune înregistrată")
    if original.storno_of_id is not None:
        raise PostingError("Un document de stornare nu se storno-ază din nou")
    if db.scalar(select(ManualOperation.id).where(ManualOperation.storno_of_id == original.id, ManualOperation.status == "posted")):
        raise PostingError("Operațiunea are deja un document de stornare")
    on = doc_date or original.doc_date
    entries = operation_entries(db, organization_id, original.document_id)
    analytics: dict[int, list[AnalyticsInput]] = {}
    for row in db.scalars(select(EntryLineAnalytics).where(EntryLineAnalytics.entry_line_id.in_([e.id for e in entries]))):
        analytics.setdefault(row.entry_line_id, []).append(
            AnalyticsInput(side="K" if row.side == "D" else "D", subconto_type=row.subconto_type, ref_id=row.ref_id)
        )
    doc = new_document(db, organization_id, f"STORNO-{original.document_id.hex[:6]}", on, user_id, original.counterparty_id, original.amount)
    lines = [
        LineInput(
            debit_account_id=e.credit_account_id, credit_account_id=e.debit_account_id, amount=e.amount, entry_date=on,
            grant_id=e.grant_id, currency=e.currency, currency_amount=e.currency_amount, department_id=e.department_id,
            description=f"Storno: {e.description or ''}".strip(), analytics=analytics.get(e.id, []),
        )
        for e in entries
    ]
    post_document(db, organization_id=organization_id, document_id=doc.id, lines=lines, user_id=user_id, rule_refs=["l6.storno"])
    storno = ManualOperation(
        organization_id=organization_id, document_id=doc.id, kind="storno", doc_date=on, amount=original.amount,
        storno_of_id=original.id, counterparty_id=original.counterparty_id, note=note, created_by=user_id,
    )
    db.add(storno)
    db.flush()
    return storno


def cancel_operation(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, operation_id: uuid.UUID) -> ManualOperation:
    """Anularea înregistrării (Dezînregistrare): operațiunea rămâne în jurnal, cu statutul „anulată”."""
    op = get_operation(db, organization_id, operation_id)
    if op.status != "posted":
        raise PostingError("Operațiunea este deja anulată")
    if db.scalar(select(ManualOperation.id).where(ManualOperation.storno_of_id == op.id, ManualOperation.status == "posted")):
        raise PostingError("Anulați întâi documentul de stornare")
    unpost_document(db, organization_id=organization_id, document_id=op.document_id, user_id=user_id)
    op.status = "cancelled"
    db.flush()
    return op


# ───────────── șabloane ─────────────

def template_specs(template: OperationTemplate, amount: Decimal | None) -> list[LineSpec]:
    """Rândurile șablonului; suma din șablon e fixă, altfel se folosește `amount` (suma operațiunii)."""
    specs = []
    for row in template.lines:
        value = row.get("amount") or amount
        if not value:
            raise PostingError(f"Șablonul „{template.name}” cere suma operațiunii")
        specs.append(LineSpec(debit=row["debit"], credit=row["credit"], amount=Decimal(str(value)), description=row.get("description")))
    return specs
