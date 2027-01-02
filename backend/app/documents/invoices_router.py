"""Factura primită: listă, creare, modificare, Dt/Kt (previzualizare), înregistrare, anulare."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account, Counterparty
from app.core.db import get_db
from app.core.enums import DocumentType, LineKind
from app.documents import purchase_act
from app.documents.duplicates import duplicate_invoice, duplicate_message
from app.documents.models import Document, Invoice, InvoiceLine
from app.documents.posting import (
    apply_manual,
    auto_invoice,
    line_keys,
    manual_status,
    post_invoice,
    preview_invoice,
    save_manual,
    unpost_invoice,
)
from app.ffx import service as ffx_service
from app.grants.budget import check_amounts, check_document
from app.grants.models import BudgetLine, CostItem, Grant
from app.grants.router import BudgetWarningOut, warnings_out
from app.posting.engine import PostingError
from app.posting.router import EntryLineOut, PreviewLine, http_error, preview_out
from app.storage.service import reconcile_document
from app.taxes.models import TaxRate
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/invoices", tags=["facturi primite"])


class InvoiceLineIn(BaseModel):
    description: str = Field(min_length=1)
    quantity: Decimal | None = Field(default=None, max_digits=12, decimal_places=3)
    unit: str | None = None
    unit_price: Decimal | None = Field(default=None, max_digits=15, decimal_places=4)
    vat_rate: Decimal | None = Field(default=None, max_digits=5, decimal_places=2)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    line_kind: LineKind = LineKind.service
    account_id: uuid.UUID | None = None
    budget_line_id: uuid.UUID | None = None
    cost_item_id: uuid.UUID | None = None
    stock_item_id: uuid.UUID | None = None  # mărfuri / materiale: analitica pe articol (costul mediu la vânzare)
    put_into_use: bool = True


class InvoiceLineOut(InvoiceLineIn):
    id: uuid.UUID
    fixed_asset_id: uuid.UUID | None

    model_config = {"from_attributes": True}


class InvoiceIn(BaseModel):
    doc_number: str = Field(min_length=1)
    series: str | None = None
    doc_date: date
    counterparty_id: uuid.UUID
    lines: list[InvoiceLineIn] = Field(min_length=1)
    version: int | None = Field(default=None, description="la modificare: versiunea citită (blocare optimistă)")


class InvoiceListItem(BaseModel):
    document_id: uuid.UUID
    doc_number: str | None
    series: str | None
    doc_date: date | None
    counterparty_id: uuid.UUID | None
    counterparty_name: str | None
    total_amount: Decimal | None
    is_posted: bool | None
    deletion_mark: bool | None


class InvoiceOut(InvoiceListItem):
    version: int | None
    lines: list[InvoiceLineOut]


def _out(db: Session, doc: Document, invoice: Invoice) -> InvoiceOut:
    name = (
        db.scalar(select(Counterparty.name).where(Counterparty.id == doc.counterparty_id))
        if doc.counterparty_id
        else None
    )
    return InvoiceOut(
        document_id=doc.id,
        doc_number=doc.doc_number,
        series=invoice.series,
        doc_date=doc.doc_date,
        counterparty_id=doc.counterparty_id,
        counterparty_name=name,
        total_amount=doc.total_amount,
        is_posted=doc.is_posted,
        deletion_mark=doc.deletion_mark,
        version=doc.version,
        lines=[InvoiceLineOut.model_validate(line) for line in invoice.lines],
    )


def _get(db: Session, ctx: OrgContext, document_id: uuid.UUID, lock: bool = False) -> tuple[Document, Invoice]:
    query = (
        select(Document, Invoice)
        .join(Invoice, Invoice.document_id == Document.id)
        .where(Document.id == document_id, Document.organization_id == ctx.organization_id)
    )
    row = db.execute(query.with_for_update(of=Document) if lock else query).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Factura nu a fost găsită")
    return row[0], row[1]


def _owned(db: Session, model, org_id: uuid.UUID, ids: set, label: str) -> None:
    ids = {i for i in ids if i}
    if not ids:
        return
    if model is BudgetLine:
        query = (
            select(BudgetLine.id).join(Grant, Grant.id == BudgetLine.grant_id).where(Grant.organization_id == org_id)
        )
    else:
        query = select(model.id).where(model.organization_id == org_id)
    found = set(db.scalars(query.where(model.id.in_(ids))))
    if found != ids:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{label} nu aparține organizației")


def _validate(db: Session, ctx: OrgContext, body: InvoiceIn, exclude_id: uuid.UUID | None = None) -> None:
    _owned(db, Counterparty, ctx.organization_id, {body.counterparty_id}, "Furnizorul")
    from app.registry.service import pays_vat

    supplier = db.get(Counterparty, body.counterparty_id)
    if not pays_vat(db, supplier) and any((ln.vat_rate or 0) > 0 for ln in body.lines):
        # furnizor neplătitor de TVA (fără cod TVA, nemarcat, nu e în lista SFS): factura nu are TVA, ca în 1C
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Furnizorul nu este plătitor de TVA: factura nu poate avea TVA (alegeți „Fără TVA”)")
    _owned(db, Account, ctx.organization_id, {ln.account_id for ln in body.lines}, "Contul")
    _owned(db, BudgetLine, ctx.organization_id, {ln.budget_line_id for ln in body.lines}, "Linia de buget")
    _owned(db, CostItem, ctx.organization_id, {ln.cost_item_id for ln in body.lines}, "Articolul de cheltuieli")
    from app.stocks.models import StockItem

    _owned(db, StockItem, ctx.organization_id, {ln.stock_item_id for ln in body.lines}, "Articolul de stoc")
    dup = duplicate_invoice(db, organization_id=ctx.organization_id, counterparty_id=body.counterparty_id,
                            doc_number=body.doc_number, doc_date=body.doc_date, series=body.series, exclude_id=exclude_id)  # fmt: skip
    if dup is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, duplicate_message(db, dup, body.doc_number, body.doc_date))


def _set_lines(invoice: Invoice, body: InvoiceIn) -> None:
    invoice.lines = [InvoiceLine(position=i, **line.model_dump()) for i, line in enumerate(body.lines)]


class VatRatesOut(BaseModel):
    rates: list[Decimal]  # cotele de TVA în vigoare; „fără TVA” (null) și „scutit” (0) se aleg separat


@router.get("/vat-rates", response_model=VatRatesOut)
def vat_rates(on_date: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> VatRatesOut:
    on = on_date or date.today()
    found = db.scalars(select(TaxRate.value).where(TaxRate.code.like("VAT_%"), TaxRate.valid_from <= on,
                                                   or_(TaxRate.valid_to.is_(None), TaxRate.valid_to >= on)))  # fmt: skip
    return VatRatesOut(rates=sorted({Decimal(r).quantize(Decimal("0.01")) for r in found if Decimal(r) > 0}))


@router.get("", response_model=list[InvoiceListItem])
def list_invoices(
    date_from: date | None = None,
    date_to: date | None = None,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> list[InvoiceListItem]:
    query = (
        select(Document, Invoice.series, Counterparty.name)
        .join(Invoice, Invoice.document_id == Document.id)
        .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
        .where(Document.organization_id == ctx.organization_id)
    )
    if date_from:
        query = query.where(Document.doc_date >= date_from)
    if date_to:
        query = query.where(Document.doc_date <= date_to)
    rows = db.execute(query.order_by(Document.doc_date.desc(), Document.doc_number.desc()).limit(500)).all()
    return [
        InvoiceListItem(
            document_id=doc.id,
            doc_number=doc.doc_number,
            series=series,
            doc_date=doc.doc_date,
            counterparty_id=doc.counterparty_id,
            counterparty_name=name,
            total_amount=doc.total_amount,
            is_posted=doc.is_posted,
            deletion_mark=doc.deletion_mark,
        )
        for doc, series, name in rows
    ]


@router.post("", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
def create_invoice(
    body: InvoiceIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> InvoiceOut:
    ctx.require(POSTING_ROLES)
    _validate(db, ctx, body)
    doc = Document(
        organization_id=ctx.organization_id,
        type=DocumentType.invoice,
        doc_number=body.doc_number,
        doc_date=body.doc_date,
        counterparty_id=body.counterparty_id,
        total_amount=sum(ln.amount for ln in body.lines),
        uploaded_by=ctx.user.id,
    )
    db.add(doc)
    db.flush()
    invoice = Invoice(document_id=doc.id, series=body.series)
    _set_lines(invoice, body)
    db.add(invoice)
    db.flush()
    write_audit(
        db,
        action="create",
        entity="documents",
        entity_id=doc.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
    )
    db.commit()
    return _out(db, doc, invoice)


@router.get("/{document_id}", response_model=InvoiceOut)
def get_invoice(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> InvoiceOut:
    doc, invoice = _get(db, ctx, document_id)
    return _out(db, doc, invoice)


@router.get("/{document_id}/print/purchase-act", response_class=HTMLResponse)
def print_purchase_act(
    document_id: uuid.UUID,
    series: str = "",
    number: str = "",
    contract_no: str = "",
    contract_date: str = "",
    seller_details: str = "",
    received_by: str = "",
    withheld: Decimal = Decimal(0),
    advances: Decimal = Decimal(0),
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Act de achiziție a mărfurilor (Ordinul MF nr. 130/2010) pentru factura de cumpărare de la o persoană fizică.
    Reținerile la buget și avansurile se introduc de utilizator (nu se calculează aici)."""
    doc, invoice = _get(db, ctx, document_id)
    if withheld < 0 or advances < 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Reținerile nu pot fi negative")
    seller = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    org = db.get(Organization, ctx.organization_id)
    from app.service_admin.models import OrganizationProfile

    prof = db.get(OrganizationProfile, ctx.organization_id)
    if seller is not None and seller.idno and not seller.idno.startswith("2"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Actul de achiziție se întocmește la cumpărarea de la o persoană fizică (IDNP începe cu 2)")  # fmt: skip
    return HTMLResponse(purchase_act.render(
        org, doc, invoice, seller, series=series[:20], number=number[:30] or (doc.doc_number or ""),
        contract_no=contract_no[:40], contract_date=contract_date[:20], seller_details=seller_details[:300],
        received_by=received_by[:120], withheld=withheld, advances=advances,
        org_address=prof.legal_address if prof else None,
    ))  # fmt: skip


@router.put("/{document_id}", response_model=InvoiceOut)
def update_invoice(
    document_id: uuid.UUID, body: InvoiceIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> InvoiceOut:
    """Modificarea e permisă doar documentului neînregistrat (în 1C: întâi „Anulare înregistrare”)."""
    ctx.require(POSTING_ROLES)
    doc, invoice = _get(db, ctx, document_id, lock=True)
    if body.version is not None and body.version != doc.version:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Factura a fost modificată între timp de alt utilizator; redeschideți-o"
        )
    if doc.is_posted:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Factura este înregistrată; anulați înregistrarea ca să o modificați"
        )
    _validate(db, ctx, body, exclude_id=doc.id)
    doc.doc_number = body.doc_number
    doc.doc_date = body.doc_date
    doc.counterparty_id = body.counterparty_id
    doc.total_amount = sum(ln.amount for ln in body.lines)
    doc.version = (doc.version or 1) + 1
    invoice.series = body.series
    before = {ln.position: ln.account_id for ln in invoice.lines}
    _set_lines(invoice, body)
    db.flush()
    from app.autopost.service import (
        record_manual_edit,  # corectura contului decis de aplicație → regulă
    )

    record_manual_edit(db, ctx.organization_id, doc, before, ctx.user.id)
    write_audit(
        db,
        action="update",
        entity="documents",
        entity_id=doc.id,
        organization_id=ctx.organization_id,
        user_id=ctx.user.id,
    )
    reconcile_document(db, doc.id)  # linia de buget / data schimbate → originalul se mută în folderul potrivit
    db.commit()
    db.refresh(invoice)
    return _out(db, doc, invoice)


