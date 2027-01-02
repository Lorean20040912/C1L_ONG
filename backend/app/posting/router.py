import uuid
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.enums import DocumentType, SubcontoType, UserRole
from app.posting.engine import (
    AnalyticsInput,
    DocumentNotFound,
    LineInput,
    PostingError,
    post_document,
    unpost_document,
)
from app.catalogs.models import Account
from app.documents.models import Document
from app.posting.models import AccountingPeriod, EntryLine
from app.posting.rules import GeneratedLine, OperationInput, build_lines

router = APIRouter(prefix="/organizations/{organization_id}", tags=["înregistrări"])

PERIOD_CLOSE_ROLES = frozenset({UserRole.admin, UserRole.chief_accountant})


class AnalyticsIn(BaseModel):
    side: str = Field(pattern="^[DK]$")
    subconto_type: SubcontoType
    ref_id: uuid.UUID


class LineIn(BaseModel):
    debit_account_id: uuid.UUID
    credit_account_id: uuid.UUID
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    entry_date: date | None = None
    tax_amount: Decimal | None = Field(default=None, max_digits=15, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    currency_amount: Decimal | None = Field(default=None, max_digits=15, decimal_places=2)
    quantity: Decimal | None = Field(default=None, max_digits=15, decimal_places=3)
    department_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    budget_line_id: uuid.UUID | None = None
    cost_item_id: uuid.UUID | None = None
    activity_type: str | None = None
    activity_kind_id: uuid.UUID | None = None
    is_non_statutory: bool = False
    description: str | None = None
    analytics: list[AnalyticsIn] = []


class OperationIn(BaseModel):
    operation: str = Field(min_length=1)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    attributes: dict[str, str | int | bool] = {}
    entry_date: date | None = None
    grant_id: uuid.UUID | None = None
    budget_line_id: uuid.UUID | None = None
    cost_item_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    currency_amount: Decimal | None = Field(default=None, max_digits=15, decimal_places=2)
    quantity: Decimal | None = Field(default=None, max_digits=15, decimal_places=3)
    activity_type: str | None = None
    activity_kind_id: uuid.UUID | None = None
    description: str | None = None
    analytics: list[AnalyticsIn] = []


class PostRequest(BaseModel):
    """Fie operațiunile documentului (formulele vin din posting_rules), fie rândurile
    Dt/Kt scrise direct (operațiune contabilă manuală)."""

    document_type: str | None = Field(default=None, description="implicit: tipul documentului")
    operations: list[OperationIn] | None = Field(default=None, min_length=1)
    lines: list[LineIn] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def one_source(self) -> "PostRequest":
        if (self.operations is None) == (self.lines is None):
            raise ValueError("Se trimit fie operations, fie lines")
        return self


class PreviewRequest(BaseModel):
    document_type: str | None = None
    operations: list[OperationIn] = Field(min_length=1)


class PreviewLine(BaseModel):
    entry_date: date
    debit_account: str
    credit_account: str
    amount: Decimal
    grant_id: uuid.UUID | None
    budget_line_id: uuid.UUID | None
    activity_type: str | None
    rule_id: uuid.UUID | None = None
    source_ref: str
    debit_analytics: list[str] = []  # subconto Dt / Kt, ca în 1C
    credit_analytics: list[str] = []
    description: str | None = None
    key: str | None = None  # cheia rândului (pentru corectarea manuală a formulei)
    manual: bool = False  # Dt / Kt / conținutul ales de mână


class EntryLineOut(BaseModel):
    id: int
    line_no: int
    entry_date: date
    debit_account_id: uuid.UUID
    credit_account_id: uuid.UUID
    amount: Decimal
    currency: str | None
    currency_amount: Decimal | None
    grant_id: uuid.UUID | None
    budget_line_id: uuid.UUID | None
    activity_kind_id: uuid.UUID | None = None
    description: str | None
    quantity: Decimal | None = None
    debit_analytics: list[str] = []  # subconto Dt / Kt, ca în 1C
    credit_analytics: list[str] = []
    manual: bool = False  # înregistrările documentului au fost corectate de mână după înregistrare

    model_config = {"from_attributes": True}


class PeriodOut(BaseModel):
    year: int
    month: int
    is_closed: bool | None

    model_config = {"from_attributes": True}


def http_error(exc: PostingError) -> HTTPException:
    if isinstance(exc, DocumentNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))


