"""Finanțatori, surse finanțate în valută, fonduri fixe cu fond de imobilizări, cifre de control."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.documents.models import Document
from app.ffx import service
from app.ffx.models import FfxDocument, Funder
from app.fixed_assets.models import FixedAsset
from app.grants.models import Donor
from app.posting.engine import PostingError
from app.posting.models import EntryLine
from app.posting.router import http_error

router = APIRouter(prefix="/organizations/{organization_id}", tags=["finanțatori și fonduri fixe"])


def _error(exc: PostingError) -> HTTPException:
    if isinstance(exc, service.DuplicateDocument):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return http_error(exc)


def _commit(db: Session, work):
    """Execută `work()` și confirmă; `PostingError` → rollback și eroare clară pentru utilizator."""
    try:
        result = work()
        db.commit()
        return result
    except PostingError as exc:
        db.rollback()
        raise _error(exc) from None


def _audit(db: Session, ctx: OrgContext, action: str, entity: str, entity_id, new=None, old=None) -> None:
    write_audit(db, action=action, entity=entity, entity_id=entity_id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values=old, new_values=new)  # fmt: skip


# ───────────── finanțatori ─────────────


class FunderIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1)
    donor_id: uuid.UUID | None = None
    is_active: bool = True


class FunderOut(FunderIn):
    id: uuid.UUID


def _check_donor(db: Session, ctx: OrgContext, donor_id) -> None:
    if donor_id and db.scalar(
        select(Donor.id).where(Donor.id == donor_id, Donor.organization_id == ctx.organization_id)
    ) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Donatorul nu aparține organizației")


@router.get("/funders", response_model=list[FunderOut])
def list_funders(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    rows = db.scalars(select(Funder).where(Funder.organization_id == ctx.organization_id).order_by(Funder.code))
    return [FunderOut.model_validate(f, from_attributes=True) for f in rows]


@router.post("/funders", response_model=FunderOut, status_code=201)
def create_funder(body: FunderIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    _check_donor(db, ctx, body.donor_id)
    funder = Funder(organization_id=ctx.organization_id, **{**body.model_dump(), "code": body.code.strip().upper()})
    db.add(funder)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"Finanțatorul {body.code.strip().upper()} există deja") from None
    _audit(db, ctx, "create", "funders", funder.id, new={"code": funder.code})
    db.commit()
    return FunderOut.model_validate(funder, from_attributes=True)


@router.put("/funders/{funder_id}", response_model=FunderOut)
def update_funder(funder_id: uuid.UUID, body: FunderIn, ctx: OrgContext = Depends(get_org_context),
                  db: Session = Depends(get_db)):  # fmt: skip
    ctx.require(POSTING_ROLES)
    funder = db.scalar(select(Funder).where(Funder.id == funder_id, Funder.organization_id == ctx.organization_id))
    if funder is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Finanțatorul nu a fost găsit")
    _check_donor(db, ctx, body.donor_id)
    for key, value in {**body.model_dump(), "code": body.code.strip().upper()}.items():
        setattr(funder, key, value)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"Finanțatorul {body.code.strip().upper()} există deja") from None
    _audit(db, ctx, "update", "funders", funder.id, new={"code": funder.code})
    db.commit()
    return FunderOut.model_validate(funder, from_attributes=True)


# ───────────── setări în vigoare ─────────────


class FfxSettingsOut(BaseModel):
    on_date: date
    fa_threshold: Decimal
    accounts: dict[str, str]


@router.get("/ffx/settings", response_model=FfxSettingsOut)
def ffx_settings(on_date: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Pragul și conturile lotului în vigoare (se modifică în Setări → Politica contabilă)."""
    on_date = on_date or date.today()
    cfg = service.settings_in_force(db, ctx.organization_id, on_date)
    return FfxSettingsOut(
        on_date=on_date, fa_threshold=cfg["fa_threshold"],
        accounts={k: v for k, v in cfg.items() if k.startswith("acc_")},
    )  # fmt: skip


# ───────────── documente ─────────────


class FfxLineOut(BaseModel):
    id: uuid.UUID
    fixed_asset_id: uuid.UUID | None
    funder_id: uuid.UUID | None
    currency: str | None
    description: str
    amount: Decimal


