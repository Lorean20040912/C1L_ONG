"""Tranșele primite fără a le lega de mână.

- Încasarea din extrasul bancar, înregistrată pe un grant, se leagă singură de prima tranșă încă neprimită a lui:
  suma în lei din extras dă cursul tranșei, iar rapoartele în lucru se recalculează.
- Rapoartele deja depuse, preluate din formular, aduc cursul fiecărui transfer: tranșa care nu are încă un curs
  îl primește de acolo (până vine extrasul, care îl înlocuiește cu cursul băncii)."""

import uuid
from collections import Counter
from decimal import Decimal

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.grants.models import Grant, GrantTranche
from app.posting.models import EntryLine

OPEN = ("planned", "recognized")


def funding_receipt_twin(db: Session, organization_id: uuid.UUID, tranche: GrantTranche):
    """„Intrare de finanțare” (Kt 537) deja înregistrată pentru aceeași sumă: legată și de extras, fondul s-ar dubla."""
    from app.ffx.models import FfxDocument

    return db.execute(
        select(Document.doc_number, Document.doc_date)
        .join(FfxDocument, FfxDocument.document_id == Document.id)
        .join(EntryLine, EntryLine.document_id == Document.id)
        .where(FfxDocument.organization_id == organization_id, FfxDocument.kind == "funding_receipt",
               FfxDocument.status == "posted", FfxDocument.grant_id == tranche.grant_id,
               or_(EntryLine.currency_amount == tranche.amount, EntryLine.amount == tranche.amount))
        .limit(1)
    ).first()  # fmt: skip


def link_receipt(db: Session, tranche: GrantTranche, doc: Document) -> None:
    tranche.received_document_id = doc.id
    tranche.status = "received"
    if doc.total_amount and (doc.currency or "MDL").upper() == "MDL" and (tranche.currency or "MDL").upper() != "MDL" and tranche.amount:
        # suma în lei din extras = cursul la care a convertit banca; rapoartele în lucru se recalculează cu el
        tranche.amount_mdl = doc.total_amount
        tranche.exchange_rate = (Decimal(doc.total_amount) / Decimal(tranche.amount)).quantize(Decimal("0.0001"))
    db.flush()
    from app.donor_reports.service import rerate_grant

    rerate_grant(db, db.get(Grant, tranche.grant_id), {tranche.number})


def _recognize_on_receipt(db: Session, organization_id: uuid.UUID, tranche: GrantTranche, doc: Document,
                          user_id: uuid.UUID | None) -> None:
    """Politica „recunoaștere la semnare”: încasarea stinge creanța (Dt 242 — Kt 234). Tranșa încă nerecunoscută
    se recunoaște la data încasării, cu suma în lei din extras (Dt 234 — Kt 425 / 537), ca creanța să nu rămână
    în minus."""
    from app.grants.advanced_router import _recognition_document, _recognition_number, _term
    from app.posting.engine import post_document
    from app.posting.models import AccountingPolicy
    from app.posting.rules import OperationInput, build_lines, policy_in_force

    policy: AccountingPolicy | None = policy_in_force(db, organization_id, doc.doc_date)
    if policy is None or policy.grant_recognition != "on_signing" or not doc.total_amount:
        return
    grant = db.get(Grant, tranche.grant_id)
    amount = Decimal(doc.total_amount)
    if doc.currency and doc.currency != "MDL":  # încasarea pe contul în valută: creanța e în lei, la cursul încasării
        order = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc.id))
        if order is None or not order.exchange_rate:
            return
        amount = (amount * Decimal(order.exchange_rate)).quantize(Decimal("0.01"))
    rec = _recognition_document(db, organization_id, grant, tranche)
    if rec is not None and rec.is_posted:
        return
    if rec is None:
        rec = Document(organization_id=organization_id, type=DocumentType.other, doc_number=_recognition_number(tranche, grant),
                       doc_date=doc.doc_date, total_amount=amount, currency="MDL", uploaded_by=user_id)  # fmt: skip
        db.add(rec)
        db.flush()
    generated = build_lines(db, organization_id=organization_id, document_type="grant_income", doc_date=doc.doc_date,
                            operations=[OperationInput(operation="recognition", amount=amount,
                                                       attributes={"term": _term(grant, doc.doc_date)}, grant_id=grant.id,
                                                       description=f"Recunoaștere tranșa {tranche.number} {grant.code} (la încasare)")])  # fmt: skip
    post_document(db, organization_id=organization_id, document_id=rec.id, lines=[g.line for g in generated], user_id=user_id,
                  rule_refs=[f"{g.rule.id} ({g.rule.source_ref})" for g in generated])  # fmt: skip