SUBCONTO_LABELS = {
    "counterparty": "Contrapartidă", "contract": "Contract", "person": "Persoană", "item": "Material",
    "fixed_asset": "Mijloc fix", "bank_account": "Cont bancar", "grant": "Grant", "budget_line": "Linie bugetară",
    "financing_source": "Sursă de finanțare",
}  # fmt: skip


def analytics_labels(db: Session, items: list[tuple[object, str, str, uuid.UUID]]) -> dict[tuple[object, str], list[str]]:
    """(cheia rândului, D|K, tip subconto, id) → {(cheie, D|K): ["Contrapartidă: X", …]} cu denumirile din cataloage."""
    from app.l7.builders import resolve_names

    by_kind: dict[str, set[uuid.UUID]] = {}
    for _, _, kind, ref in items:
        by_kind.setdefault(kind, set()).add(ref)
    names = {kind: resolve_names(db, kind, ids) for kind, ids in by_kind.items()}
    out: dict[tuple[object, str], list[str]] = {}
    for key, side, kind, ref in items:
        out.setdefault((key, side), []).append(f"{SUBCONTO_LABELS.get(kind, kind)}: {names[kind].get(ref, '')}")
    return out


def preview_out(db: Session, generated: list[GeneratedLine], keys: list[str] | None = None,
                manual: set[str] | None = None) -> list[PreviewLine]:
    """Rândurile generate, cu codurile conturilor și sursa regulii (pentru ecranul Dt/Kt)."""
    if generated:  # aceleași subconturi ca la înregistrare (242 → 242.1 etc.)
        from app.catalogs.subaccounts import resolve_lines

        org = db.scalar(select(Account.organization_id).where(Account.id == generated[0].line.debit_account_id))
        resolve_lines(db, org, [g.line for g in generated])
    ids = {g.line.debit_account_id for g in generated} | {g.line.credit_account_id for g in generated}
    code = dict(db.execute(select(Account.id, Account.code).where(Account.id.in_(ids))).all())
    labels = analytics_labels(db, [(i, a.side, getattr(a.subconto_type, "value", a.subconto_type), a.ref_id)
                                   for i, g in enumerate(generated) for a in (g.line.analytics or [])])  # fmt: skip
    return [
        PreviewLine(
            entry_date=g.line.entry_date,
            debit_account=code[g.line.debit_account_id],
            credit_account=code[g.line.credit_account_id],
            amount=g.line.amount,
            grant_id=g.line.grant_id,
            budget_line_id=g.line.budget_line_id,
            activity_type=g.line.activity_type,
            rule_id=g.rule.id,
            source_ref=g.rule.source_ref,
            debit_analytics=labels.get((i, "D"), []),
            credit_analytics=labels.get((i, "K"), []),
            description=g.line.description,
            key=keys[i] if keys else None,
            manual=bool(keys and manual and keys[i] in manual),
        )
        for i, g in enumerate(generated)
    ]


# documentele care își generează singure operațiunile au rutele lor (/invoices, /payment-orders...)
DEDICATED_ROUTES = {
    DocumentType.invoice: "invoices",
    DocumentType.payment_order: "payment-orders",
    DocumentType.individual_payment: "individual-payments",
}


def _document(db: Session, ctx: OrgContext, document_id: uuid.UUID) -> Document:
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.organization_id == ctx.organization_id))
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu a fost găsit")
    return doc