class FfxEntryOut(BaseModel):
    entry_date: date
    debit_account: str
    credit_account: str
    amount: Decimal
    currency: str | None
    currency_amount: Decimal | None
    description: str | None


class FfxDocumentOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    doc_number: str | None
    kind: str
    kind_label: str
    doc_date: date
    status: str
    funder_id: uuid.UUID | None
    funder_code: str | None
    fixed_asset_id: uuid.UUID | None
    asset_name: str | None
    bank_account_id: uuid.UUID | None
    grant_id: uuid.UUID | None
    currency: str | None
    currency_amount: Decimal | None
    rate: Decimal | None
    amount: Decimal
    received_amount: Decimal | None
    book_amount: Decimal | None
    source_account: str | None
    period_year: int | None
    period_month: int | None
    note: str | None
    lines: list[FfxLineOut] = []
    entries: list[FfxEntryOut] = []


def _doc_out(db: Session, h: FfxDocument, with_entries: bool = False) -> FfxDocumentOut:
    document = db.get(Document, h.document_id)
    funder = db.get(Funder, h.funder_id) if h.funder_id else None
    asset = db.get(FixedAsset, h.fixed_asset_id) if h.fixed_asset_id else None
    entries: list[FfxEntryOut] = []
    if with_entries:
        rows = db.scalars(
            select(EntryLine).where(EntryLine.document_id == h.document_id).order_by(EntryLine.line_no)
        ).all()
        codes = dict(
            db.execute(
                select(Account.id, Account.code).where(
                    Account.id.in_({r.debit_account_id for r in rows} | {r.credit_account_id for r in rows})
                )
            ).all()
        ) if rows else {}
        entries = [
            FfxEntryOut(entry_date=r.entry_date, debit_account=codes[r.debit_account_id],
                        credit_account=codes[r.credit_account_id], amount=r.amount, currency=r.currency,
                        currency_amount=r.currency_amount, description=r.description)
            for r in rows
        ]  # fmt: skip
    fields = {k: getattr(h, k) for k in FfxDocumentOut.model_fields if hasattr(h, k) and k not in ("lines", "entries")}
    return FfxDocumentOut(
        **fields | {
            "doc_number": document.doc_number if document else None,
            "kind_label": service.KINDS.get(h.kind, h.kind),
            "funder_code": funder.code if funder else None,
            "asset_name": f"{asset.inventory_no} {asset.name}" if asset else None,
        },
        lines=[FfxLineOut.model_validate(x, from_attributes=True) for x in h.lines],
        entries=entries,
    )  # fmt: skip


