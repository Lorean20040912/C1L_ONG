"""Alimentarea registrului TVA (`vat_invoices`) din documentele de vânzări / achiziții (lotul L2b).

Rândurile se produc în același loc și din aceleași sume ca înregistrările contabile (`Ctx.reg` în `service.py`,
`register_rows` în `sales/service.py`), deci TVA din registru = TVA din contul 534.4 al documentului. Rândurile
automate (`note = AUTO`) nu fac Dt/Kt (TVA e deja în document), sunt idempotente și dispar la deînregistrare;
o factură fiscală introdusă manual pentru același document are prioritate și nu se dublează."""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.documents.models import Document
from app.l6.models import VatInvoice, VatSettlement
from app.posting.engine import PostingError

AUTO = "auto:l2b"
ZERO = Decimal(0)


@dataclass(frozen=True)
class RegRow:
    direction: str  # issued | received
    kind: str  # regular | exempt | advance | advance_applied
    counterparty_id: uuid.UUID | None
    rate: Decimal
    base: Decimal
    vat: Decimal


def _locked_month(db: Session, org_id: uuid.UUID, on: date) -> bool:
    return db.scalar(select(VatSettlement.id).where(
        VatSettlement.organization_id == org_id, VatSettlement.year == on.year, VatSettlement.month == on.month,
        VatSettlement.status == "closed")) is not None  # fmt: skip


def clear_register(db: Session, org_id: uuid.UUID, doc: Document) -> None:
    """Scoate rândurile automate ale documentului (la deînregistrare / anulare)."""
    rows = list(db.scalars(select(VatInvoice).where(
        VatInvoice.organization_id == org_id, VatInvoice.source_document_id == doc.id, VatInvoice.note == AUTO,
        VatInvoice.status == "posted")))  # fmt: skip
    if rows and doc.doc_date and _locked_month(db, org_id, doc.doc_date):
        raise PostingError(
            f"Luna {doc.doc_date.month:02d}.{doc.doc_date.year} are reglementarea TVA închisă: documentul are TVA în registru; "
            "redeschideți reglementarea TVA a lunii înainte de a-l deînregistra")  # fmt: skip
    for r in rows:
        r.status = "cancelled"
    db.flush()


def purge_cancelled(db: Session, org_id: uuid.UUID, doc_id: uuid.UUID) -> None:
    """La ștergerea documentului: rândurile automate anulate dispar și ele."""
    for r in db.scalars(select(VatInvoice).where(VatInvoice.organization_id == org_id, VatInvoice.source_document_id == doc_id,
                                                 VatInvoice.note == AUTO, VatInvoice.status == "cancelled")):  # fmt: skip
        db.delete(r)
    db.flush()


def replace_register(db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None, doc: Document, number: str,
                     rows: list[RegRow]) -> list[VatInvoice]:  # fmt: skip
    """(Re)creează rândurile registrului pentru documentul înregistrat, grupate pe (direcție, tip, contrapartidă, cotă)."""
    manual = db.scalar(select(VatInvoice.id).where(
        VatInvoice.organization_id == org_id, VatInvoice.source_document_id == doc.id, VatInvoice.note.is_distinct_from(AUTO),
        VatInvoice.status != "cancelled"))  # fmt: skip
    if manual is not None:
        return []  # factura fiscală manuală are prioritate
    clear_register(db, org_id, doc)
    from app.workspaces.models import Organization

    org = db.get(Organization, org_id)
    if not (org and org.vat_payer_from and doc.doc_date and org.vat_payer_from <= doc.doc_date):
        return []  # neplătitorul de TVA nu are registru de facturi fiscale (cartea de vânzări / achiziții)
    if rows and _locked_month(db, org_id, doc.doc_date):
        raise PostingError(
            f"Luna {doc.doc_date.month:02d}.{doc.doc_date.year} are reglementarea TVA închisă: documentul cu TVA nu mai poate fi "
            "înregistrat în ea; redeschideți reglementarea TVA a lunii")  # fmt: skip
    grouped: dict[tuple, list[Decimal]] = {}
    for r in rows:
        acc = grouped.setdefault((r.direction, r.kind, r.counterparty_id, r.rate), [ZERO, ZERO])
        acc[0] += r.base
        acc[1] += r.vat
    out = []
    for (direction, kind, cp, rate), (base, vat) in grouped.items():
        if base == 0 and vat == 0:
            continue
        inv = VatInvoice(organization_id=org_id, source_document_id=doc.id, direction=direction, kind=kind, number=number,
                         issue_date=doc.doc_date, counterparty_id=cp, base=base, vat_rate=rate, vat_amount=vat,
                         status="posted", note=AUTO, created_by=user_id)  # fmt: skip
        db.add(inv)
        out.append(inv)
    db.flush()
    return out


def register_vat_total(db: Session, org_id: uuid.UUID, doc_id: uuid.UUID) -> tuple[Decimal, Decimal]:
    """(TVA colectată, TVA deductibilă) din rândurile automate ale documentului, cu semn (storno avans = −)."""
    issued = received = ZERO
    for r in db.scalars(select(VatInvoice).where(VatInvoice.organization_id == org_id, VatInvoice.source_document_id == doc_id,
                                                 VatInvoice.note == AUTO, VatInvoice.status == "posted")):  # fmt: skip
        sign = -1 if r.kind == "advance_applied" else 1
        if r.direction == "issued":
            issued += Decimal(r.vat_amount) * sign
        else:
            received += Decimal(r.vat_amount) * sign
    return issued, received