def _refuse_dedicated(db: Session, doc: Document, action: str) -> None:
    route = DEDICATED_ROUTES.get(doc.type)
    if route is None:
        from app.treasury.models import TreasuryDoc  # documentele de bancă/casă, deconturile și actele au ruta lor

        if db.scalar(select(TreasuryDoc.id).where(TreasuryDoc.document_id == doc.id)) is not None:
            route = "treasury/docs"
        else:
            from app.sales.models import SalesInvoice  # facturile emise (vânzări)

            if db.scalar(select(SalesInvoice.id).where(SalesInvoice.document_id == doc.id)) is not None:
                route = "sales/invoices"
            else:
                from app.stocks.models import StockDoc  # actele de intrare / casare a stocurilor

                if db.scalar(select(StockDoc.id).where(StockDoc.document_id == doc.id)) is not None:
                    route = "stocks/docs"
                else:
                    from app.l2.models import L2Document  # documentele de achiziții / vânzări / decontări (L2)

                    if db.scalar(select(L2Document.id).where(L2Document.document_id == doc.id)) is not None:
                        route = "l2/docs"
                    from app.depozit.models import DepDoc  # actele de depozit și producție (L3)

                    if db.scalar(select(DepDoc.id).where(DepDoc.document_id == doc.id)) is not None:
                        route = "depozit/docs"
                    # donațiile și folosirea lor
                    from app.donations.models import Donation, DonationUse

                    if db.scalar(select(Donation.id).where(Donation.document_id == doc.id)) is not None or db.scalar(
                        select(DonationUse.id).where(DonationUse.document_id == doc.id)) is not None:
                        route = "donations"
    if route:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Documentul se înregistrează prin /{route}/{doc.id}/{action}")


def _generate(
    db: Session, ctx: OrgContext, doc: Document, document_type: str | None, operations: list[OperationIn]
) -> list[GeneratedLine]:
    doc_type = document_type or (doc.type.value if doc.type else None)
    if doc_type is None:
        raise PostingError("Documentul nu are tip; alegeți tipul documentului")
    return build_lines(
        db,
        organization_id=ctx.organization_id,
        document_type=doc_type,
        doc_date=doc.doc_date,
        operations=[
            OperationInput(
                **o.model_dump(exclude={"analytics"}),
                analytics=[AnalyticsInput(**a.model_dump()) for a in o.analytics],
            )
            for o in operations
        ],
    )


