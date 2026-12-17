"""Migrarea din 1C: încărcarea exportului XML, rulările, soldurile inițiale, reconcilierea balanței."""

import uuid
import base64
import binascii
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.deps import ADMIN_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.core.enums import ImportStatus
from app.onec_import.models import OnecImportRun, OpeningBalance
from app.onec_import.formats import parse_file
from app.onec_import.service import (
    BalanceRow,
    ImportFormatError,
    apply_account_map,
    preview_parsed,
    reconcile,
    run_import,
)
from app.posting.engine import PostingError

router = APIRouter(prefix="/organizations/{organization_id}/onec-import", tags=["import 1C"])

MAX_XML_CHARS = 20_000_000


class ImportIn(BaseModel):
    xml: str = Field(min_length=1, max_length=MAX_XML_CHARS)
    period_from: date | None = None
    period_to: date | None = None


class FileIn(BaseModel):
    """Fișier de export încărcat (conținut base64): XML, CSV sau Excel; `.dt` / `.1CD` sunt refuzate cu explicație."""

    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1, max_length=MAX_XML_CHARS * 2)
    account_map: dict[str, str] = Field(default_factory=dict, description="cod cont 1C → cod cont ContaHub")
    balance_date: date | None = Field(default=None, description="data soldurilor, dacă fișierul nu o are")
    skip_errors: bool = Field(default=False, description="importă doar rândurile valide")


class RunOut(BaseModel):
    id: uuid.UUID
    source: str | None
    period_from: date | None
    period_to: date | None
    status: ImportStatus | None
    stats: dict | None
    reconciliation: dict | None
    started_at: datetime | None
    finished_at: datetime | None

    model_config = {"from_attributes": True}


class BalanceIn(BaseModel):
    account_code: str = Field(min_length=1, max_length=10)
    debit: Decimal = Field(default=Decimal(0), ge=0, max_digits=15, decimal_places=2)
    credit: Decimal = Field(default=Decimal(0), ge=0, max_digits=15, decimal_places=2)


class ReconcileIn(BaseModel):
    date: date
    rows: list[BalanceIn]


class OpeningBalanceOut(BaseModel):
    account_id: uuid.UUID
    account_code: str
    account_name: str
    balance_date: date
    debit: Decimal
    credit: Decimal


def _run(db: Session, ctx: OrgContext, run_id: uuid.UUID) -> OnecImportRun:
    run = db.scalar(
        select(OnecImportRun).where(OnecImportRun.id == run_id, OnecImportRun.organization_id == ctx.organization_id)
    )
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rularea nu a fost găsită")
    return run