@router.get("/ffx/documents", response_model=list[FfxDocumentOut])
def list_documents(kind: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    query = (
        select(FfxDocument)
        .where(FfxDocument.organization_id == ctx.organization_id)
        .order_by(FfxDocument.doc_date.desc(), FfxDocument.created_at.desc())
    )
    if kind:
        query = query.where(FfxDocument.kind == kind)
    return [_doc_out(db, h) for h in db.scalars(query)]


@router.get("/ffx/documents/{ffx_id}", response_model=FfxDocumentOut)
def get_document(ffx_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    h = db.scalar(select(FfxDocument).where(FfxDocument.id == ffx_id, FfxDocument.organization_id == ctx.organization_id))
    if h is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu a fost găsit")
    return _doc_out(db, h, with_entries=True)


@router.post("/ffx/documents/{ffx_id}/cancel", response_model=FfxDocumentOut)
def cancel_document(ffx_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)

    def work():
        h = service.cancel_document(db, ctx.organization_id, ctx.user.id, ffx_id)
        _audit(db, ctx, "update", "ffx_documents", h.id, old={"status": "posted"}, new={"status": "cancelled"})
        return _doc_out(db, h)

    return _commit(db, work)


def _created(db: Session, ctx: OrgContext, header: FfxDocument) -> FfxDocumentOut:
    _audit(db, ctx, "create", "ffx_documents", header.id, new={"kind": header.kind, "amount": str(header.amount)})
    return _doc_out(db, header, with_entries=True)


class FundingReceiptIn(BaseModel):
    funder_id: uuid.UUID
    doc_date: date
    currency: str = Field(min_length=3, max_length=3)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    rate: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=4)
    bank_account_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    source_account: str | None = Field(default=None, pattern="^(537|425)$")
    note: str | None = None
    force: bool = False  # înregistrează chiar dacă pare dublură a unei încasări existente


@router.post("/ffx/funding-receipts", response_model=FfxDocumentOut, status_code=201)
def funding_receipt(body: FundingReceiptIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _commit(
        db, lambda: _created(db, ctx, service.create_funding_receipt(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    )


class CurrencySaleIn(BaseModel):
    funder_id: uuid.UUID
    doc_date: date
    currency: str = Field(min_length=3, max_length=3)
    currency_amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    received_amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    bank_account_id: uuid.UUID | None = None
    book_amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    note: str | None = None


@router.post("/ffx/currency-sales", response_model=FfxDocumentOut, status_code=201)
def currency_sale(body: CurrencySaleIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _commit(
        db, lambda: _created(db, ctx, service.create_currency_sale(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    )


class RevaluationRowOut(BaseModel):
    funder_id: uuid.UUID
    funder_code: str
    currency: str
    currency_balance: Decimal
    book_mdl: Decimal
    rate: Decimal
    revalued_mdl: Decimal
    difference: Decimal
    debit_account: str
    credit_account: str


class RevaluationPlanOut(BaseModel):
    year: int
    month: int
    entry_date: date
    rows: list[RevaluationRowOut]
    errors: list[str]
    total: Decimal
    existing_document_id: uuid.UUID | None = None


def _existing(db: Session, ctx: OrgContext, kind: str, year: int, month: int):
    return db.scalar(
        select(FfxDocument.id).where(
            FfxDocument.organization_id == ctx.organization_id, FfxDocument.kind == kind,
            FfxDocument.period_year == year, FfxDocument.period_month == month, FfxDocument.status == "posted",
        )
    )  # fmt: skip


@router.get("/ffx/revaluations/plan", response_model=RevaluationPlanOut)
def revaluation_plan(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    try:
        plan = service.revaluation_plan(db, ctx.organization_id, year, month)
        cfg = service.settings_in_force(db, ctx.organization_id, plan.entry_date)
    except PostingError as exc:
        raise _error(exc) from None
    fx, source = cfg["acc_bank_fx"], cfg["acc_source"]
    rows = [
        RevaluationRowOut(
            funder_id=r.funder.id, funder_code=r.funder.code, currency=r.currency, currency_balance=r.currency_balance,
            book_mdl=r.book_mdl, rate=r.rate, revalued_mdl=r.revalued_mdl, difference=r.difference,
            debit_account=fx if r.difference > 0 else source, credit_account=source if r.difference > 0 else fx,
        )
        for r in plan.rows
    ]  # fmt: skip
    return RevaluationPlanOut(
        year=year, month=month, entry_date=plan.entry_date, rows=rows, errors=plan.errors,
        total=sum((abs(r.difference) for r in rows), Decimal(0)), existing_document_id=_existing(db, ctx, "revaluation", year, month),
    )  # fmt: skip


class PeriodIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


@router.post("/ffx/revaluations", response_model=FfxDocumentOut, status_code=201)
def revaluation(body: PeriodIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _commit(
        db, lambda: _created(db, ctx, service.create_revaluation(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    )


class CommissioningIn(BaseModel):
    fixed_asset_id: uuid.UUID
    act_date: date
    funder_id: uuid.UUID
    depreciation_rate: Decimal | None = Field(default=None, gt=0, le=100, max_digits=7, decimal_places=4)
    source_account: str | None = Field(default=None, pattern="^(537|425)$")
    note: str | None = None


@router.post("/ffx/commissioning-acts", response_model=FfxDocumentOut, status_code=201)
def commissioning_act(body: CommissioningIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Actul de dare în exploatare: Dt 123.5 — Kt 121.3 și, concomitent, Dt 537 (finanțator) — Kt 341."""
    ctx.require(POSTING_ROLES)
    args = body.model_dump()
    args["asset_id"] = args.pop("fixed_asset_id")
    return _commit(db, lambda: _created(db, ctx, service.create_commissioning_act(db, ctx.organization_id, ctx.user.id, **args)))


class FundFormationIn(BaseModel):
    fixed_asset_id: uuid.UUID
    doc_date: date
    funder_id: uuid.UUID
    amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    source_account: str | None = Field(default=None, pattern="^(537|425)$")
    note: str | None = None


@router.post("/ffx/fund-formations", response_model=FfxDocumentOut, status_code=201)
def fund_formation(body: FundFormationIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    args = body.model_dump()
    args["asset_id"] = args.pop("fixed_asset_id")
    return _commit(db, lambda: _created(db, ctx, service.create_fund_formation(db, ctx.organization_id, ctx.user.id, **args)))


class AmortizationRowOut(BaseModel):
    fixed_asset_id: uuid.UUID
    inventory_no: str
    name: str
    initial_cost: Decimal
    depreciation_rate: Decimal | None
    accumulated_before: Decimal
    amount: Decimal
    error: str | None


class AmortizationPlanOut(BaseModel):
    year: int
    month: int
    entry_date: date
    rows: list[AmortizationRowOut]
    total: Decimal
    errors: list[str]
    existing_document_id: uuid.UUID | None = None


@router.get("/ffx/amortizations/plan", response_model=AmortizationPlanOut)
def amortization_plan(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    try:
        plan = service.amortization_plan(db, ctx.organization_id, year, month)
    except PostingError as exc:
        raise _error(exc) from None
    rows = [
        AmortizationRowOut(
            fixed_asset_id=r.asset.id, inventory_no=r.asset.inventory_no, name=r.asset.name,
            initial_cost=r.asset.initial_cost, depreciation_rate=r.asset.depreciation_rate,
            accumulated_before=r.accumulated_before, amount=r.amount, error=r.error,
        )
        for r in plan.rows
    ]  # fmt: skip
    return AmortizationPlanOut(
        year=year, month=month, entry_date=plan.entry_date, rows=rows, total=plan.total, errors=plan.errors,
        existing_document_id=_existing(db, ctx, "amortization", year, month),
    )  # fmt: skip


@router.post("/ffx/amortizations", response_model=FfxDocumentOut, status_code=201)
def amortization(body: PeriodIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    return _commit(
        db, lambda: _created(db, ctx, service.create_amortization(db, ctx.organization_id, ctx.user.id, **body.model_dump()))
    )


# ───────────── cifre de control ─────────────


class ControlCheckOut(BaseModel):
    code: str
    label: str
    left: Decimal
    right: Decimal
    difference: Decimal
    ok: bool
    detail: str


class ControlAssetOut(BaseModel):
    id: uuid.UUID
    inventory_no: str
    name: str
    initial_cost: Decimal
    accumulated: Decimal
    book_value: Decimal
    fund: Decimal
    difference: Decimal
    ok: bool


class ControlHoldingOut(BaseModel):
    currency: str
    currency_balance: Decimal
    mdl_balance: Decimal


class ControlFunderOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    source_balance: Decimal
    currency_holdings: list[ControlHoldingOut]


class ControlFiguresOut(BaseModel):
    as_of: date
    ok: bool
    book_value: Decimal
    fund: Decimal
    threshold: Decimal
    checks: list[ControlCheckOut]
    assets: list[ControlAssetOut]
    funders: list[ControlFunderOut]


@router.get("/ffx/control-figures", response_model=ControlFiguresOut)
def control_figures(as_of: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Cifre de control: sold(123 Dt) − sold(124 Kt) = valoarea bilanțieră a fondurilor fixe = sold Kt 341."""
    try:
        data = service.control_figures(db, ctx.organization_id, as_of)
    except PostingError as exc:
        raise _error(exc) from None
    checks = [
        ControlCheckOut(code=c.code, label=c.label, left=c.left, right=c.right, difference=c.difference, ok=c.ok,
                        detail=c.detail)
        for c in data["checks"]
    ]  # fmt: skip
    return ControlFiguresOut(
        as_of=data["as_of"], ok=all(c.ok for c in checks) and all(a["ok"] for a in data["assets"]),
        book_value=data["book_value"], fund=data["fund"], threshold=data["threshold"], checks=checks,
        assets=[ControlAssetOut(**a) for a in data["assets"]],
        funders=[ControlFunderOut(**f) for f in data["funders"]],
    )  # fmt: skip
