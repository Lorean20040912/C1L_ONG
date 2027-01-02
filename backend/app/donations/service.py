"""Donațiile simple ale ONG-ului (Ordinul MF nr. 188/2014, Indicațiile metodice pentru entitățile necomerciale).

- **cu destinație** (pentru un proiect / un scop anume): finanțare cu destinație specială — Kt 537 pe proiect; venitul
  (Dt 537 — Kt 616) se recunoaște pe măsura folosirii, la pasul „Recunoașterea veniturilor din mijloace cu destinație
  specială” al închiderii lunii (cheltuiala pe 716 a proiectului). Dacă nu există un proiect potrivit, se creează unul
  mic („donație”), cu o singură linie de buget.
- **fără destinație** (pentru activitatea statutară): venit direct — Kt 617 (subcontul lui din plan).

Felul donației dă contul debitor:
- bani — încasarea din bancă / casă cu operațiunea „Donații” (documentul de trezorerie existent, ca banii să nu se
  înregistreze de două ori);
- bunuri (marfă, materiale, obiecte de mică valoare) — Dt contul de stoc ales (211 / 213 / 217) la valoarea din act;
- voucher / certificat — Dt contul ales din lista scurtă (documente bănești 246, dacă e în plan, sau un cont de stoc);
- servicii primite gratuit — direct cheltuială: Dt 716 (cu destinație) sau contul ales 713 / 717 (fără destinație).

Folosirea bunurilor / voucherului: Dt cheltuieli (716 pe linia proiectului sau 713 / 717) — Kt contul bunului.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.catalogs.subaccounts import SubResolver
from app.core.enums import SubcontoType
from app.documents.models import Document
from app.donations.models import Donation, DonationUse
from app.grants.models import BudgetLine, Grant
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document

KINDS = {
    "money": "Bani (pe cont sau în numerar)",
    "goods": "Bunuri (marfă, materiale, obiecte)",
    "voucher": "Voucher / certificat cadou",
    "services": "Servicii primite gratuit",
}
PURPOSES = {
    "targeted": "Cu destinație — pentru un proiect sau un scop anume (se înregistrează pe 537, venit 616 la folosire)",
    "general": "Fără destinație — pentru activitatea organizației (venit direct pe 617)",
}
# conturile oferite la alegere (se arată doar cele din planul organizației, fără conturile sintetice)
DEBIT_CHOICES = {
    "goods": ("211", "213", "217"),
    "voucher": ("246", "211", "213", "217"),
    ("services", "general"): ("713", "717"),
    ("services", "targeted"): ("716",),
}
USE_CHOICES = {"targeted": ("716",), "general": ("713", "717")}
TARGETED_FUNDING = "donație"  # sursa de finanțare a proiectului creat pentru donație (mijloace cu destinație specială)


@dataclass
class Row:
    line: LineInput
    label: str


def _family(code: str):
    return or_(Account.code == code, Account.code.like(f"{code}.%"))


def leaf_accounts(db: Session, organization_id: uuid.UUID, prefixes: tuple[str, ...]) -> list[Account]:
    if not prefixes:
        return []
    rows = db.scalars(
        select(Account).where(Account.organization_id == organization_id, Account.is_group.is_not(True),
                              or_(*[_family(p) for p in prefixes])).order_by(Account.code)
    ).all()  # fmt: skip
    # fără conturile sintetice care au subconturi (se înregistrează pe subcont)
    codes = {a.code for a in rows}
    leaves = [a for a in rows if not any(c.startswith(a.code + ".") for c in codes)]
    rank = {p: i for i, p in enumerate(prefixes)}
    return sorted(leaves, key=lambda a: (min(rank[p] for p in prefixes if a.code == p or a.code.startswith(p + ".")), a.code))


def debit_choices(db: Session, organization_id: uuid.UUID, kind: str, purpose: str) -> list[Account]:
    prefixes = DEBIT_CHOICES.get(kind) or DEBIT_CHOICES.get((kind, purpose)) or ()
    return leaf_accounts(db, organization_id, prefixes)


def use_choices(db: Session, organization_id: uuid.UUID, purpose: str) -> list[Account]:
    return leaf_accounts(db, organization_id, USE_CHOICES.get(purpose, ()))


def _leaf_by_code(db: Session, organization_id: uuid.UUID, code: str) -> Account | None:
    acc = db.scalar(select(Account).where(Account.organization_id == organization_id, Account.code == code))
    if acc is not None and not acc.is_group:
        children = leaf_accounts(db, organization_id, (code,))
        if not any(c.code.startswith(code + ".") for c in children):
            return acc
    children = [c for c in leaf_accounts(db, organization_id, (code,)) if c.code != code]
    return children[0] if children else None


def credit_account(db: Session, organization_id: uuid.UUID, purpose: str, grant: Grant | None) -> Account:
    """Contul creditor: cu destinație — contul proiectului (537.x) sau subcontul 537 pe care se recunoaște apoi venitul
    (aceeași alegere ca la Dt 537 — Kt 616, ca soldul să se închidă); fără destinație — 617 (subcontul implicit)."""
    if purpose == "targeted":
        if grant is not None and grant.account_id:
            acc = db.get(Account, grant.account_id)
            if acc is not None and acc.code.startswith("537") and not acc.is_group:
                return acc
        code = SubResolver(db, organization_id).target("537", "616")
        acc = _leaf_by_code(db, organization_id, code) or _leaf_by_code(db, organization_id, "537")
        if acc is None:
            raise PostingError("Contul 537 lipsește din planul de conturi")
        return acc
    code = SubResolver(db, organization_id).target("617", "")
    acc = _leaf_by_code(db, organization_id, code) or _leaf_by_code(db, organization_id, "617")
    if acc is None:
        raise PostingError("Contul 617 lipsește din planul de conturi")
    return acc


def used_amount(db: Session, donation_id: uuid.UUID, exclude: uuid.UUID | None = None) -> Decimal:
    q = select(func.coalesce(func.sum(DonationUse.amount), 0)).where(DonationUse.donation_id == donation_id)
    if exclude is not None:
        q = q.where(DonationUse.id != exclude)
    return Decimal(db.scalar(q))


def create_grant(db: Session, organization_id: uuid.UUID, title: str, code: str | None, on: date, amount: Decimal,
                 end: date | None, income_kind: str) -> tuple[Grant, BudgetLine]:
    """Proiectul mic al donației cu destinație: o linie de buget, aceeași sumă."""
    if not code:
        n = db.scalar(select(func.count()).select_from(Grant).where(
            Grant.organization_id == organization_id, Grant.funding_type == TARGETED_FUNDING)) or 0  # fmt: skip
        while True:
            n += 1
            code = f"DON-{on.year}-{n:03d}"
            if db.scalar(select(Grant.id).where(Grant.organization_id == organization_id, Grant.code == code)) is None:
                break
    elif db.scalar(select(Grant.id).where(Grant.organization_id == organization_id, Grant.code == code)) is not None:
        raise PostingError(f"Proiectul cu codul {code} există deja; alegeți-l din listă")
    grant = Grant(
        organization_id=organization_id, code=code, title=title, funding_type=TARGETED_FUNDING, currency="MDL",
        total_amount=amount, start_date=on, end_date=end or date(on.year, 12, 31), accrue_funding_debt=False,
    )  # fmt: skip
    db.add(grant)
    db.flush()
    line = BudgetLine(grant_id=grant.id, code="1", name=title[:200], planned_amount=amount, income_kind=income_kind)
    db.add(line)
    db.flush()
    return grant, line


def _donor_analytics(d: Donation, side: str) -> list[AnalyticsInput]:
    if d.donor_counterparty_id:
        return [AnalyticsInput(side=side, subconto_type=SubcontoType.counterparty, ref_id=d.donor_counterparty_id)]
    if d.donor_person_id:
        return [AnalyticsInput(side=side, subconto_type=SubcontoType.person, ref_id=d.donor_person_id)]
    return []


def receipt_rows(db: Session, d: Donation, doc: Document) -> list[Row]:
    """Actul de primire (bunuri / voucher / servicii): Dt contul ales — Kt 537 / 617."""
    if d.kind == "money":
        raise PostingError("Donația în bani se înregistrează prin încasarea din bancă / casă")
    if d.debit_account_id is None or d.credit_account_id is None:
        raise PostingError("Alegeți contul în care intră donația")
    if d.amount is None or d.amount <= 0:
        raise PostingError("Valoarea donației trebuie să fie pozitivă")
    targeted = d.purpose == "targeted"
    if targeted and d.grant_id is None:
        raise PostingError("Donația cu destinație cere proiectul")
    label = f"Donație primită: {KINDS[d.kind].split(' (')[0].lower()}" + (f" — {d.description}" if d.description else "")
    line = LineInput(
        debit_account_id=d.debit_account_id, credit_account_id=d.credit_account_id, amount=d.amount, entry_date=doc.doc_date,
        grant_id=d.grant_id if targeted else None,
        budget_line_id=d.budget_line_id if targeted and d.kind == "services" else None,
        description=label[:300], analytics=_donor_analytics(d, "K"),
    )  # fmt: skip
    return [Row(line, label)]


def use_rows(db: Session, d: Donation, u: DonationUse, doc: Document) -> list[Row]:
    label = "Folosirea donației" + (f": {u.description}" if u.description else "")
    line = LineInput(
        debit_account_id=u.expense_account_id, credit_account_id=d.debit_account_id, amount=u.amount, entry_date=u.use_date,
        grant_id=d.grant_id if d.purpose == "targeted" else None,
        budget_line_id=(u.budget_line_id or d.budget_line_id) if d.purpose == "targeted" else None,
        description=label[:300],
    )  # fmt: skip
    return [Row(line, label)]


def post_rows(db: Session, organization_id: uuid.UUID, doc: Document, rows: list[Row], user_id) -> list:
    return post_document(db, organization_id=organization_id, document_id=doc.id, lines=[r.line for r in rows],
                         user_id=user_id, rule_refs=["donație (conturi alese de contabil, Ordinul MF 188/2014)"])
