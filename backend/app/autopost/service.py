"""Înregistrarea automată a rândurilor de factură după regulile contrapartidei, cu motivul fiecărei decizii.

- regula contrapartidei (opțional cu un cuvânt din descriere) → contul, sigur (high);
- fără regulă: contul de la ultima factură a aceleiași contrapartide → probabil (medium), merge la verificare;
- fără regulă și fără istoric → contul rămâne gol și rândul merge la verificare (low);
- o parte din deciziile sigure (≈10%) merg și ele la verificare, prin sondaj;
- corectura contabilului reface rândul (anulează și reînregistrează factura dacă era înregistrată), rămâne în istoric
  și devine regulă pentru contrapartidă.
Funcțiile nu fac commit.
"""

import uuid
import zlib
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.autopost.models import PostingDecision, PostingRule
from app.catalogs.models import Account, Counterparty
from app.documents.models import Document, Invoice, InvoiceLine
from app.posting.engine import PostingError

SAMPLE_EVERY = 10


def _acc(db: Session, account_id) -> str:
    if not account_id:
        return "—"
    a = db.get(Account, account_id)
    return f"{a.code} {a.name}" if a else "—"


def _user(db: Session, user_id) -> str:
    u = db.get(User, user_id) if user_id else None
    return u.full_name if u else "aplicația"


def _sampled(doc_id: uuid.UUID, position: int) -> bool:
    return zlib.crc32(f"{doc_id}:{position}".encode()) % SAMPLE_EVERY == 0


def match_rule(db: Session, org: uuid.UUID, counterparty_id, description: str | None) -> PostingRule | None:
    if not counterparty_id:
        return None
    rules = db.scalars(
        select(PostingRule)
        .where(PostingRule.organization_id == org, PostingRule.counterparty_id == counterparty_id,
               PostingRule.is_active.is_(True))
        .order_by(PostingRule.created_at.desc())
    ).all()  # fmt: skip
    text = (description or "").lower()
    for r in rules:
        if r.keyword and r.keyword.lower() in text:
            return r
    return next((r for r in rules if not r.keyword), None)


def _history(db: Session, org: uuid.UUID, counterparty_id, exclude_doc: uuid.UUID):
    if not counterparty_id:
        return None
    return db.execute(
        select(InvoiceLine, Document)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .join(Document, Document.id == Invoice.document_id)
        .where(Document.organization_id == org, Document.counterparty_id == counterparty_id, Document.id != exclude_doc,
               Document.deletion_mark.is_not(True), InvoiceLine.account_id.is_not(None))
        .order_by(Document.doc_date.desc().nulls_last(), Document.created_at.desc())
        .limit(1)
    ).first()  # fmt: skip


def _decision(db: Session, org, doc, position, *, actor, account_id, reason, confidence, rule=None, user_id=None,
              previous=None, review=False) -> PostingDecision:  # fmt: skip
    sampled = actor == "auto" and confidence == "high" and _sampled(doc.id, position)
    d = PostingDecision(
        organization_id=org, document_id=doc.id, line_position=position, actor=actor, account_id=account_id,
        previous_account_id=previous, rule_id=rule.id if rule else None, confidence=confidence, reason=reason,
        needs_review=review or sampled, sampled=sampled, created_by=user_id, created_at=datetime.now(),
    )  # fmt: skip
    if actor == "user":
        d.reviewed_by, d.reviewed_at = user_id, datetime.now()
    db.add(d)
    return d


def fits_kind(db: Session, account_id, kind) -> bool:
    """Contul se potrivește cu felul rândului: bunurile pe 123 / 213 / 211 / 217, serviciile pe cheltuieli (clasele 7-8)
    — regula sau factura veche a furnizorului nu pune un laptop pe contul chiriei."""
    acc = db.get(Account, account_id) if account_id else None
    if acc is None:
        return False
    value = getattr(kind, "value", kind)
    root = acc.code.split(".")[0]
    if value == "service":
        return root[:1] in ("6", "7", "8") or root in ("226", "261")
    want = {"fixed_asset": ("12",), "low_value_item": ("213",), "material": ("211", "212", "214", "215"), "goods": ("217", "216")}
    return any(root.startswith(p) for p in want.get(value, ()))


