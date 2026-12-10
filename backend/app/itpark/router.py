"""IT Park: calculul și înregistrarea impozitului unic lunar (sursa IU17)."""

import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.itpark import service
from app.posting.engine import PostingError

router = APIRouter(prefix="/organizations/{organization_id}/it-park", tags=["IT Park"])


def _out(m, doc_id=None) -> dict:
    d = {k: (str(v) if not isinstance(v, (int, str)) else v) for k, v in asdict(m).items()}
    d["document_id"] = str(doc_id) if doc_id else None
    return d


@router.get("/{year}/{month}")
def preview(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    try:
        m = service.compute(db, ctx.organization_id, year, month)
    except PostingError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    doc = service.existing(db, ctx.organization_id, year, month)
    return _out(m, doc.id if doc else None)


@router.post("/{year}/{month}/post")
def post(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    try:
        m, doc_id = service.post(db, ctx.organization_id, ctx.user.id, year, month)
    except PostingError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    write_audit(db, action="post", entity="documents", entity_id=doc_id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"it_park_tax": str(m.tax)})  # fmt: skip
    db.commit()
    return _out(m, doc_id)
