"""Decontările cu bugetul pe salarii: impozitul pe venit, CNAS și CNAM calculate pe lună vs. plătite.

Plățile se găsesc în două feluri:
- plățile cumulate ale aplicației (`payment_orders.kind = grouped_tax`), legate de rândurile calculului lunii;
- ordinele obișnuite introduse de mână sau din extras (ex. preluate din 1C), recunoscute după destinație
  („impozit pe venit”, „CNAS”, „CNAM”, Trezoreria), atribuite lunii de dinaintea datei plății.

Greșelile găsite: suma plătită ≠ suma calculată; plata pe codul altui impozit (supraplata la unul = lipsa la
altul); ordinul de impozit înregistrat ca plată către furnizor (Dt 521 în loc de 533/534). Corectarea:
ordinul se reclasifică (tipul impozitului și luna, repartizat pe persoane și granturi) și se reînregistrează;
pentru lipsa rămasă se creează ordinul de plată al diferenței.
Funcțiile nu fac commit.
"""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder, PaymentOrderLine
from app.payroll.service import period_entries
from app.posting.engine import PostingError, unpost_document

KINDS = ("income_tax", "cnas", "cnam")
LABELS = {"income_tax": "impozitul pe venit", "cnas": "CNAS", "cnam": "CNAM"}
CENT = Decimal("0.01")
_PATTERNS = {
    "income_tax": re.compile(r"impozit|\bIV\b|venit(ul)? din salari", re.I),
    "cnas": re.compile(r"CNAS|\bCAS\b|BASS|asigur[aă]ri(le)? sociale|contribu[tț]ii sociale", re.I),
    "cnam": re.compile(r"CNAM|\bCAM\b|asigur[aă]ri(le)? medicale|prime(le)? de asigurare", re.I),
}
_TREASURY = re.compile(r"trezor|ministerul finan|\bMF\b|TREZ|TRPC", re.I)


def classify(purpose: str | None, beneficiary: str | None = None, iban: str | None = None) -> str | None:
    """Tipul impozitului din destinația ordinului (None = nu e plată de impozit pe salarii)."""
    text = purpose or ""
    hits = [k for k, p in _PATTERNS.items() if p.search(text)]
    if len(hits) == 1:
        return hits[0]
    if "income_tax" in hits and len(hits) > 1:  # „impozit … asigurări sociale”: CNAS/CNAM e mai specific
        hits.remove("income_tax")
        return hits[0] if len(hits) == 1 else None
    return None


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _next_month(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)


@dataclass
class OrderRef:
    document_id: uuid.UUID
    number: str | None
    doc_date: date | None
    amount: Decimal
    kind: str  # grouped_tax | regular
    tax_kind: str | None
    is_posted: bool
    purpose: str | None


@dataclass
class Settlement:
    year: int
    month: int
    tax_kind: str
    calculated: Decimal = Decimal(0)
    paid: Decimal = Decimal(0)
    orders: list[OrderRef] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def difference(self) -> Decimal:  # pozitiv = supraplată, negativ = datorie
        return self.paid - self.calculated


def due_parts(db: Session, org: uuid.UUID, year: int, month: int, tax_kind: str) -> dict[tuple, Decimal]:
    """(rândul calculului, grant, persoana) → suma impozitului din calculul lunii."""
    out: dict[tuple, Decimal] = defaultdict(Decimal)
    for row in period_entries(db, org, year, month):
        parts = (row.entry.calc_details or {}).get("funding") or []
        if parts:
            for p in parts:
                amount = Decimal(str(p.get(tax_kind) or 0))
                if amount:
                    out[(row.entry.id, uuid.UUID(p["grant_id"]) if p.get("grant_id") else None, row.person.id)] += amount
        else:
            amount = Decimal(str(getattr(row.entry, tax_kind, 0) or 0))
            if amount:
                out[(row.entry.id, None, row.person.id)] += amount
    return dict(out)


def _paid_lines(db: Session, org: uuid.UUID, entry_ids: list, tax_kind: str, exclude: uuid.UUID | None = None) -> dict[tuple, Decimal]:
    out: dict[tuple, Decimal] = defaultdict(Decimal)
    if not entry_ids:
        return out
    q = (
        select(PaymentOrderLine.payroll_entry_id, PaymentOrderLine.grant_id, PaymentOrderLine.person_id, PaymentOrderLine.amount)
        .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
        .join(Document, Document.id == PaymentOrder.document_id)
        .where(Document.organization_id == org, Document.deletion_mark.isnot(True), PaymentOrder.kind == "grouped_tax",
               PaymentOrder.tax_kind == tax_kind, PaymentOrderLine.payroll_entry_id.in_(entry_ids))
    )  # fmt: skip
    if exclude:
        q = q.where(Document.id != exclude)
    for e, g, p, a in db.execute(q):
        out[(e, g, p)] += a
    return out


