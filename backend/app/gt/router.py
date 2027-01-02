"""Gospodăria țărănească (de fermier): membrii, recolta și repartizarea venitului (Legea 171/2016;
Codul fiscal art. 15 lit. c — impozitul pe venit al GȚ, cota din `tax_rates` GT_INCOME_TAX)."""

import re
import uuid
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.core.enums import EntityType
from app.gt.models import GtHarvest, GtMember
from app.payroll.calc import rate_in_force
from app.posting.engine import PostingError
from app.simple_ledger.router import build_journal
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/gt", tags=["gospodăria țărănească"])
CENT = Decimal("0.01")


def _require_gt(db: Session, ctx: OrgContext) -> None:
    kind = db.scalar(select(Organization.entity_type).where(Organization.id == ctx.organization_id))
    if kind != EntityType.gt:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Organizația nu e gospodărie țărănească")


# ───────────────────────── membri ─────────────────────────


class MemberIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    idnp: str | None = None
    role: Literal["head", "member"] = "member"
    share_percent: Decimal = Field(gt=0, le=100, max_digits=6, decimal_places=2)
    joined_on: date
    left_on: date | None = None
    iban: str | None = Field(default=None, max_length=34)

    @field_validator("idnp")
    @classmethod
    def _idnp(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v and not re.fullmatch(r"\d{13}", v):
            raise ValueError("IDNP are 13 cifre")
        return v


class MemberOut(MemberIn):
    id: uuid.UUID


class Members(BaseModel):
    members: list[MemberOut]
    active_share: Decimal  # suma cotelor membrilor activi azi; trebuie să fie 100
    warning: str | None = None


def _member_out(m: GtMember) -> MemberOut:
    return MemberOut(id=m.id, full_name=m.full_name, idnp=m.idnp, role=m.role, share_percent=m.share_percent,  # type: ignore[arg-type]
                     joined_on=m.joined_on, left_on=m.left_on, iban=m.iban)  # fmt: skip


def _check_member(body: MemberIn) -> None:
    if body.left_on and body.left_on < body.joined_on:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Data ieșirii e înaintea datei intrării")


@router.get("/members", response_model=Members)
def list_members(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Members:
    rows = db.scalars(select(GtMember).where(GtMember.organization_id == ctx.organization_id)
                      .order_by(GtMember.role, GtMember.full_name)).all()  # fmt: skip
    today = date.today()
    active = sum((m.share_percent for m in rows if m.joined_on <= today and (m.left_on is None or m.left_on >= today)),
                 Decimal("0"))  # fmt: skip
    warning = None
    if rows and active != 100:
        warning = f"Cotele membrilor activi însumează {active}%, nu 100%"
    if rows and not any(m.role == "head" for m in rows):
        warning = (warning + "; " if warning else "") + "Lipsește conducătorul gospodăriei"
    return Members(members=[_member_out(m) for m in rows], active_share=active, warning=warning)


@router.post("/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
def add_member(body: MemberIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> MemberOut:
    ctx.require(POSTING_ROLES)
    _require_gt(db, ctx)
    _check_member(body)
    m = GtMember(organization_id=ctx.organization_id, **body.model_dump())
    db.add(m)
    db.flush()
    write_audit(db, action="create", entity="gt_members", organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"id": str(m.id), "full_name": m.full_name, "share_percent": str(m.share_percent)})  # fmt: skip
    db.commit()
    return _member_out(m)


def _member(db: Session, ctx: OrgContext, member_id: uuid.UUID) -> GtMember:
    m = db.scalar(select(GtMember).where(GtMember.id == member_id, GtMember.organization_id == ctx.organization_id))
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membrul nu a fost găsit")
    return m


@router.put("/members/{member_id}", response_model=MemberOut)
def update_member(member_id: uuid.UUID, body: MemberIn, ctx: OrgContext = Depends(get_org_context),
                  db: Session = Depends(get_db)) -> MemberOut:  # fmt: skip
    ctx.require(POSTING_ROLES)
    _check_member(body)
    m = _member(db, ctx, member_id)
    old = _member_out(m).model_dump(mode="json")
    for k, v in body.model_dump().items():
        setattr(m, k, v)
    write_audit(db, action="update", entity="gt_members", organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values=old, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _member_out(m)


@router.delete("/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_member(member_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    m = _member(db, ctx, member_id)
    write_audit(db, action="delete", entity="gt_members", organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values=_member_out(m).model_dump(mode="json"))  # fmt: skip
    db.delete(m)
    db.commit()


# ───────────────────────── recoltă ─────────────────────────


class HarvestIn(BaseModel):
    harvest_date: date
    crop: str = Field(min_length=1, max_length=100)
    plot: str | None = Field(default=None, max_length=100)
    area_ha: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=4)
    quantity: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    unit: str = Field(default="kg", min_length=1, max_length=10)
    note: str | None = None


class HarvestOut(HarvestIn):
    id: uuid.UUID


class CropTotal(BaseModel):
    crop: str
    unit: str
    quantity: Decimal
    area_ha: Decimal
    yield_per_ha: Decimal | None  # cantitate / suprafață


class Harvests(BaseModel):
    harvests: list[HarvestOut]
    by_crop: list[CropTotal]


def _harvest_out(h: GtHarvest) -> HarvestOut:
    return HarvestOut(id=h.id, harvest_date=h.harvest_date, crop=h.crop, plot=h.plot, area_ha=h.area_ha,
                      quantity=h.quantity, unit=h.unit, note=h.note)  # fmt: skip


@router.get("/harvests", response_model=Harvests)
def list_harvests(year: int | None = None, ctx: OrgContext = Depends(get_org_context),
                  db: Session = Depends(get_db)) -> Harvests:  # fmt: skip
    q = select(GtHarvest).where(GtHarvest.organization_id == ctx.organization_id)
    if year:
        q = q.where(GtHarvest.harvest_date >= date(year, 1, 1), GtHarvest.harvest_date <= date(year, 12, 31))
    rows = db.scalars(q.order_by(GtHarvest.harvest_date, GtHarvest.crop)).all()
    totals: dict[tuple[str, str], list[Decimal]] = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    for h in rows:
        t = totals[(h.crop, h.unit)]
        t[0] += h.quantity
        t[1] += h.area_ha or 0
    by_crop = [
        CropTotal(crop=c, unit=u, quantity=q_, area_ha=a, yield_per_ha=(q_ / a).quantize(CENT) if a else None)
        for (c, u), (q_, a) in sorted(totals.items())
    ]
    return Harvests(harvests=[_harvest_out(h) for h in rows], by_crop=by_crop)


@router.post("/harvests", response_model=HarvestOut, status_code=status.HTTP_201_CREATED)
def add_harvest(body: HarvestIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> HarvestOut:
    ctx.require(POSTING_ROLES)
    _require_gt(db, ctx)
    h = GtHarvest(organization_id=ctx.organization_id, **body.model_dump())
    db.add(h)
    db.flush()
    write_audit(db, action="create", entity="gt_harvests", organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"id": str(h.id), "crop": h.crop, "quantity": str(h.quantity)})  # fmt: skip
    db.commit()
    return _harvest_out(h)


@router.delete("/harvests/{harvest_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_harvest(harvest_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    h = db.scalar(select(GtHarvest).where(GtHarvest.id == harvest_id, GtHarvest.organization_id == ctx.organization_id))
    if h is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Înregistrarea nu a fost găsită")
    write_audit(db, action="delete", entity="gt_harvests", organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values={"id": str(h.id), "crop": h.crop, "quantity": str(h.quantity)})  # fmt: skip
    db.delete(h)
    db.commit()


# ───────────────────────── repartizarea venitului ─────────────────────────


class Share(BaseModel):
    member_id: uuid.UUID
    full_name: str
    share_percent: Decimal
    days: int  # zile de membru în an
    weight: Decimal  # ponderea efectivă (cota × zile), în procente
    amount: Decimal


class Distribution(BaseModel):
    year: int
    income: Decimal
    deductible_expense: Decimal
    taxable_income: Decimal  # venituri − cheltuieli deductibile (registrul-jurnal); 0 dacă e pierdere
    tax_rate: Decimal
    tax_legal_basis: str | None
    income_tax: Decimal
    net_income: Decimal  # rezultat − impozit, de repartizat membrilor
    shares: list[Share]
    warning: str | None = None


def _q(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


@router.get("/distribution", response_model=Distribution)
def distribution(year: int = Query(ge=2000, le=2100), ctx: OrgContext = Depends(get_org_context),
                 db: Session = Depends(get_db)) -> Distribution:  # fmt: skip
    """Venitul net al anului (din registrul-jurnal) se repartizează membrilor după cota-parte și zilele de membru."""
    _require_gt(db, ctx)
    start, end = date(year, 1, 1), date(year, 12, 31)
    j = build_journal(db, ctx.organization_id, start, end)
    try:
        rate = rate_in_force(db, "GT_INCOME_TAX", None, end)
    except PostingError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    taxable = max(j.result, Decimal("0"))
    tax = _q(taxable * rate.value / 100)
    net = j.result - tax
    members = db.scalars(select(GtMember).where(GtMember.organization_id == ctx.organization_id,
                                                GtMember.joined_on <= end)).all()  # fmt: skip
    rows: list[tuple[GtMember, int, Decimal]] = []
    for m in members:
        if m.left_on and m.left_on < start:
            continue
        days = ((min(m.left_on or end, end) - max(m.joined_on, start)).days + 1)
        rows.append((m, days, m.share_percent * days))
    total = sum((w for _, _, w in rows), Decimal("0"))
    shares: list[Share] = []
    given = Decimal("0")
    for i, (m, days, w) in enumerate(sorted(rows, key=lambda r: (r[0].role != "head", r[0].full_name))):
        amount = _q(net * w / total) if i < len(rows) - 1 else net - given  # ultimul ia restul din rotunjire
        given += amount
        shares.append(Share(member_id=m.id, full_name=m.full_name, share_percent=m.share_percent, days=days,
                            weight=_q(w * 100 / total), amount=amount))  # fmt: skip
    warning = None if rows else "Nu sunt membri — adăugați membrii gospodăriei"
    if j.result < 0:
        warning = "Pierdere: nu se calculează impozit; pierderea se repartizează membrilor"
    return Distribution(year=year, income=j.income, deductible_expense=j.deductible_expense, taxable_income=taxable,
                        tax_rate=rate.value, tax_legal_basis=rate.legal_basis, income_tax=tax, net_income=net,
                        shares=shares, warning=warning)  # fmt: skip