def apply_rules(db: Session, org: uuid.UUID, document_id: uuid.UUID, user_id=None) -> list[PostingDecision]:
    """Completează contul rândurilor fără cont și scrie motivul. Rândurile cu cont ales de om rămân neatinse."""
    doc = db.get(Document, document_id)
    invoice = db.scalar(select(Invoice).where(Invoice.document_id == document_id))
    if doc is None or invoice is None or doc.organization_id != org:
        raise PostingError("Factura nu a fost găsită")
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    who = cp.name if cp else "Contrapartida necunoscută"
    out = []
    for line in sorted(invoice.lines, key=lambda x: x.position):
        if line.account_id:
            continue
        rule = match_rule(db, org, doc.counterparty_id, line.description)
        if rule and not fits_kind(db, rule.account_id, line.line_kind):
            rule = None
        if rule:
            line.account_id = rule.account_id
            line.budget_line_id = line.budget_line_id or rule.budget_line_id
            line.cost_item_id = line.cost_item_id or rule.cost_item_id
            rule.hits = (rule.hits or 0) + 1
            rule.last_used_at = datetime.now()
            when = rule.created_at.strftime("%d.%m.%Y") if rule.created_at else ""
            kw = f" (rândurile cu „{rule.keyword}”)" if rule.keyword else ""
            reason = (f"{who}{kw} se înregistrează pe {_acc(db, rule.account_id)}, după regula din {when} "
                      f"stabilită de {_user(db, rule.created_by)}.")  # fmt: skip
            out.append(_decision(db, org, doc, line.position, actor="auto", account_id=rule.account_id, reason=reason,
                                 confidence="high", rule=rule, user_id=user_id))  # fmt: skip
            continue
        hist = _history(db, org, doc.counterparty_id, doc.id)
        if hist and not fits_kind(db, hist[0].account_id, line.line_kind):
            hist = None
        if hist:
            prev_line, prev_doc = hist
            line.account_id = prev_line.account_id
            line.budget_line_id = line.budget_line_id or prev_line.budget_line_id
            line.cost_item_id = line.cost_item_id or prev_line.cost_item_id
            when = prev_doc.doc_date.strftime("%d.%m.%Y") if prev_doc.doc_date else ""
            reason = (f"Ca la factura anterioară de la {who} (nr. {prev_doc.doc_number or '—'} din {when}): "
                      f"{_acc(db, prev_line.account_id)}. Nu există încă o regulă; verificați.")  # fmt: skip
            out.append(_decision(db, org, doc, line.position, actor="auto", account_id=prev_line.account_id,
                                 reason=reason, confidence="medium", user_id=user_id, review=True))  # fmt: skip
            continue
        if line.line_kind.value != "service":
            continue  # bunurile se înregistrează pe contul felului lor (123 / 213 / 211 / 217), fără regulă
        reason = f"{who}: nicio regulă și nicio factură anterioară. Alegeți contul; corectura devine regulă."
        out.append(_decision(db, org, doc, line.position, actor="auto", account_id=None, reason=reason,
                             confidence="low", user_id=user_id, review=True))  # fmt: skip
    db.flush()
    return out


def _latest(db: Session, org, doc_id, position) -> PostingDecision | None:
    return db.scalar(
        select(PostingDecision)
        .where(PostingDecision.organization_id == org, PostingDecision.document_id == doc_id,
               PostingDecision.line_position == position)
        .order_by(PostingDecision.created_at.desc(), PostingDecision.id.desc())
        .limit(1)
    )  # fmt: skip


def learn_rule(db: Session, org, doc: Document, line: InvoiceLine, user_id, keyword: str | None = None,
               note: str | None = None) -> PostingRule | None:  # fmt: skip
    if not doc.counterparty_id or not line.account_id:
        return None
    kw = (keyword or "").strip() or None
    rule = db.scalar(select(PostingRule).where(
        PostingRule.organization_id == org, PostingRule.counterparty_id == doc.counterparty_id,
        PostingRule.is_active.is_(True),
        PostingRule.keyword.is_(None) if kw is None else func.lower(PostingRule.keyword) == kw.lower()))  # fmt: skip
    if rule is not None:
        if rule.account_id == line.account_id:
            return rule
        rule.is_active = False  # regula veche rămâne în istoric, inactivă
    rule = PostingRule(organization_id=org, counterparty_id=doc.counterparty_id, keyword=kw, account_id=line.account_id,
                       budget_line_id=line.budget_line_id, cost_item_id=line.cost_item_id, note=note,
                       source_document_id=doc.id, created_by=user_id, created_at=datetime.now())  # fmt: skip
    db.add(rule)
    db.flush()
    return rule


