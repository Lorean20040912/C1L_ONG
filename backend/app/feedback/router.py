"""„Raportează o problemă”: orice utilizator trimite; administratorul și contabilul-șef văd lista și o bifează."""

import csv
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import ADMIN_ROLES, OrgContext, get_org_context
from app.auth.models import User
from app.core.db import get_db
from app.feedback.models import Feedback

router = APIRouter(prefix="/organizations/{organization_id}/feedback", tags=["observații"])
KINDS = {"problem": "Problemă", "idea": "Idee", "question": "Întrebare"}


class FeedbackIn(BaseModel):
    kind: str = Field(default="problem", pattern="^(problem|idea|question)$")
    screen: str | None = Field(default=None, max_length=200)
    text: str = Field(min_length=3, max_length=4000)


class FeedbackOut(BaseModel):
    id: uuid.UUID
    kind: str
    screen: str | None
    text: str
    status: str
    created_at: datetime
    author: str | None


def _rows(db: Session, ctx: OrgContext) -> list[FeedbackOut]:
    q = (select(Feedback, User.full_name, User.email).outerjoin(User, User.id == Feedback.user_id)
         .where(Feedback.organization_id == ctx.organization_id).order_by(Feedback.created_at.desc()).limit(1000))  # fmt: skip
    if ctx.role not in ADMIN_ROLES:
        q = q.where(Feedback.user_id == ctx.user.id)
    return [FeedbackOut(id=f.id, kind=f.kind, screen=f.screen, text=f.text, status=f.status, created_at=f.created_at,
                        author=name or email) for f, name, email in db.execute(q).all()]  # fmt: skip


@router.post("", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
def send(body: FeedbackIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    f = Feedback(organization_id=ctx.organization_id, user_id=ctx.user.id, kind=body.kind,
                 screen=(body.screen or "").strip()[:200] or None, text=body.text.strip())  # fmt: skip
    db.add(f)
    db.commit()
    db.refresh(f)
    return FeedbackOut(id=f.id, kind=f.kind, screen=f.screen, text=f.text, status=f.status, created_at=f.created_at,
                       author=ctx.user.full_name or ctx.user.email)  # fmt: skip


@router.get("", response_model=list[FeedbackOut])
def list_feedback(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _rows(db, ctx)


class StatusIn(BaseModel):
    status: str = Field(pattern="^(new|done)$")


@router.put("/{feedback_id}", response_model=FeedbackOut)
def set_status(feedback_id: uuid.UUID, body: StatusIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    f = db.get(Feedback, feedback_id)
    if f is None or f.organization_id != ctx.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Observația nu a fost găsită")
    f.status = body.status
    db.commit()
    return next(r for r in _rows(db, ctx) if r.id == f.id)


@router.get("/export.csv")
def export_csv(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    ctx.require(ADMIN_ROLES)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Data", "Autor", "Tip", "Ecran", "Text", "Stare"])
    for r in _rows(db, ctx):
        w.writerow([r.created_at.strftime("%d.%m.%Y %H:%M"), r.author, KINDS.get(r.kind, r.kind), r.screen or "", r.text,
                    "rezolvat" if r.status == "done" else "nou"])  # fmt: skip
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="observatii-testare.csv"'})
