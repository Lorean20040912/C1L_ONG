"""Genurile de activitate: nomenclatorul organizației (Setări), selecția pe documente și raportul pe genuri."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.activity_kinds.defaults import REPORT_TYPES, TEMPLATE_LABELS, TEMPLATES, template_for
from app.activity_kinds.models import ActivityKind
from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.documents.models import Document
from app.posting.models import EntryLine
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}", tags=["genuri de activitate"])


class KindIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=200)
    report_activity_type: str | None = None
    is_active: bool = True
    is_default: bool = False
    sort_order: int = 0


class KindOut(KindIn):
    id: uuid.UUID
    in_use: bool = False

    model_config = {"from_attributes": True}


class TemplateOut(BaseModel):
    code: str
    name: str
    current: bool


def ensure_defaults(db: Session, organization_id: uuid.UUID, template: str | None = None) -> None:
    """Dacă organizația nu are genuri, le pune pe cele standard ale formei sale organizatorice (ONG implicit)."""
    if db.scalar(select(func.count()).select_from(ActivityKind).where(ActivityKind.organization_id == organization_id)):
        return
    org = db.get(Organization, organization_id)
    _load_template(db, organization_id, template or template_for(org.entity_type if org else None))


def _load_template(db: Session, organization_id: uuid.UUID, template: str) -> None:
    for i, (code, name, report_type, default) in enumerate(TEMPLATES[template], start=1):
        db.add(
            ActivityKind(
                organization_id=organization_id, code=code, name=name, report_activity_type=report_type,
                is_default=default, sort_order=i,
            )
        )  # fmt: skip
    db.flush()


def ensure_kind(db: Session, organization_id: uuid.UUID, kind_id: uuid.UUID) -> ActivityKind:
    kind = db.scalar(
        select(ActivityKind).where(ActivityKind.id == kind_id, ActivityKind.organization_id == organization_id)
    )
    if kind is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Genul de activitate nu aparține organizației")
    return kind


def default_kind_id(db: Session, organization_id: uuid.UUID) -> uuid.UUID | None:
    ensure_defaults(db, organization_id)
    return db.scalar(
        select(ActivityKind.id).where(
            ActivityKind.organization_id == organization_id, ActivityKind.is_default.is_(True), ActivityKind.is_active.is_(True)
        )
    )


def _used(db: Session, kind_id: uuid.UUID) -> bool:
    return bool(
        db.scalar(select(func.count()).select_from(Document).where(Document.activity_kind_id == kind_id))
        or db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.activity_kind_id == kind_id))
    )


def _out(db: Session, k: ActivityKind) -> KindOut:
    return KindOut(**KindIn.model_validate(k, from_attributes=True).model_dump(), id=k.id, in_use=_used(db, k.id))


def _validate(body: KindIn) -> None:
    if body.report_activity_type is not None and body.report_activity_type not in REPORT_TYPES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Tipul în rapoarte: destinație specială, economică sau altele"
        )


def _single_default(db: Session, organization_id: uuid.UUID, keep: uuid.UUID) -> None:
    for other in db.scalars(
        select(ActivityKind).where(
            ActivityKind.organization_id == organization_id, ActivityKind.is_default.is_(True), ActivityKind.id != keep
        )
    ):
        other.is_default = False


@router.get("/activity-kinds", response_model=list[KindOut])
def list_kinds(
    only_active: bool = False, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[KindOut]:
    ensure_defaults(db, ctx.organization_id)
    query = select(ActivityKind).where(ActivityKind.organization_id == ctx.organization_id)
    if only_active:
        query = query.where(ActivityKind.is_active.is_(True))
    rows = [_out(db, k) for k in db.scalars(query.order_by(ActivityKind.sort_order, ActivityKind.name))]
    db.commit()
    return rows


@router.get("/activity-kinds/templates", response_model=list[TemplateOut])
def templates(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[TemplateOut]:
    org = db.get(Organization, ctx.organization_id)
    current = template_for(org.entity_type if org else None)
    return [TemplateOut(code=c, name=n, current=c == current) for c, n in TEMPLATE_LABELS.items()]


@router.post("/activity-kinds", response_model=KindOut, status_code=status.HTTP_201_CREATED)
def create_kind(body: KindIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> KindOut:
    ctx.require(ADMIN_ROLES)
    _validate(body)
    ensure_defaults(db, ctx.organization_id)
    code = body.code.strip().upper()
    if db.scalar(select(ActivityKind.id).where(ActivityKind.organization_id == ctx.organization_id, ActivityKind.code == code)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Genul de activitate {code} există deja")
    kind = ActivityKind(organization_id=ctx.organization_id, **{**body.model_dump(), "code": code})
    db.add(kind)
    db.flush()
    if kind.is_default:
        _single_default(db, ctx.organization_id, kind.id)
    write_audit(db, action="create", entity="activity_kinds", entity_id=kind.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _out(db, kind)


@router.put("/activity-kinds/{kind_id}", response_model=KindOut)
def update_kind(
    kind_id: uuid.UUID, body: KindIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> KindOut:
    ctx.require(ADMIN_ROLES)
    _validate(body)
    kind = ensure_kind(db, ctx.organization_id, kind_id)
    code = body.code.strip().upper()
    if code != kind.code and _used(db, kind.id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Codul unui gen folosit în documente nu se schimbă")
    if db.scalar(
        select(ActivityKind.id).where(
            ActivityKind.organization_id == ctx.organization_id, ActivityKind.code == code, ActivityKind.id != kind.id
        )
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Genul de activitate {code} există deja")
    for key, value in {**body.model_dump(), "code": code}.items():
        setattr(kind, key, value)
    if kind.is_default and not kind.is_active:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Genul implicit nu poate fi dezactivat")
    if kind.is_default:
        _single_default(db, ctx.organization_id, kind.id)
    write_audit(db, action="update", entity="activity_kinds", entity_id=kind.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values=body.model_dump(mode="json"))  # fmt: skip
    db.commit()
    return _out(db, kind)


@router.delete("/activity-kinds/{kind_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_kind(kind_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    kind = ensure_kind(db, ctx.organization_id, kind_id)
    if _used(db, kind.id):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Genul de activitate e folosit în documente — dezactivați-l în loc să-l ștergeți"
        )
    write_audit(db, action="delete", entity="activity_kinds", entity_id=kind.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values={"code": kind.code, "name": kind.name})  # fmt: skip
    db.delete(kind)
    db.commit()


class TemplateLoad(BaseModel):
    template: str


@router.post("/activity-kinds/load-template", response_model=list[KindOut])
def load_template(
    body: TemplateLoad, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[KindOut]:
    """Adaugă genurile lipsă din setul ales (formă organizatorică); cele existente nu se modifică."""
    ctx.require(ADMIN_ROLES)
    if body.template not in TEMPLATES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Set necunoscut de genuri de activitate")
    ensure_defaults(db, ctx.organization_id)
    existing = set(db.scalars(select(ActivityKind.code).where(ActivityKind.organization_id == ctx.organization_id)))
    has_default = default_kind_id(db, ctx.organization_id) is not None
    order = db.scalar(select(func.max(ActivityKind.sort_order)).where(ActivityKind.organization_id == ctx.organization_id)) or 0
    for code, name, report_type, default in TEMPLATES[body.template]:
        if code in existing:
            continue
        order += 1
        db.add(ActivityKind(organization_id=ctx.organization_id, code=code, name=name, report_activity_type=report_type,
                            is_default=default and not has_default, sort_order=order))  # fmt: skip
    db.commit()
    return [_out(db, k) for k in db.scalars(
        select(ActivityKind).where(ActivityKind.organization_id == ctx.organization_id).order_by(ActivityKind.sort_order)
    )]


class DocumentKind(BaseModel):
    activity_kind_id: uuid.UUID | None = None


@router.put("/documents/{document_id}/activity-kind", status_code=status.HTTP_204_NO_CONTENT)
def set_document_kind(
    document_id: uuid.UUID, body: DocumentKind, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> None:
    """Genul de activitate al documentului (se aplică la înregistrare; documentul înregistrat — mai întâi se anulează)."""
    ctx.require(POSTING_ROLES)
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.organization_id == ctx.organization_id))
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu a fost găsit")
    if doc.is_posted:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Documentul e înregistrat: anulați mai întâi înregistrarea")
    if body.activity_kind_id is not None:
        ensure_kind(db, ctx.organization_id, body.activity_kind_id)
    doc.activity_kind_id = body.activity_kind_id
    db.commit()


class KindTotals(BaseModel):
    activity_kind_id: uuid.UUID | None
    code: str
    name: str
    report_activity_type: str | None
    income: Decimal
    expense: Decimal
    result: Decimal


@router.get("/reports/activity-kinds", response_model=list[KindTotals])
def report_by_kind(
    date_from: date, date_to: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[KindTotals]:
    """Venituri (clasa 6) și cheltuieli (clasa 7) pe genuri de activitate; rândurile fără gen — „Nespecificat”."""
    ensure_defaults(db, ctx.organization_id)
    debit, credit = aliased(Account), aliased(Account)
    rows = db.execute(
        select(EntryLine.activity_kind_id, debit.code, credit.code, func.sum(EntryLine.amount))
        .join(debit, debit.id == EntryLine.debit_account_id)
        .join(credit, credit.id == EntryLine.credit_account_id)
        .where(
            EntryLine.organization_id == ctx.organization_id,
            EntryLine.entry_date >= date_from,
            EntryLine.entry_date <= date_to,
        )
        .group_by(EntryLine.activity_kind_id, debit.code, credit.code)
    ).all()
    totals: dict[uuid.UUID | None, list[Decimal]] = {}
    for kind_id, dcode, ccode, amount in rows:
        if dcode.startswith("33") or ccode.startswith("33"):
            continue  # închiderea conturilor de rezultat
        t = totals.setdefault(kind_id, [Decimal(0), Decimal(0)])
        if ccode.startswith("6"):
            t[0] += amount
        if dcode.startswith("6"):
            t[0] -= amount
        if dcode.startswith("7"):
            t[1] += amount
        if ccode.startswith("7"):
            t[1] -= amount
    kinds = {k.id: k for k in db.scalars(select(ActivityKind).where(ActivityKind.organization_id == ctx.organization_id).order_by(ActivityKind.sort_order))}
    out = []
    for kind_id, k in kinds.items():
        income, expense = totals.pop(kind_id, [Decimal(0), Decimal(0)])
        if income or expense or k.is_active:
            out.append(KindTotals(activity_kind_id=k.id, code=k.code, name=k.name, report_activity_type=k.report_activity_type,
                                  income=income, expense=expense, result=income - expense))  # fmt: skip
    if None in totals:
        income, expense = totals[None]
        out.append(KindTotals(activity_kind_id=None, code="-", name="Nespecificat", report_activity_type=None,
                              income=income, expense=expense, result=income - expense))  # fmt: skip
    return out