@router.post("/runs", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def start_import(body: ImportIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> OnecImportRun:
    ctx.require(ADMIN_ROLES)
    try:
        run = run_import(db, organization_id=ctx.organization_id, user_id=ctx.user.id, text=body.xml,
                         period_from=body.period_from, period_to=body.period_to)  # fmt: skip
    except (ImportFormatError, PostingError, SQLAlchemyError) as exc:
        db.rollback()
        reason = str(exc) if not isinstance(exc, SQLAlchemyError) else "Date în conflict (de ex. aceeași contrapartidă cu GUID-uri diferite)"
        now = datetime.now()
        db.add(OnecImportRun(organization_id=ctx.organization_id, source="xml", status=ImportStatus.failed,
                             stats={"error": reason}, started_by=ctx.user.id, started_at=now, finished_at=now))  # fmt: skip
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, reason) from None
    db.commit()
    return run


def _parse_upload(body: FileIn):
    try:
        content = base64.b64decode(body.content_base64, validate=False)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Conținutul fișierului nu poate fi decodat") from None
    if len(content) > MAX_XML_CHARS:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Fișierul depășește 20 MB")
    try:
        parsed = parse_file(body.filename, content)
    except ImportFormatError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    if body.balance_date and parsed.balances:
        parsed.balance_date = body.balance_date
        parsed.errors = [e for e in parsed.errors if not e.startswith("Soldurile nu au o dată")]
    apply_account_map(parsed, {k.strip(): v.strip() for k, v in body.account_map.items() if k.strip() and v.strip()})
    return parsed


@router.post("/preview")
def preview_file(body: FileIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Previzualizare: ce conține fișierul, ce e nou, conturi necunoscute, erori pe rânduri. Nu scrie nimic."""
    ctx.require(ADMIN_ROLES)
    return preview_parsed(db, ctx.organization_id, _parse_upload(body))


@router.post("/runs/file", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def start_file_import(body: FileIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> OnecImportRun:
    ctx.require(ADMIN_ROLES)
    parsed = _parse_upload(body)
    if parsed.errors and not body.skip_errors:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul are rânduri cu erori: " + "; ".join(parsed.errors[:10])
                            + " — corectați-le sau importați doar rândurile valide")  # fmt: skip
    try:
        run = run_import(db, organization_id=ctx.organization_id, user_id=ctx.user.id, parsed=parsed)
    except (ImportFormatError, PostingError, SQLAlchemyError) as exc:
        db.rollback()
        reason = str(exc) if not isinstance(exc, SQLAlchemyError) else "Date în conflict (de ex. aceeași contrapartidă cu GUID-uri diferite)"
        now = datetime.now()
        db.add(OnecImportRun(organization_id=ctx.organization_id, source=parsed.source, status=ImportStatus.failed,
                             stats={"error": reason, "errors": parsed.errors[:200]}, started_by=ctx.user.id, started_at=now, finished_at=now))  # fmt: skip
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, reason) from None
    db.commit()
    return run


@router.get("/runs", response_model=list[RunOut])
def list_runs(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[OnecImportRun]:
    return list(
        db.scalars(
            select(OnecImportRun)
            .where(OnecImportRun.organization_id == ctx.organization_id)
            .order_by(OnecImportRun.started_at.desc())
            .limit(100)
        )
    )


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> OnecImportRun:
    return _run(db, ctx, run_id)


@router.post("/runs/{run_id}/reconcile", response_model=RunOut)
def reconcile_run(
    run_id: uuid.UUID, body: ReconcileIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> OnecImportRun:
    """Compară balanța dată (din 1C) cu cea din aplicație la `date`; rezultatul se păstrează în rulare."""
    ctx.require(ADMIN_ROLES)
    run = _run(db, ctx, run_id)
    rows = [BalanceRow(r.account_code, r.debit, r.credit) for r in body.rows]
    run.reconciliation = reconcile(db, ctx.organization_id, body.date, rows)
    db.commit()
    return run


@router.get("/opening-balances", response_model=list[OpeningBalanceOut])
def opening_balances(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[OpeningBalanceOut]:
    rows = db.execute(
        select(OpeningBalance, Account.code, Account.name)
        .join(Account, Account.id == OpeningBalance.account_id)
        .where(OpeningBalance.organization_id == ctx.organization_id)
        .order_by(OpeningBalance.balance_date, Account.code)
    ).all()
    return [
        OpeningBalanceOut(account_id=b.account_id, account_code=code, account_name=name, balance_date=b.balance_date,
                          debit=b.debit or Decimal(0), credit=b.credit or Decimal(0))  # fmt: skip
        for b, code, name in rows
    ]


class MonthlyIn(BaseModel):
    months: list[ReconcileIn] = Field(min_length=1, max_length=24)


@router.post("/reconcile-months")
def reconcile_months(body: MonthlyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Trecerea de la 1C: balanța de la sfârșitul fiecărei luni (până la 12+) comparată lună de lună cu aplicația;
    prima lună cu diferențe arată unde a apărut abaterea."""
    ctx.require(ADMIN_ROLES)
    out = []
    for m in sorted(body.months, key=lambda x: x.date):
        r = reconcile(db, ctx.organization_id, m.date, [BalanceRow(x.account_code, x.debit, x.credit) for x in m.rows])
        out.append(r)
    first_bad = next((r["date"] for r in out if not r["ok"]), None)
    return {"months": out, "ok": first_bad is None, "first_difference": first_bad}
