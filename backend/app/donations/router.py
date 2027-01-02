"""„Donație” — documentul simplu pentru donațiile mici: listă, creare, Dt/Kt, înregistrare, folosire, ștergere."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account, Counterparty
from app.core.db import get_db
from app.core.enums import DocumentType
from app.documents.models import Document
from app.donations import service
from app.donations.models import Donation, DonationUse
from app.grants.models import BudgetLine, Grant
from app.payroll.models import Person
from app.posting.engine import PostingError, unpost_document
from app.posting.models import EntryLine
from app.posting.router import http_error
from app.treasury.models import TreasuryDoc

router = APIRouter(prefix="/organizations/{organization_id}/donations", tags=["donații"])


class NewGrantIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    code: str | None = Field(default=None, max_length=30)
    end_date: date | None = None


class DonationIn(BaseModel):
    kind: str = Field(pattern="^(money|goods|voucher|services)$")
    purpose: str = Field(pattern="^(targeted|general)$")
    doc_number: str | None = Field(default=None, max_length=40)
    doc_date: date
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    description: str | None = Field(default=None, max_length=300)
    donor_counterparty_id: uuid.UUID | None = None
    donor_person_id: uuid.UUID | None = None
    donor_name: str | None = Field(default=None, max_length=200)
    grant_id: uuid.UUID | None = None
    new_grant: NewGrantIn | None = None  # cu destinație, fără proiect potrivit: se creează unul mic
    budget_line_id: uuid.UUID | None = None
    debit_account_id: uuid.UUID | None = None  # bunuri / voucher / servicii: contul ales
    # bani: încasarea există deja (din extras) — se leagă; altfel se creează cu contul bancar sau în numerar
    receipt_document_id: uuid.UUID | None = None
    bank_account_id: uuid.UUID | None = None
    post: bool = False


class UseIn(BaseModel):
    use_date: date
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    expense_account_id: uuid.UUID
    budget_line_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=300)
    doc_number: str | None = Field(default=None, max_length=40)


class UseOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    use_date: date
    amount: Decimal
    expense_account: str
    budget_line_id: uuid.UUID | None
    description: str | None
    is_posted: bool | None


class EntryOut(BaseModel):
    entry_date: date
    debit_account: str
    credit_account: str
    amount: Decimal
    description: str | None = None


class DonationOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    kind: str
    kind_label: str
    purpose: str
    doc_number: str | None
    doc_date: date | None
    amount: Decimal
    description: str | None
    donor: str | None
    donor_counterparty_id: uuid.UUID | None
    donor_person_id: uuid.UUID | None
    grant_id: uuid.UUID | None
    grant_label: str | None
    budget_line_id: uuid.UUID | None
    debit_account: str | None
    credit_account: str | None
    is_posted: bool | None
    used: Decimal
    remaining: Decimal | None  # bunuri / voucher: cât a rămas de folosit
    uses: list[UseOut] = []
    entries: list[EntryOut] = []


class AccountOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class MetaOut(BaseModel):
    kinds: dict[str, str]
    purposes: dict[str, str]
    debit_accounts: dict[str, list[AccountOut]]  # cheia: kind:purpose
    use_accounts: dict[str, list[AccountOut]]  # cheia: purpose
    credit_accounts: dict[str, AccountOut | None]
    note: str


def _acc(a: Account | None) -> AccountOut | None:
    return AccountOut(id=a.id, code=a.code, name=a.name) if a else None


def _codes(db: Session, ids) -> dict:
    ids = {i for i in ids if i}
    return dict(db.execute(select(Account.id, Account.code).where(Account.id.in_(ids))).all()) if ids else {}


def _entries(db: Session, org: uuid.UUID, document_id: uuid.UUID) -> list[EntryOut]:
    rows = list(db.scalars(select(EntryLine).where(EntryLine.organization_id == org, EntryLine.document_id == document_id)
                           .order_by(EntryLine.line_no)))  # fmt: skip
    code = _codes(db, {r.debit_account_id for r in rows} | {r.credit_account_id for r in rows})
    return [EntryOut(entry_date=r.entry_date, debit_account=code.get(r.debit_account_id, ""), credit_account=code.get(r.credit_account_id, ""),
                     amount=r.amount, description=r.description) for r in rows]  # fmt: skip


def _out(db: Session, d: Donation, full: bool = False) -> DonationOut:
    doc = db.get(Document, d.document_id)
    donor = d.donor_name
    if d.donor_counterparty_id:
        donor = db.scalar(select(Counterparty.name).where(Counterparty.id == d.donor_counterparty_id)) or donor
    elif d.donor_person_id:
        donor = db.scalar(select(Person.full_name).where(Person.id == d.donor_person_id)) or donor
    grant = db.get(Grant, d.grant_id) if d.grant_id else None
    code = _codes(db, {d.debit_account_id, d.credit_account_id})
    uses = list(db.scalars(select(DonationUse).where(DonationUse.donation_id == d.id).order_by(DonationUse.use_date)))
    used = sum((u.amount for u in uses), Decimal(0))
    ucode = _codes(db, {u.expense_account_id for u in uses})
    udocs = {x.id: x for x in db.scalars(select(Document).where(Document.id.in_([u.document_id for u in uses])))} if uses else {}
    return DonationOut(
        id=d.id, document_id=d.document_id, kind=d.kind, kind_label=service.KINDS[d.kind], purpose=d.purpose,
        doc_number=doc.doc_number if doc else None, doc_date=doc.doc_date if doc else None, amount=d.amount,
        description=d.description, donor=donor, donor_counterparty_id=d.donor_counterparty_id, donor_person_id=d.donor_person_id,
        grant_id=d.grant_id, grant_label=f"{grant.code} — {grant.title}" if grant else None, budget_line_id=d.budget_line_id,
        debit_account=code.get(d.debit_account_id), credit_account=code.get(d.credit_account_id),
        is_posted=doc.is_posted if doc else None, used=used,
        remaining=d.amount - used if d.kind in ("goods", "voucher") else None,
        uses=[UseOut(id=u.id, document_id=u.document_id, use_date=u.use_date, amount=u.amount, expense_account=ucode.get(u.expense_account_id, ""),
                     budget_line_id=u.budget_line_id, description=u.description,
                     is_posted=udocs[u.document_id].is_posted if u.document_id in udocs else None) for u in uses],
        entries=_entries(db, d.organization_id, d.document_id) if full else [],
    )  # fmt: skip


def _bad(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, msg)


def _get(db: Session, ctx: OrgContext, donation_id: uuid.UUID) -> Donation:
    d = db.scalar(select(Donation).where(Donation.id == donation_id, Donation.organization_id == ctx.organization_id))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Donația nu a fost găsită")
    return d


def _owned(db: Session, model, org: uuid.UUID, value, label: str):
    if value is None:
        return None
    obj = db.get(model, value)
    if obj is None or getattr(obj, "organization_id", org) != org:
        raise _bad(f"{label} nu aparține organizației")
    return obj


def _next_number(db: Session, org: uuid.UUID, on: date) -> str:
    n = db.scalar(select(func.count()).select_from(Donation).where(Donation.organization_id == org)) or 0
    while True:
        n += 1
        number = f"DON-{on.year}-{n:05d}"
        if db.scalar(select(Document.id).where(Document.organization_id == org, Document.doc_number == number)) is None:
            return number


@router.get("/meta", response_model=MetaOut)
def meta(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> MetaOut:
    org = ctx.organization_id
    debit = {f"{k}:{p}": [_acc(a) for a in service.debit_choices(db, org, k, p)] for k in service.KINDS if k != "money" for p in service.PURPOSES}

    def credit(p):
        try:
            return _acc(service.credit_account(db, org, p, None))
        except PostingError:
            return None

    return MetaOut(
        kinds=service.KINDS, purposes=service.PURPOSES, debit_accounts=debit,
        use_accounts={p: [_acc(a) for a in service.use_choices(db, org, p)] for p in service.PURPOSES},
        credit_accounts={p: credit(p) for p in service.PURPOSES},
        note="Bunurile se trec la valoarea justă din actul de primire (Ordinul MF nr. 188/2014). Banii primiți pe cont "
             "se înregistrează o singură dată: legați încasarea din extras sau lăsați programul să o creeze.",
    )  # fmt: skip


@router.get("", response_model=list[DonationOut])
def list_donations(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[DonationOut]:
    rows = db.scalars(
        select(Donation).join(Document, Document.id == Donation.document_id)
        .where(Donation.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True))
        .order_by(Document.doc_date.desc(), Donation.created_at.desc()).limit(500)
    )  # fmt: skip
    return [_out(db, d) for d in rows]


@router.get("/{donation_id}", response_model=DonationOut)
def get_donation(donation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DonationOut:
    return _out(db, _get(db, ctx, donation_id), full=True)


def _money_receipt(db: Session, ctx: OrgContext, body: DonationIn, d: Donation, credit: Account) -> Document:
    """Banii: încasarea existentă (legată) sau una nouă cu operațiunea „Donații” (Dt bancă / casă — Kt 537 / 617)."""
    from app.treasury.router import DocIn, _apply

    if body.receipt_document_id:
        doc = db.scalar(select(Document).where(Document.id == body.receipt_document_id, Document.organization_id == ctx.organization_id))
        td = db.scalar(select(TreasuryDoc).where(TreasuryDoc.document_id == body.receipt_document_id)) if doc else None
        if td is None or td.kind not in ("bank_receipt", "cash_receipt"):
            raise _bad("Alegeți o încasare din bancă sau din casă")
        if db.scalar(select(Donation.id).where(Donation.document_id == doc.id)) is not None:
            raise _bad("Încasarea e legată deja de altă donație")
        if doc.is_posted and td.operation != "donation":
            raise _bad("Încasarea e înregistrată cu altă operațiune; anulați-o și alegeți „Donații / sponsorizări”")
        if not doc.is_posted:
            td.operation, td.account_id = "donation", credit.id
            td.grant_id = d.grant_id if d.purpose == "targeted" else td.grant_id
        d.amount = doc.total_amount or body.amount
        if doc.counterparty_id and not d.donor_counterparty_id:
            d.donor_counterparty_id = doc.counterparty_id
        return doc
    kind = "bank_receipt" if body.bank_account_id else "cash_receipt"
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id)
    td = TreasuryDoc(kind=kind, organization_id=ctx.organization_id)
    payee = None
    if body.donor_person_id:
        payee = db.scalar(select(Person.full_name).where(Person.id == body.donor_person_id))
    _apply(db, ctx, doc, td, DocIn(
        kind=kind, operation="donation", doc_number=body.doc_number, doc_date=body.doc_date, amount=body.amount,
        bank_account_id=body.bank_account_id, counterparty_id=body.donor_counterparty_id, account_id=credit.id,
        grant_id=d.grant_id if d.purpose == "targeted" else None, purpose=(body.description or "Donație")[:210],
        payee_name=payee or body.donor_name,
    ), existing=False)  # fmt: skip
    db.add(doc)
    db.flush()
    td.document_id = doc.id
    db.add(td)
    db.flush()
    return doc


def _post(db: Session, ctx: OrgContext, d: Donation) -> None:
    doc = db.get(Document, d.document_id)
    td = db.scalar(select(TreasuryDoc).where(TreasuryDoc.document_id == doc.id))
    if td is not None:
        from app.treasury.service import post_treasury

        post_treasury(db, ctx.organization_id, doc, td, ctx.user.id)
    else:
        service.post_rows(db, ctx.organization_id, doc, service.receipt_rows(db, d, doc), ctx.user.id)


@router.post("", response_model=DonationOut, status_code=status.HTTP_201_CREATED)
def create_donation(body: DonationIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DonationOut:
    ctx.require(POSTING_ROLES)
    org = ctx.organization_id
    _owned(db, Counterparty, org, body.donor_counterparty_id, "Donatorul")
    _owned(db, Person, org, body.donor_person_id, "Persoana")
    if not (body.donor_counterparty_id or body.donor_person_id or (body.donor_name or "").strip()):
        raise _bad("Indicați donatorul (contrapartida, persoana sau numele)")
    grant = _owned(db, Grant, org, body.grant_id, "Proiectul")
    line = db.get(BudgetLine, body.budget_line_id) if body.budget_line_id else None
    if body.budget_line_id and (line is None or db.get(Grant, line.grant_id).organization_id != org):
        raise _bad("Linia de buget nu aparține organizației")
    try:
        if body.purpose == "targeted":
            if grant is None and line is not None:
                grant = db.get(Grant, line.grant_id)
            if grant is None:
                if body.new_grant is None:
                    raise _bad("Donația cu destinație: alegeți proiectul sau creați unul nou")
                income_kind = {"money": "cash", "services": "services"}.get(body.kind, "non_cash")
                grant, line = service.create_grant(db, org, body.new_grant.title.strip(), (body.new_grant.code or "").strip() or None,
                                                   body.doc_date, body.amount, body.new_grant.end_date, income_kind)  # fmt: skip
            if line is not None and line.grant_id != grant.id:
                raise _bad("Linia de buget nu aparține proiectului ales")
        else:
            grant, line = None, None
        credit = service.credit_account(db, org, body.purpose, grant)
        debit = None
        if body.kind != "money":
            allowed = {a.id for a in service.debit_choices(db, org, body.kind, body.purpose)}
            if body.debit_account_id is None or body.debit_account_id not in allowed:
                raise _bad("Alegeți contul din listă (unde intră donația)")
            debit = body.debit_account_id
            if body.kind == "services" and body.purpose == "targeted" and line is None:
                raise _bad("Serviciile cu destinație se trec pe o linie de buget a proiectului")
    except PostingError as exc:
        raise http_error(exc) from None
    d = Donation(
        organization_id=org, kind=body.kind, purpose=body.purpose, donor_counterparty_id=body.donor_counterparty_id,
        donor_person_id=body.donor_person_id, donor_name=(body.donor_name or "").strip() or None,
        grant_id=grant.id if grant else None, budget_line_id=line.id if line else None,
        debit_account_id=debit, credit_account_id=credit.id, amount=body.amount, description=body.description,
    )  # fmt: skip
    if body.kind == "money":
        doc = _money_receipt(db, ctx, body, d, credit)
    else:
        doc = Document(
            organization_id=org, type=DocumentType.act, uploaded_by=ctx.user.id,
            doc_number=(body.doc_number or "").strip() or _next_number(db, org, body.doc_date), doc_date=body.doc_date,
            total_amount=body.amount, currency="MDL", counterparty_id=body.donor_counterparty_id,
        )  # fmt: skip
        db.add(doc)
        db.flush()
    d.document_id = doc.id
    db.add(d)
    db.flush()
    write_audit(db, action="create", entity="donations", entity_id=d.id, organization_id=org, user_id=ctx.user.id,
                new_values={"kind": d.kind, "purpose": d.purpose, "amount": str(d.amount)})  # fmt: skip
    if body.post and not doc.is_posted:
        try:
            _post(db, ctx, d)
        except PostingError as exc:
            db.rollback()
            raise http_error(exc) from None
    db.commit()
    return _out(db, d, full=True)


@router.get("/{donation_id}/preview", response_model=list[EntryOut])
def preview(donation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[EntryOut]:
    d = _get(db, ctx, donation_id)
    doc = db.get(Document, d.document_id)
    td = db.scalar(select(TreasuryDoc).where(TreasuryDoc.document_id == doc.id))
    try:
        if td is not None:
            from app.treasury.service import build_rows

            lines = [r.line for r in build_rows(db, ctx.organization_id, doc, td)]
        else:
            lines = [r.line for r in service.receipt_rows(db, d, doc)]
        from app.catalogs.subaccounts import resolve_lines

        resolve_lines(db, ctx.organization_id, lines)
    except PostingError as exc:
        raise http_error(exc) from None
    finally:
        db.rollback()
    code = _codes(db, {x.debit_account_id for x in lines} | {x.credit_account_id for x in lines})
    return [EntryOut(entry_date=x.entry_date or doc.doc_date, debit_account=code.get(x.debit_account_id, ""),
                     credit_account=code.get(x.credit_account_id, ""), amount=x.amount, description=x.description) for x in lines]  # fmt: skip


@router.post("/{donation_id}/post", response_model=DonationOut)
def post(donation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DonationOut:
    ctx.require(POSTING_ROLES)
    d = _get(db, ctx, donation_id)
    try:
        _post(db, ctx, d)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return _out(db, d, full=True)


@router.post("/{donation_id}/unpost", response_model=DonationOut)
def unpost(donation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DonationOut:
    ctx.require(POSTING_ROLES)
    d = _get(db, ctx, donation_id)
    if db.scalar(select(DonationUse.id).where(DonationUse.donation_id == d.id).limit(1)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Donația are folosiri înregistrate; ștergeți-le întâi")
    try:
        unpost_document(db, organization_id=ctx.organization_id, document_id=d.document_id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return _out(db, d, full=True)


@router.delete("/{donation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_donation(donation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    """Șterge donația neînregistrată; încasarea legată din bancă / casă rămâne (se dezleagă doar)."""
    ctx.require(POSTING_ROLES)
    d = _get(db, ctx, donation_id)
    doc = db.get(Document, d.document_id)
    if doc.is_posted and not db.scalar(select(TreasuryDoc.id).where(TreasuryDoc.document_id == doc.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Anulați întâi înregistrarea donației")
    if db.scalar(select(DonationUse.id).where(DonationUse.donation_id == d.id).limit(1)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Donația are folosiri; ștergeți-le întâi")
    is_treasury = db.scalar(select(TreasuryDoc.id).where(TreasuryDoc.document_id == doc.id)) is not None
    db.delete(d)
    db.flush()
    if not is_treasury:
        doc.deletion_mark = True
    write_audit(db, action="delete", entity="donations", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()


@router.post("/{donation_id}/uses", response_model=DonationOut, status_code=status.HTTP_201_CREATED)
def add_use(donation_id: uuid.UUID, body: UseIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DonationOut:
    """Folosirea bunurilor / voucherului donat (se înregistrează imediat)."""
    ctx.require(POSTING_ROLES)
    d = _get(db, ctx, donation_id)
    if d.kind not in ("goods", "voucher"):
        raise _bad("Se folosesc doar bunurile și voucherele (banii se cheltuie prin plăți, serviciile sunt deja cheltuială)")
    doc0 = db.get(Document, d.document_id)
    if not doc0.is_posted:
        raise _bad("Înregistrați întâi primirea donației")
    if body.amount > d.amount - service.used_amount(db, d.id):
        raise _bad(f"Suma depășește ce a rămas din donație ({d.amount - service.used_amount(db, d.id)} lei)")
    if body.expense_account_id not in {a.id for a in service.use_choices(db, ctx.organization_id, d.purpose)}:
        raise _bad("Alegeți contul de cheltuieli din listă")
    line = db.get(BudgetLine, body.budget_line_id) if body.budget_line_id else None
    if body.budget_line_id and (line is None or line.grant_id != d.grant_id):
        raise _bad("Linia de buget trebuie să fie a proiectului donației")
    if d.purpose == "targeted" and not (line or d.budget_line_id):
        raise _bad("Alegeți linia de buget a proiectului pe care se cheltuie")
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.act, uploaded_by=ctx.user.id, doc_date=body.use_date,
                   doc_number=(body.doc_number or "").strip() or f"{doc0.doc_number or 'DON'}-F", total_amount=body.amount, currency="MDL")  # fmt: skip
    db.add(doc)
    db.flush()
    u = DonationUse(organization_id=ctx.organization_id, donation_id=d.id, document_id=doc.id, use_date=body.use_date, amount=body.amount,
                    expense_account_id=body.expense_account_id, budget_line_id=body.budget_line_id, description=body.description)  # fmt: skip
    db.add(u)
    db.flush()
    try:
        service.post_rows(db, ctx.organization_id, doc, service.use_rows(db, d, u, doc), ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return _out(db, d, full=True)


@router.delete("/{donation_id}/uses/{use_id}", response_model=DonationOut)
def delete_use(donation_id: uuid.UUID, use_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> DonationOut:
    ctx.require(POSTING_ROLES)
    d = _get(db, ctx, donation_id)
    u = db.scalar(select(DonationUse).where(DonationUse.id == use_id, DonationUse.donation_id == d.id))
    if u is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Folosirea nu a fost găsită")
    try:
        unpost_document(db, organization_id=ctx.organization_id, document_id=u.document_id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    doc = db.get(Document, u.document_id)
    db.delete(u)
    db.flush()
    doc.deletion_mark = True
    db.commit()
    return _out(db, d, full=True)