def correct_line(db: Session, org, document_id, position: int, account_id, user_id, *, make_rule: bool = True,
                 keyword: str | None = None, note: str | None = None) -> PostingDecision:  # fmt: skip
    """Corectura contabilului: schimbă contul rândului (reînregistrează factura dacă era înregistrată)."""
    from app.documents.posting import post_invoice
    from app.posting.engine import unpost_document

    doc = db.get(Document, document_id)
    invoice = db.scalar(select(Invoice).where(Invoice.document_id == document_id))
    if doc is None or invoice is None or doc.organization_id != org:
        raise PostingError("Factura nu a fost găsită")
    acc = db.get(Account, account_id)
    if acc is None or acc.organization_id != org:
        raise PostingError("Contul nu aparține organizației")
    line = next((x for x in invoice.lines if x.position == position), None)
    if line is None:
        raise PostingError("Rândul nu există")
    was_posted = bool(doc.is_posted)
    if was_posted:
        unpost_document(db, organization_id=org, document_id=doc.id, user_id=user_id)
    previous = line.account_id
    line.account_id = acc.id
    db.flush()
    if was_posted:
        post_invoice(db, org, doc.id, user_id)
    prev = _latest(db, org, doc.id, position)
    if prev is not None and prev.needs_review and prev.reviewed_at is None:
        prev.reviewed_by, prev.reviewed_at = user_id, datetime.now()
    rule = learn_rule(db, org, doc, line, user_id, keyword, note) if make_rule else None
    text = f"Corectat de {_user(db, user_id)}: {_acc(db, previous)} → {_acc(db, acc.id)}"
    text += f" („{note}”)." if note else "."
    if rule:
        text += " Devine regulă pentru contrapartidă."
    d = _decision(db, org, doc, position, actor="user", account_id=acc.id, previous=previous, reason=text,
                  confidence="high", rule=rule, user_id=user_id)  # fmt: skip
    db.flush()
    return d


def record_manual_edit(db: Session, org, doc: Document, before: dict[int, uuid.UUID | None], user_id) -> None:
    """La salvarea facturii: contul schimbat de om pe un rând decis de aplicație = corectură → regulă."""
    invoice = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    if invoice is None:
        return
    for line in invoice.lines:
        old = before.get(line.position)
        if not line.account_id or line.account_id == old:
            continue
        prev = _latest(db, org, doc.id, line.position)
        if prev is None or prev.actor != "auto":
            continue
        if prev.needs_review and prev.reviewed_at is None:
            prev.reviewed_by, prev.reviewed_at = user_id, datetime.now()
        rule = learn_rule(db, org, doc, line, user_id)
        _decision(db, org, doc, line.position, actor="user", account_id=line.account_id, previous=old,
                  reason=f"Corectat de {_user(db, user_id)}: {_acc(db, old)} → {_acc(db, line.account_id)}. "
                         "Devine regulă pentru contrapartidă.",
                  confidence="high", rule=rule, user_id=user_id)  # fmt: skip
    db.flush()


def confirm(db: Session, org, decision_id, user_id) -> PostingDecision:
    d = db.get(PostingDecision, decision_id)
    if d is None or d.organization_id != org:
        raise PostingError("Decizia nu a fost găsită")
    d.reviewed_by, d.reviewed_at = user_id, datetime.now()
    db.flush()
    return d


@dataclass
class DecisionView:
    id: uuid.UUID
    document_id: uuid.UUID
    line_position: int | None
    actor: str
    who: str
    account: str
    previous_account: str | None
    confidence: str
    reason: str
    needs_review: bool
    sampled: bool
    reviewed: bool
    created_at: datetime | None
    doc_number: str | None = None
    doc_date: str | None = None
    counterparty: str | None = None
    description: str | None = None
    amount: str | None = None


def view(db: Session, d: PostingDecision, with_doc: bool = False) -> DecisionView:
    v = DecisionView(
        id=d.id, document_id=d.document_id, line_position=d.line_position, actor=d.actor,
        who="aplicația" if d.actor == "auto" else _user(db, d.created_by), account=_acc(db, d.account_id),
        previous_account=_acc(db, d.previous_account_id) if d.previous_account_id else None, confidence=d.confidence,
        reason=d.reason, needs_review=d.needs_review, sampled=d.sampled, reviewed=d.reviewed_at is not None,
        created_at=d.created_at,
    )  # fmt: skip
    if with_doc:
        doc = db.get(Document, d.document_id)
        if doc:
            cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
            v.doc_number, v.counterparty = doc.doc_number, cp.name if cp else None
            v.doc_date = doc.doc_date.isoformat() if doc.doc_date else None
            inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
            line = next((x for x in inv.lines if x.position == d.line_position), None) if inv else None
            if line:
                v.description, v.amount = line.description, str(line.amount)
    return v


def history(db: Session, org, document_id) -> list[DecisionView]:
    rows = db.scalars(select(PostingDecision).where(PostingDecision.organization_id == org,
                                                    PostingDecision.document_id == document_id)
                      .order_by(PostingDecision.created_at, PostingDecision.id)).all()  # fmt: skip
    return [view(db, d) for d in rows]


def review_queue(db: Session, org, limit: int = 200) -> list[DecisionView]:
    rows = db.scalars(select(PostingDecision).where(PostingDecision.organization_id == org,
                                                    PostingDecision.needs_review.is_(True),
                                                    PostingDecision.reviewed_at.is_(None))
                      .order_by(PostingDecision.created_at.desc()).limit(limit)).all()  # fmt: skip
    out = []
    for d in rows:
        latest = _latest(db, org, d.document_id, d.line_position)
        if latest is not None and latest.id != d.id:
            continue  # o decizie mai nouă a înlocuit-o
        out.append(view(db, d, with_doc=True))
    return out