def _orders(db: Session, org: uuid.UUID, year: int, month: int) -> list[tuple[Document, PaymentOrder, str | None, set]]:
    """Ordinele de impozit ale lunii: cumulate (după rândurile calculului) și obișnuite (plătite luna următoare)."""
    out = []
    first, last = _month_bounds(year, month)
    grouped = db.execute(
        select(Document, PaymentOrder).join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.organization_id == org, Document.deletion_mark.isnot(True), PaymentOrder.kind == "grouped_tax")
    ).all()  # fmt: skip
    entry_ids = {r.entry.id for r in period_entries(db, org, year, month)}
    for doc, po in grouped:
        if po.tax_kind in KINDS and any(ln.payroll_entry_id in entry_ids for ln in po.lines):
            out.append((doc, po, po.tax_kind, entry_ids))
    ny, nm = _next_month(year, month)
    nfirst, nlast = _month_bounds(ny, nm)
    regular = db.execute(
        select(Document, PaymentOrder).join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.organization_id == org, Document.deletion_mark.isnot(True),
               PaymentOrder.direction == PaymentDirection.outgoing, PaymentOrder.kind.is_distinct_from("grouped_tax"),
               Document.doc_date.between(nfirst, nlast))
    ).all()  # fmt: skip
    for doc, po in regular:
        kind = classify(po.purpose, po.beneficiary_name, po.beneficiary_iban)
        if kind:
            out.append((doc, po, kind, entry_ids))
    return out


def settlements(db: Session, org: uuid.UUID, year: int) -> list[Settlement]:
    rows: list[Settlement] = []
    for month in range(1, 13):
        month_rows = {}
        orders = _orders(db, org, year, month)
        for kind in KINDS:
            s = Settlement(year, month, kind, calculated=sum(due_parts(db, org, year, month, kind).values(), Decimal(0)))
            for doc, po, k, entry_ids in orders:
                if k != kind:
                    continue
                if po.kind == "grouped_tax":
                    amount = sum((ln.amount for ln in po.lines if ln.payroll_entry_id in entry_ids), Decimal(0))
                else:
                    amount = Decimal(doc.total_amount or 0)
                    s.issues.append(
                        f"Ordinul nr. {doc.doc_number or '—'} din {doc.doc_date:%d.%m.%Y} ({amount} lei) e un ordin obișnuit"
                        + (" înregistrat ca plată către furnizor (Dt 521), nu ca impozit" if doc.is_posted else "")
                        + ": reclasificați-l ca plată de " + LABELS[kind] + "."
                    )
                if doc.is_posted:
                    s.paid += amount
                s.orders.append(OrderRef(doc.id, doc.doc_number, doc.doc_date, amount, po.kind or "regular", k,
                                         bool(doc.is_posted), po.purpose))  # fmt: skip
            month_rows[kind] = s
        # plata pe codul greșit: supraplata la un impozit = lipsa la altul
        for a in KINDS:
            for b in KINDS:
                sa, sb = month_rows[a], month_rows[b]
                if a != b and sa.difference > 0 and sa.difference == -sb.difference:
                    sa.issues.append(f"Supraplata de {sa.difference} lei la {LABELS[a]} e egală cu lipsa la {LABELS[b]}: "
                                     f"probabil s-a plătit pe codul greșit. Reclasificați ordinul ca {LABELS[b]}.")  # fmt: skip
        wrong_code = any("codul greșit" in i for x in month_rows.values() for i in x.issues)
        for s in month_rows.values():
            if s.calculated or s.paid or s.orders:
                if s.difference < 0 and not wrong_code:
                    s.issues.append(f"Lipsesc {-s.difference} lei: creați ordinul pentru diferență.")
                elif s.difference > 0 and not wrong_code:
                    s.issues.append(f"Supraplată de {s.difference} lei (se poate compensa sau restitui).")
                rows.append(s)
    return rows


def _allocate(amount: Decimal, weights: dict[tuple, Decimal]) -> dict[tuple, Decimal]:
    """Suma repartizată proporțional pe chei; restul de bani pe ultima cheie."""
    keys = [k for k, w in weights.items() if w > 0]
    if not keys:
        raise PostingError("Nu există calculul impozitului pe luna aleasă")
    total = sum((weights[k] for k in keys), Decimal(0))
    out = {k: (amount * weights[k] / total).quantize(CENT) for k in keys}
    out[keys[-1]] += amount - sum(out.values(), Decimal(0))
    return {k: v for k, v in out.items() if v}