@router.post("/{document_id}/preview", response_model=list[PreviewLine])
def preview(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[PreviewLine]:
    doc, _ = _get(db, ctx, document_id)
    try:
        auto = auto_invoice(db, ctx.organization_id, document_id)
        manual = {k for k, v in manual_status(db, doc, auto).items() if v == "manual"}
        return preview_out(db, apply_manual(db, ctx.organization_id, doc, auto), line_keys(auto), manual)
    except PostingError as exc:
        raise http_error(exc) from None


class ManualRow(BaseModel):
    key: str
    dt: str | None = Field(default=None, max_length=20)
    kt: str | None = Field(default=None, max_length=20)
    text: str | None = Field(default=None, max_length=500)


class ManualIn(BaseModel):
    rows: list[ManualRow] | None = None  # None: revine la formulele după reguli


@router.get("/{document_id}/manual-entries")
def manual_entries_get(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Formulele corectate de mână: câte se aplică și câte nu mai corespund facturii (rândul s-a schimbat)."""
    doc, _ = _get(db, ctx, document_id)
    try:
        status_ = manual_status(db, doc, auto_invoice(db, ctx.organization_id, document_id))
    except PostingError:
        status_ = {k: "stale" for k in (doc.manual_entries or {})}
    return {"manual": bool(doc.manual_entries), "applied": sum(v == "manual" for v in status_.values()),
            "stale": sum(v == "stale" for v in status_.values())}


@router.put("/{document_id}/manual-entries")
def manual_entries_put(document_id: uuid.UUID, body: ManualIn, ctx: OrgContext = Depends(get_org_context),
                       db: Session = Depends(get_db)):  # fmt: skip
    """Corectarea manuală a formulelor (Dt / Kt / conținut) pe rândurile generate, înainte de înregistrare."""
    ctx.require(POSTING_ROLES)
    doc, _ = _get(db, ctx, document_id, lock=True)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Factura e înregistrată: anulați înregistrarea, apoi corectați formulele")
    try:
        save_manual(db, ctx.organization_id, doc, None if body.rows is None else [r.model_dump() for r in body.rows])
    except PostingError as exc:
        raise http_error(exc) from None
    write_audit(db, action="manual_entries", entity="documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"rows": doc.manual_entries})  # fmt: skip
    db.commit()
    return manual_entries_get(document_id, ctx, db)


class ThresholdWarningOut(BaseModel):
    line_no: int
    description: str | None
    amount: Decimal
    threshold: Decimal
    account: str
    message: str
    proposal: str


class PostResult(BaseModel):
    entries: list[EntryLineOut]
    warnings: list[BudgetWarningOut]
    threshold_warnings: list[ThresholdWarningOut] = []


def _threshold(db: Session, ctx: OrgContext, document_id: uuid.UUID, doc: Document) -> list[ThresholdWarningOut]:
    """Achizițiile în 213 peste pragul mijlocului fix (Setări) — avertisment, nu blocare."""
    generated = preview_invoice(db, ctx.organization_id, document_id)
    found = ffx_service.threshold_warnings(db, ctx.organization_id, doc.doc_date, generated)
    return [ThresholdWarningOut(**vars(w)) for w in found]


@router.get("/{document_id}/threshold-check", response_model=list[ThresholdWarningOut])
def threshold_check(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[ThresholdWarningOut]:
    """Rândurile care ar intra în 213 deși depășesc pragul mijlocului fix (Codul fiscal art. 261 alin. 2)."""
    doc, _ = _get(db, ctx, document_id)
    try:
        return _threshold(db, ctx, document_id, doc)
    except PostingError as exc:
        raise http_error(exc) from None


class ToFixedAssetOut(BaseModel):
    invoice_line_id: uuid.UUID
    line_kind: str
    account_id: uuid.UUID


@router.post("/{document_id}/lines/{line_id}/to-fixed-asset", response_model=ToFixedAssetOut)
def line_to_fixed_asset(
    document_id: uuid.UUID, line_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> ToFixedAssetOut:
    """Propunerea de la prag: rândul trece la mijloace fixe (intrare în 121.3); apoi actul de dare în exploatare
    formează fondul de imobilizări."""
    ctx.require(POSTING_ROLES)
    doc, invoice = _get(db, ctx, document_id, lock=True)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Factura este înregistrată: anulați întâi înregistrarea")
    line = next((x for x in invoice.lines if x.id == line_id), None)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rândul nu a fost găsit")
    try:
        invest = ffx_service.configured_account(db, ctx.organization_id, doc.doc_date, "ffx_fa_invest")
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    line.line_kind = LineKind.fixed_asset
    line.account_id = invest.id
    line.put_into_use = False
    write_audit(db, action="update", entity="invoice_lines", entity_id=line.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"line_kind": "fixed_asset", "account": invest.code})  # fmt: skip
    db.commit()
    return ToFixedAssetOut(invoice_line_id=line.id, line_kind=line.line_kind.value, account_id=invest.id)


@router.get("/{document_id}/budget-check", response_model=list[BudgetWarningOut])
def budget_check(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[BudgetWarningOut]:
    """Depășirile de buget pe care le produce (sau le-a produs) factura."""
    doc, _ = _get(db, ctx, document_id)
    if doc.is_posted:
        return warnings_out(check_document(db, ctx.organization_id, document_id))
    try:
        generated = preview_invoice(db, ctx.organization_id, document_id)
    except PostingError as exc:
        raise http_error(exc) from None
    amounts: dict = defaultdict(Decimal)
    for g in generated:
        if g.line.budget_line_id:
            amounts[g.line.budget_line_id] += g.line.amount
    return warnings_out(check_amounts(db, ctx.organization_id, dict(amounts), exclude_document=document_id))


@router.post("/{document_id}/post", response_model=PostResult)
def post(
    document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> PostResult:
    """Înregistrează factura; depășirea bugetului nu blochează, dar se întoarce ca avertisment."""
    ctx.require(POSTING_ROLES)
    _get(db, ctx, document_id)
    try:
        doc, _ = _get(db, ctx, document_id)
        found = ffx_service.threshold_warnings(
            db, ctx.organization_id, doc.doc_date, preview_invoice(db, ctx.organization_id, document_id)
        )
        created = post_invoice(db, ctx.organization_id, document_id, ctx.user.id)
        warnings = check_document(db, ctx.organization_id, document_id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
    return PostResult(
        entries=[EntryLineOut.model_validate(e) for e in created],
        warnings=warnings_out(warnings),
        threshold_warnings=[ThresholdWarningOut(**vars(w)) for w in found],
    )


@router.post("/{document_id}/unpost", status_code=status.HTTP_204_NO_CONTENT)
def unpost(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    _get(db, ctx, document_id)
    try:
        unpost_invoice(db, ctx.organization_id, document_id, ctx.user.id)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from None
    db.commit()