@router.post("/documents/{document_id}/preview", response_model=list[PreviewLine])
def preview(
    document_id: uuid.UUID,
    body: PreviewRequest,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> list[PreviewLine]:
    """Rândurile Dt/Kt pe care le-ar genera regulile, fără a înregistra nimic."""
    doc = _document(db, ctx, document_id)
    try:
        generated = _generate(db, ctx, doc, body.document_type, body.operations)
    except PostingError as exc:
        raise http_error(exc) from None
    return preview_out(db, generated)


@router.post("/documents/{document_id}/post", response_model=list[EntryLineOut])
def post(
    document_id: uuid.UUID,
    body: PostRequest,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> list[EntryLine]:
    """Înregistrează documentul: după regulile din posting_rules (operations) sau manual (lines)."""
    ctx.require(POSTING_ROLES)
    _refuse_dedicated(db, _document(db, ctx, document_id), "post")
    try:
        rule_refs = None
        if body.operations is not None:
            generated = _generate(db, ctx, _document(db, ctx, document_id), body.document_type, body.operations)
            lines = [g.line for g in generated]
            rule_refs = [f"{g.rule.id} ({g.rule.source_ref})" for g in generated]
        else:
            lines = [
                LineInput(
                    **line.model_dump(exclude={"analytics"}),
                    analytics=[AnalyticsInput(**a.model_dump()) for a in line.analytics],
                )
                for line in body.lines or []
            ]
        created = post_document(
            db,
            organization_id=ctx.organization_id,
            document_id=document_id,
            lines=lines,
            user_id=ctx.user.id,
            rule_refs=rule_refs,
        )
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return created


@router.post("/documents/{document_id}/unpost", status_code=status.HTTP_204_NO_CONTENT)
def unpost(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    _refuse_dedicated(db, _document(db, ctx, document_id), "unpost")
    try:
        unpost_document(db, organization_id=ctx.organization_id, document_id=document_id, user_id=ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()


class DeletionMarkIn(BaseModel):
    mark: bool = True


@router.post("/documents/{document_id}/deletion-mark")
def deletion_mark(
    document_id: uuid.UUID, body: DeletionMarkIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> dict:
    """Marcaj de ștergere ca în 1C (meniul click-dreapta / Del): documentul înregistrat trebuie întâi anulat."""
    ctx.require(POSTING_ROLES)
    doc = _document(db, ctx, document_id)
    if body.mark and doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul e înregistrat; anulați înregistrarea înainte de marcare")
    if body.mark:
        from app.sales.models import SalesInvoice

        if db.scalar(select(SalesInvoice.id).where(SalesInvoice.document_id == doc.id)) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Factura de vânzare nu se marchează: cea neînregistrată se șterge, cea înregistrată se anulează din fișa ei (numărul rămâne în registru)")
    doc.deletion_mark = body.mark
    write_audit(
        db, action="mark_deletion" if body.mark else "unmark_deletion", entity="documents", entity_id=doc.id,
        organization_id=ctx.organization_id, user_id=ctx.user.id,
    )
    db.commit()
    return {"document_id": str(doc.id), "deletion_mark": doc.deletion_mark}


@router.get("/documents/{document_id}/entries", response_model=list[EntryLineOut])
def entries(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[EntryLineOut]:
    """Dt/Kt al documentului, cu subconto pe fiecare parte (ca în 1C)."""
    from app.posting.models import EntryLineAnalytics

    lines = list(db.scalars(
        select(EntryLine).where(EntryLine.organization_id == ctx.organization_id, EntryLine.document_id == document_id)
        .order_by(EntryLine.line_no)
    ))  # fmt: skip
    if not lines:
        return []
    rows = db.scalars(select(EntryLineAnalytics).where(EntryLineAnalytics.entry_line_id.in_([ln.id for ln in lines]))).all()
    labels = analytics_labels(db, [(a.entry_line_id, a.side, getattr(a.subconto_type, "value", a.subconto_type), a.ref_id) for a in rows])
    doc = db.get(Document, document_id)
    manual = bool(doc and doc.manual_entries and doc.manual_entries.get("__posted"))
    out = []
    for ln in lines:
        o = EntryLineOut.model_validate(ln)
        o.manual = manual
        o.debit_analytics, o.credit_analytics = labels.get((ln.id, "D"), []), labels.get((ln.id, "K"), [])
        out.append(o)
    return out


class EntryEditIn(BaseModel):
    debit: str = Field(min_length=1, max_length=20)
    credit: str = Field(min_length=1, max_length=20)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    description: str | None = Field(default=None, max_length=500)
    source_id: int | None = None  # rândul existent din care se păstrează data, proiectul, linia de buget, subconto


class EntriesEditIn(BaseModel):
    lines: list[EntryEditIn] = Field(min_length=1, max_length=500)


@router.put("/documents/{document_id}/entries", response_model=list[EntryLineOut])
def edit_entries(document_id: uuid.UUID, body: EntriesEditIn, ctx: OrgContext = Depends(get_org_context),
                 db: Session = Depends(get_db)) -> list[EntryLineOut]:  # fmt: skip
    """Corectarea manuală a înregistrărilor unui document înregistrat (ca „ручная корректировка” în 1C): Dt, Kt, suma,
    conținutul; subconto-urile, data, proiectul și linia de buget rămân de pe rândul din care pornește corectarea.
    Subconto-ul legat de cont (material, mijloc fix) se scoate dacă contul se schimbă."""
    from app.posting.models import EntryLineAnalytics

    ctx.require(POSTING_ROLES)
    doc = _document(db, ctx, document_id)
    if not doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul nu e înregistrat")
    old = {ln.id: ln for ln in db.scalars(select(EntryLine).where(EntryLine.organization_id == ctx.organization_id,
                                                                    EntryLine.document_id == doc.id))}  # fmt: skip
    codes = {c for ln in body.lines for c in (ln.debit, ln.credit)}
    by_code = dict(db.execute(select(Account.code, Account.id).where(Account.organization_id == ctx.organization_id,
                                                                     Account.code.in_(codes))).all())  # fmt: skip
    missing = sorted(codes - set(by_code))
    if missing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Contul {', '.join(missing)} nu există în planul de conturi")
    analytics: dict[int, list] = {}
    if old:
        for a in db.scalars(select(EntryLineAnalytics).where(EntryLineAnalytics.entry_line_id.in_(list(old)))):
            analytics.setdefault(a.entry_line_id, []).append(a)
    bound = {SubcontoType.item, SubcontoType.fixed_asset}
    lines = []
    for i, ln in enumerate(body.lines, start=1):
        src = old.get(ln.source_id) if ln.source_id is not None else None
        if ln.source_id is not None and src is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Rândul {i}: rândul de pornire nu e al documentului")
        dt, kt = by_code[ln.debit], by_code[ln.credit]
        an = []
        for a in analytics.get(src.id, []) if src else []:
            changed = (a.side == "D" and dt != src.debit_account_id) or (a.side == "K" and kt != src.credit_account_id)
            if changed and a.subconto_type in bound:
                continue
            an.append(AnalyticsInput(side=a.side, subconto_type=a.subconto_type, ref_id=a.ref_id))
        lines.append(LineInput(
            debit_account_id=dt, credit_account_id=kt, amount=ln.amount,
            entry_date=src.entry_date if src else None, tax_amount=src.tax_amount if src else None,
            currency=src.currency if src else None, currency_amount=src.currency_amount if src else None,
            quantity=src.quantity if src else None, department_id=src.department_id if src else None,
            grant_id=src.grant_id if src else None, budget_line_id=src.budget_line_id if src else None,
            cost_item_id=src.cost_item_id if src else None, activity_type=src.activity_type if src else None,
            activity_kind_id=src.activity_kind_id if src else None,
            is_non_statutory=bool(src.is_non_statutory) if src else False,
            description=ln.description, analytics=an,
        ))  # fmt: skip
    try:
        post_document(db, organization_id=ctx.organization_id, document_id=doc.id, lines=lines, user_id=ctx.user.id,
                      rule_refs=["corectare manuală"])  # fmt: skip
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    doc.manual_entries = {**(doc.manual_entries or {}), "__posted": True}
    db.commit()
    return entries(document_id, ctx, db)


@router.post("/periods/{year}/{month}/close", response_model=PeriodOut)
def close_period(
    year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> AccountingPeriod:
    ctx.require(PERIOD_CLOSE_ROLES)
    if not 1 <= month <= 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna trebuie să fie între 1 și 12")
    period = db.scalar(
        select(AccountingPeriod).where(
            AccountingPeriod.organization_id == ctx.organization_id,
            AccountingPeriod.year == year,
            AccountingPeriod.month == month,
        )
    )
    if period is None:
        period = AccountingPeriod(organization_id=ctx.organization_id, year=year, month=month)
        db.add(period)
    period.is_closed = True
    period.closed_by = ctx.user.id
    period.closed_at = datetime.now()
    db.flush()
    write_audit(
        db,
        action="close_period",
        entity="accounting_periods",
        entity_id=period.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
        new_values={"year": year, "month": month},
    )
    db.commit()
    return period