def reclassify(db: Session, org: uuid.UUID, document_id: uuid.UUID, tax_kind: str, year: int, month: int,
               user_id: uuid.UUID | None) -> Document:  # fmt: skip
    """Ordinul (obișnuit sau cumulat pe alt cod) devine plată de `tax_kind` pe luna dată, repartizată pe persoane
    și granturi după ce mai e de plătit, apoi se reînregistrează (Dt 533/534 — Kt 242)."""
    from app.documents.posting import post_payment

    if tax_kind not in KINDS:
        raise PostingError("Alegeți tipul: impozit pe venit, CNAS sau CNAM")
    row = db.execute(
        select(Document, PaymentOrder).join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.id == document_id, Document.organization_id == org).with_for_update(of=Document)
    ).first()  # fmt: skip
    if row is None:
        raise PostingError("Ordinul de plată nu a fost găsit")
    doc, po = row
    if po.direction != PaymentDirection.outgoing or not doc.total_amount:
        raise PostingError("Doar o plată (ieșire) cu sumă se reclasifică")
    was_posted = bool(doc.is_posted)
    old = {"kind": po.kind, "tax_kind": po.tax_kind, "lines": len(po.lines)}
    if was_posted:
        unpost_document(db, organization_id=org, document_id=doc.id, user_id=user_id)
    due = due_parts(db, org, year, month, tax_kind)
    paid = _paid_lines(db, org, [k[0] for k in due], tax_kind, exclude=doc.id)
    remaining = {k: max(Decimal(0), v - paid.get(k, Decimal(0))) for k, v in due.items()}
    weights = remaining if any(remaining.values()) else due
    parts = _allocate(Decimal(doc.total_amount), weights)
    po.lines.clear()
    db.flush()
    for (entry_id, grant_id, person_id), amount in parts.items():
        po.lines.append(PaymentOrderLine(payroll_entry_id=entry_id, grant_id=grant_id, person_id=person_id, amount=amount))
    po.kind, po.tax_kind = "grouped_tax", tax_kind
    doc.type = DocumentType.payment_order
    db.flush()
    if was_posted:
        post_payment(db, org, doc.id, user_id)
    write_audit(db, action="update", entity="documents", entity_id=doc.id, organization_id=org, user_id=user_id,
                old_values=old, new_values={"kind": "grouped_tax", "tax_kind": tax_kind, "month": f"{month:02d}.{year}",
                                            "lines": len(parts), "reason": "corectarea plății impozitului"})  # fmt: skip
    return doc


def difference_order(db: Session, org: uuid.UUID, year: int, month: int, tax_kind: str, bank_account_id: uuid.UUID,
                     doc_date: date, user_id: uuid.UUID | None) -> Document:  # fmt: skip
    """Ordinul de plată (ciornă) pentru ce a rămas neplătit din impozitul lunii, pe persoane și granturi."""
    from app.bank.models import BankAccount
    from app.payroll.service import TAX_KINDS

    bank = db.get(BankAccount, bank_account_id)
    if bank is None or bank.organization_id != org:
        raise PostingError("Contul bancar nu aparține organizației")
    due = due_parts(db, org, year, month, tax_kind)
    paid = _paid_lines(db, org, [k[0] for k in due], tax_kind)
    remaining = {k: v - paid.get(k, Decimal(0)) for k, v in due.items() if v - paid.get(k, Decimal(0)) > 0}
    if not remaining:
        raise PostingError(f"Pentru {LABELS[tax_kind]} pe {month:02d}.{year} nu mai e nimic de plătit")
    total = sum(remaining.values(), Decimal(0))
    doc = Document(organization_id=org, type=DocumentType.payment_order, doc_date=doc_date, total_amount=total,
                   currency="MDL", uploaded_by=user_id)  # fmt: skip
    db.add(doc)
    db.flush()
    label = TAX_KINDS[tax_kind][0]
    po = PaymentOrder(document_id=doc.id, direction=PaymentDirection.outgoing, bank_account_id=bank.id, kind="grouped_tax",
                      tax_kind=tax_kind, purpose=f"{label} {month:02d}.{year} — diferența (corectare)")  # fmt: skip
    po.lines = [PaymentOrderLine(payroll_entry_id=e, grant_id=g, person_id=p, amount=a) for (e, g, p), a in remaining.items()]
    db.add(po)
    db.flush()
    write_audit(db, action="create", entity="documents", entity_id=doc.id, organization_id=org, user_id=user_id,
                new_values={"kind": "grouped_tax", "tax_kind": tax_kind, "total": str(total), "reason": "diferența impozitului"})  # fmt: skip
    return doc
