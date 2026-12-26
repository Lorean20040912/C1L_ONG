"""Facturile primite: același număr (și serie) de la același furnizor în același an nu se admite de două ori."""

import re
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, case, extract, func, or_, select
from sqlalchemy.orm import Session

from app.catalogs.models import Counterparty
from app.core.enums import DocumentStatus, DocumentType
from app.documents.models import Document, Invoice

PURCHASE_TYPES = (DocumentType.invoice, DocumentType.e_invoice)


def _norm(value: str | None) -> str:
    return " ".join((value or "").split()).casefold()


LEAD = re.compile(r"^\s*([^\W\d_]+)[\s\-/№.]*")


ZEROS = re.compile(r"^([^\W\d_]*)0+(?=\d)")


def _key(value: str | None) -> str:
    """„S-77”, „S 77”, „S077” și seria S + nr. 77 sunt același număr (e-Factura scrie „EBP000685705”, scanul citește
    „EBP 685705”); separatorii dintre cifre rămân („1/12” ≠ „11/2”)."""
    return ZEROS.sub(r"\1", re.sub(r"\s+", "", LEAD.sub(r"\1", value or ""))).casefold()


def _sql_key(expr):
    lead = func.regexp_replace(expr, r"^\s*([[:alpha:]]+)[-[:space:]/№.]*", r"\1")
    flat = func.regexp_replace(lead, r"\s+", "", "g")
    return func.lower(func.regexp_replace(flat, r"^([[:alpha:]]*)0+([0-9])", r"\1\2"))


FISCAL = re.compile(r"^[a-z]{2,4}[0-9]{6,}$")


def duplicate_invoice(db: Session, *, organization_id: uuid.UUID, counterparty_id: uuid.UUID | None, doc_number: str | None,
                      doc_date: date | None, series: str | None = None, exclude_id: uuid.UUID | None = None,
                      total: Decimal | None = None) -> Document | None:  # fmt: skip
    """Documentul existent cu același furnizor, aceeași serie și număr (fără deosebire de litere, spații, cratime) și an.
    Seria fiscală cu număr lung (ca în e-Factura, „EBP000685705”) e unică: se găsește și la alt furnizor (fișă dublată,
    scan fără furnizor) sau în alt an, dacă suma e aceeași (ori nu se știe)."""
    if not _norm(doc_number):
        return None
    number = doc_number or ""
    combined = number if series and number.upper().startswith(series.upper()) else f"{series or ''}{number}"
    full = _key(combined)
    if FISCAL.match(re.sub(r"\s+", "", LEAD.sub(r"\1", combined)).casefold()):
        twin = _fiscal_twin(db, organization_id, full, exclude_id, total)
        if twin is not None:
            return twin
    if not counterparty_id or doc_date is None:
        return None
    from app.fix6.models import ScannedFile

    # seria documentului scanat (încă fără factură): cea scrisă de contabil, altfel cea citită de AI
    scan_series = case((ScannedFile.ai_fields.has_key("series_set"), ScannedFile.ai_fields["series_set"].astext),
                       else_=ScannedFile.ai_fields["series"].astext)  # fmt: skip
    q = (select(Document).outerjoin(Invoice, Invoice.document_id == Document.id)
         .outerjoin(ScannedFile, ScannedFile.document_id == Document.id)
         .where(Document.organization_id == organization_id,
                Document.counterparty_id == counterparty_id,
                Document.type.in_(PURCHASE_TYPES), Document.deletion_mark.is_not(True),
                Document.status != DocumentStatus.rejected,
                # seria + numărul salvat; și numărul vechi salvat cu seria lipită („EBX000123456”)
                or_(_sql_key(func.concat(Invoice.series, Document.doc_number)) == full,
                    _sql_key(func.coalesce(Document.doc_number, "")) == full,
                    and_(Invoice.document_id.is_(None), _sql_key(func.concat(scan_series, Document.doc_number)) == full)),
                extract("year", Document.doc_date) == doc_date.year))  # fmt: skip
    if exclude_id:
        q = q.where(Document.id != exclude_id)
    return db.scalars(q.limit(1)).first()


def _fiscal_twin(db: Session, organization_id: uuid.UUID, full: str, exclude_id: uuid.UUID | None,
                 total: Decimal | None) -> Document | None:  # fmt: skip
    from app.fix6.models import ScannedFile

    scan_series = case((ScannedFile.ai_fields.has_key("series_set"), ScannedFile.ai_fields["series_set"].astext),
                       else_=ScannedFile.ai_fields["series"].astext)  # fmt: skip
    q = (select(Document).outerjoin(Invoice, Invoice.document_id == Document.id)
         .outerjoin(ScannedFile, ScannedFile.document_id == Document.id)
         .where(Document.organization_id == organization_id, Document.type.in_(PURCHASE_TYPES),
                Document.deletion_mark.is_not(True), Document.status != DocumentStatus.rejected,
                or_(_sql_key(func.concat(Invoice.series, Document.doc_number)) == full,
                    _sql_key(func.coalesce(Document.doc_number, "")) == full,
                    and_(Invoice.document_id.is_(None), _sql_key(func.concat(scan_series, Document.doc_number)) == full))))  # fmt: skip
    if exclude_id:
        q = q.where(Document.id != exclude_id)
    for d in db.scalars(q.limit(20)):
        if total is None or d.total_amount is None or abs(Decimal(d.total_amount) - Decimal(total)) < Decimal("0.01"):
            return d
    return None


def duplicate_message(db: Session, doc: Document, doc_number: str, doc_date: date) -> str:
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    when = doc.doc_date.strftime("%d.%m.%Y") if doc.doc_date else str(doc_date.year)
    return (f"Factura nr. {doc_number.strip()} de la furnizorul „{cp.name if cp else 'necunoscut'}” este deja introdusă în anul "
            f"{doc_date.year} (din {when}); același număr de la același furnizor nu se admite de două ori")  # fmt: skip
