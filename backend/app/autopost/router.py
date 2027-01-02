"""Reguli pe contrapartidă, „De ce” pentru fiecare rând și lista de verificat."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.autopost import service
from app.autopost.models import PostingRule
from app.catalogs.models import Account, Counterparty
from app.core.db import get_db
from app.posting.engine import PostingError

router = APIRouter(prefix="/organizations/{organization_id}/autopost", tags=["înregistrare automată"])


class DecisionOut(BaseModel):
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


class RuleOut(BaseModel):
    id: uuid.UUID
    counterparty_id: uuid.UUID
    counterparty: str | None
    keyword: str | None
    account_id: uuid.UUID
    account: str
    note: str | None
    hits: int
    last_used_at: datetime | None
    is_active: bool
    created_at: datetime | None
    created_by: str


class RuleIn(BaseModel):
    counterparty_id: uuid.UUID
    account_id: uuid.UUID
    keyword: str | None = Field(default=None, max_length=100)
    note: str | None = None


class CorrectIn(BaseModel):
    document_id: uuid.UUID
    line_position: int = Field(ge=0)
    account_id: uuid.UUID
    make_rule: bool = True
    keyword: str | None = Field(default=None, max_length=100)
    note: str | None = None


def _err(fn):
    try:
        return fn()
    except PostingError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None


def _rule_out(db: Session, r: PostingRule) -> RuleOut:
    cp = db.get(Counterparty, r.counterparty_id)
    return RuleOut(id=r.id, counterparty_id=r.counterparty_id, counterparty=cp.name if cp else None, keyword=r.keyword,
                   account_id=r.account_id, account=service._acc(db, r.account_id), note=r.note, hits=r.hits or 0,
                   last_used_at=r.last_used_at, is_active=r.is_active, created_at=r.created_at,
                   created_by=service._user(db, r.created_by))  # fmt: skip


@router.get("/review", response_model=list[DecisionOut])
def review(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return [DecisionOut(**vars(v)) for v in service.review_queue(db, ctx.organization_id)]


@router.get("/documents/{document_id}/decisions", response_model=list[DecisionOut])
def decisions(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return [DecisionOut(**vars(v)) for v in service.history(db, ctx.organization_id, document_id)]


@router.post("/documents/{document_id}/apply", response_model=list[DecisionOut])
def apply(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Completează conturile rândurilor goale după reguli / istoric."""
    ctx.require(POSTING_ROLES)
    rows = _err(lambda: service.apply_rules(db, ctx.organization_id, document_id, ctx.user.id))
    out = [DecisionOut(**vars(service.view(db, d))) for d in rows]
    db.commit()
    return out


@router.post("/decisions/{decision_id}/confirm", response_model=DecisionOut)
def confirm(decision_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    d = _err(lambda: service.confirm(db, ctx.organization_id, decision_id, ctx.user.id))
    out = DecisionOut(**vars(service.view(db, d)))
    db.commit()
    return out


@router.post("/correct", response_model=DecisionOut)
def correct(body: CorrectIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    d = _err(lambda: service.correct_line(db, ctx.organization_id, body.document_id, body.line_position,
                                          body.account_id, ctx.user.id, make_rule=body.make_rule,
                                          keyword=body.keyword, note=body.note))  # fmt: skip
    write_audit(db, action="autopost_correct", entity="documents", entity_id=body.document_id,
                organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"line": body.line_position, "account_id": str(body.account_id), "rule": body.make_rule})  # fmt: skip
    out = DecisionOut(**vars(service.view(db, d)))
    db.commit()
    return out


@router.get("/rules", response_model=list[RuleOut])
def rules(include_inactive: bool = False, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(PostingRule).where(PostingRule.organization_id == ctx.organization_id)
    if not include_inactive:
        q = q.where(PostingRule.is_active.is_(True))
    return [_rule_out(db, r) for r in db.scalars(q.order_by(PostingRule.created_at.desc()))]


@router.post("/rules", response_model=RuleOut, status_code=201)
def create_rule(body: RuleIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    for model, oid, label in ((Counterparty, body.counterparty_id, "Contrapartida"), (Account, body.account_id, "Contul")):
        obj = db.get(model, oid)
        if obj is None or obj.organization_id != ctx.organization_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{label} nu aparține organizației")
    kw = (body.keyword or "").strip() or None
    for old in db.scalars(select(PostingRule).where(
            PostingRule.organization_id == ctx.organization_id, PostingRule.counterparty_id == body.counterparty_id,
            PostingRule.is_active.is_(True))):  # fmt: skip
        if (old.keyword or "").lower() == (kw or "").lower():
            old.is_active = False
    r = PostingRule(organization_id=ctx.organization_id, counterparty_id=body.counterparty_id, keyword=kw,
                    account_id=body.account_id, note=body.note, created_by=ctx.user.id, created_at=datetime.now())  # fmt: skip
    db.add(r)
    db.flush()
    write_audit(db, action="create", entity="ap_posting_rules", entity_id=r.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    out = _rule_out(db, r)
    db.commit()
    return out


@router.delete("/rules/{rule_id}", status_code=204)
def deactivate_rule(rule_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    r = db.get(PostingRule, rule_id)
    if r is None or r.organization_id != ctx.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Regula nu a fost găsită")
    r.is_active = False
    write_audit(db, action="deactivate", entity="ap_posting_rules", entity_id=r.id,
                organization_id=ctx.organization_id, user_id=ctx.user.id)  # fmt: skip
    db.commit()