def _matching_tranche(db: Session, organization_id: uuid.UUID, doc: Document, order: PaymentOrder,
                      tranches: list[GrantTranche]) -> GrantTranche | None:
    """Tranșa cu suma încasării (exact în aceeași valută; în lei la cursul zilei, cu abatere de cel mult 3%, fiindcă
    banca și finanțatorul convertesc la cursul lor). Dacă niciuna nu se potrivește ca sumă (ex. cofinanțarea primăriei
    pe același proiect), încasarea nu ocupă tranșa altui finanțator; fără sumă de comparat rămâne prima tranșă."""
    if not tranches:
        return None
    amount = Decimal(doc.total_amount or 0)
    best, best_gap = None, None
    comparable = False
    for t in tranches:
        if not t.amount:
            continue
        if (t.currency or "MDL") == (doc.currency or "MDL"):
            got = amount
        else:
            rate = order.exchange_rate if doc.currency and doc.currency != "MDL" else None
            if rate is None and (doc.currency or "MDL") == "MDL":
                from app.bank.rates import rate_on

                r = rate_on(db, organization_id, t.currency, doc.doc_date)
                rate = Decimal(1) / r.rate if r is not None and r.rate else None
            if rate is None:
                continue
            got = amount * rate
        comparable = True
        gap = abs(got - Decimal(t.amount)) / Decimal(t.amount)
        if gap <= Decimal("0.03") and (best_gap is None or gap < best_gap):
            best, best_gap = t, gap
    if best is not None or comparable:
        return best
    return tranches[0]


def auto_receive(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID, user_id: uuid.UUID | None = None) -> dict | None:
    """Încasarea înregistrată pe un singur grant → prima lui tranșă neprimită. Nimic dacă e deja legată, dacă grantul
    nu are tranșe deschise sau dacă tranșa are deja „Intrare de finanțare”."""
    doc = db.get(Document, document_id)
    order = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == document_id))
    if doc is None or order is None or order.direction != PaymentDirection.incoming or not doc.is_posted:
        return None
    if db.scalar(select(exists().where(GrantTranche.received_document_id == doc.id))):
        return None
    grants = set(db.scalars(select(EntryLine.grant_id).where(EntryLine.document_id == doc.id, EntryLine.grant_id.is_not(None))))
    if len(grants) != 1:
        return None
    open_tranches = list(db.scalars(
        select(GrantTranche)
        .where(GrantTranche.grant_id == grants.pop(), GrantTranche.status.in_(OPEN), GrantTranche.received_document_id.is_(None))
        .order_by(GrantTranche.number)
        .with_for_update()
    ))  # fmt: skip
    tranche = _matching_tranche(db, organization_id, doc, order, open_tranches)
    if tranche is None or funding_receipt_twin(db, organization_id, tranche) is not None:
        return None
    was = tranche.status
    link_receipt(db, tranche, doc)
    if was == "planned":
        _recognize_on_receipt(db, organization_id, tranche, doc, user_id)
    from app.audit.service import write_audit

    write_audit(db, action="update", entity="grant_tranches", entity_id=tranche.id, organization_id=organization_id,
                user_id=user_id,
                new_values={"status": "received", "document_id": str(doc.id), "auto": True})  # fmt: skip
    return {"tranche": tranche.number, "grant_id": str(tranche.grant_id), "rate": str(tranche.exchange_rate or "")}


def rates_from_report(db: Session, grant: Grant, rows: list) -> list[int]:
    """Cursul fiecărui transfer din rapoartele depuse (cel mai des întâlnit pe rândurile lui) → tranșa fără curs."""
    if (grant.currency or "MDL").upper() == "MDL":
        return []
    seen: dict[int, Counter] = {}
    for r in rows:
        if r.tranche_no and r.rate:
            seen.setdefault(r.tranche_no, Counter())[Decimal(r.rate)] += 1
    done = []
    for t in db.scalars(select(GrantTranche).where(GrantTranche.grant_id == grant.id).order_by(GrantTranche.number)):
        if t.exchange_rate or t.number not in seen:
            continue
        t.exchange_rate = seen[t.number].most_common(1)[0][0]
        t.amount_mdl = (Decimal(t.amount) * t.exchange_rate).quantize(Decimal("0.01"))
        done.append(t.number)
    db.flush()
    return done
