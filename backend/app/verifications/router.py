"""Rutele „Verificări contabile”: rularea regulilor, setările, corecția contului din actul de casare, cartea contului 521."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.documents.models import Document
from app.posting.engine import PostingError
from app.posting.router import http_error
from app.stocks import router as stocks_router
from app.stocks.models import StockDoc, StockItem, VerificationSettings
from app.verifications import checks
from app.verifications.settings import ACCOUNT_LABELS, DEFAULT_ACCOUNTS, LIST_KEYS, load_config

router = APIRouter(prefix="/organizations/{organization_id}/verifications", tags=["verificări contabile"])


def _period(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Sfârșitul perioadei este înaintea începutului")


@router.get("", response_model=checks.Report)
def run(date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> checks.Report:
    """Toate regulile automate, fiecare cu rândurile-problemă și legătura la document."""
    _period(date_from, date_to)
    return checks.run_all(db, ctx.organization_id, load_config(db, ctx.organization_id), date_from, date_to)


class SettingsIO(BaseModel):
    fixed_asset_threshold: Decimal = Field(default=Decimal("12000"), gt=0, max_digits=15, decimal_places=2)
    stale_receivable_days: int = Field(default=90, ge=1, le=3650)
    stale_stock_days: int = Field(default=90, ge=1, le=3650)
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=0, max_digits=15, decimal_places=2)
    accounts: dict[str, str | list[str]] = Field(default_factory=dict)


class SettingsOut(SettingsIO):
    defaults: dict[str, str | list[str]]
    labels: dict[str, str]


def _settings_out(db: Session, org: uuid.UUID) -> SettingsOut:
    cfg = load_config(db, org)
    return SettingsOut(
        fixed_asset_threshold=cfg.fixed_asset_threshold, stale_receivable_days=cfg.stale_receivable_days,
        stale_stock_days=cfg.stale_stock_days, tolerance=cfg.tolerance, accounts=cfg.accounts,
        defaults=DEFAULT_ACCOUNTS, labels=ACCOUNT_LABELS,
    )  # fmt: skip


@router.get("/settings", response_model=SettingsOut)
def get_settings(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> SettingsOut:
    return _settings_out(db, ctx.organization_id)


@router.put("/settings", response_model=SettingsOut)
def put_settings(body: SettingsIO, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> SettingsOut:
    ctx.require(ADMIN_ROLES)
    clean: dict = {}
    for key, value in body.accounts.items():
        if key not in DEFAULT_ACCOUNTS:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Setare necunoscută: {key}")
        if (key in LIST_KEYS) != isinstance(value, list):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{ACCOUNT_LABELS[key]}: " + ("se așteaptă o listă de conturi" if key in LIST_KEYS else "se așteaptă un singur cont"))
        codes = [c.strip() for c in (value if isinstance(value, list) else [value]) if c and c.strip()]
        if not codes or codes == (DEFAULT_ACCOUNTS[key] if key in LIST_KEYS else [DEFAULT_ACCOUNTS[key]]):
            continue  # valoarea implicită nu se salvează (ea poate lipsi din planul unei organizații mici)
        known = set(db.scalars(select(Account.code).where(Account.organization_id == ctx.organization_id)))
        missing = [c for c in codes if c not in known and key not in ("spent_from_sources",)]
        if missing:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{ACCOUNT_LABELS[key]}: contul {', '.join(missing)} nu există în planul de conturi")
        clean[key] = codes if key in LIST_KEYS else codes[0]
    row = db.scalar(select(VerificationSettings).where(VerificationSettings.organization_id == ctx.organization_id))
    if row is None:
        row = VerificationSettings(organization_id=ctx.organization_id)
        db.add(row)
    row.fixed_asset_threshold, row.stale_receivable_days = body.fixed_asset_threshold, body.stale_receivable_days
    row.stale_stock_days, row.tolerance, row.accounts = body.stale_stock_days, body.tolerance, clean
    db.flush()
    write_audit(db, action="update", entity="verification_settings", entity_id=row.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _settings_out(db, ctx.organization_id)


class FixIn(BaseModel):
    document_id: uuid.UUID


@router.post("/actions/fix-stock-account")
def fix_stock_account(body: FixIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Înlocuiește analitica greșită (211.9 → 211.1) în rândurile actului de casare și îl repostează."""
    ctx.require(POSTING_ROLES)
    s = db.scalar(select(StockDoc).where(StockDoc.document_id == body.document_id, StockDoc.organization_id == ctx.organization_id).with_for_update())
    if s is None or s.kind != "writeoff":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Actul de casare nu a fost găsit")
    cfg = load_config(db, ctx.organization_id)
    wrong, right = cfg.code("stock_wrong"), cfg.code("stock_right")
    target = db.scalar(select(Account).where(Account.organization_id == ctx.organization_id, Account.code == right))
    if target is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Contul {right} lipsește din planul de conturi")
    fixed = 0
    for line in s.lines:
        acc_id = line.account_id or db.scalar(select(StockItem.account_id).where(StockItem.id == line.stock_item_id))
        acc = db.get(Account, acc_id) if acc_id else None
        if acc is not None and acc.code == wrong:
            line.account_id = target.id
            fixed += 1
    if not fixed:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Actul nu are rânduri pe {wrong}")
    try:
        db.flush()
        if db.get(Document, s.document_id).is_posted:
            stocks_router.register(db, ctx, s)
    except PostingError as exc:
        db.rollback()
        raise http_error(exc) from exc
    write_audit(db, action="fix_stock_account", entity="stock_docs", entity_id=s.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"from": wrong, "to": right, "lines": fixed})  # fmt: skip
    db.commit()
    return {"document_id": s.document_id, "lines_fixed": fixed, "reposted": True}


@router.get("/payables-book")
def payables_book(date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Cartea contului 521: sold inițial, rulaje și sold final pe contrapartidă și proiect."""
    _period(date_from, date_to)
    cfg = load_config(db, ctx.organization_id)
    cx = checks.Ctx(db, ctx.organization_id, cfg, date_from, date_to)
    rows = checks.payables_book(cx, date_from)
    return {"account": cfg.code("payables"), "date_from": date_from, "date_to": date_to, "rows": rows}
