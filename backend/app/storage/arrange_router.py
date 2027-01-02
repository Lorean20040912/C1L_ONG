"""Aranjarea originalelor pe proiecte (Drive / mapa locală / zip) și importul mapelor confirmative.
Sub `/organizations/{id}/storage/arrange` și `/organizations/{id}/storage/supporting`."""

import base64
import binascii
import uuid
import zipfile
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.documents.models import Document
from app.storage import arrange, service

router = APIRouter(prefix="/organizations/{organization_id}/storage", tags=["stocare externă"])
MAX_ZIP = 60 * 1024 * 1024


class ItemOut(BaseModel):
    document_id: uuid.UUID
    doc_number: str | None
    doc_date: date | None
    path: str
    current: str | None
    action: str


class ArrangeOut(BaseModel):
    connected: bool
    provider: str | None
    layout: str | None
    items: list[ItemOut]
    counts: dict
    applied: dict | None = None


def _conn(db: Session, org: uuid.UUID):
    return service.get_connection(db, org)


@router.get("/arrange/preview", response_model=ArrangeOut)
def arrange_preview(year: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ArrangeOut:
    """Ce s-ar muta / încărca (nu schimbă nimic)."""
    conn = _conn(db, ctx.organization_id)
    p = arrange.plan(db, ctx.organization_id, year, connected=conn is not None)
    return ArrangeOut(connected=conn is not None, provider=conn.provider if conn else None, layout=conn.layout if conn else None,
                      items=[ItemOut(**vars(i)) for i in p.items[:3000]], counts=p.counts)  # fmt: skip


@router.post("/arrange/apply", response_model=ArrangeOut)
def arrange_apply(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ArrangeOut:
    """Trece arhiva pe aranjarea pe proiecte și pune mutările / încărcările în coadă (de două ori = nimic nou)."""
    ctx.require(ADMIN_ROLES)
    conn = _conn(db, ctx.organization_id)
    if conn is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Drive-ul (sau mapa locală) nu e conectat; descărcați arhiva zip")
    applied = arrange.apply(db, ctx.organization_id, conn)
    write_audit(db, action="arrange", entity="storage_connections", entity_id=conn.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"layout": "project", **applied})  # fmt: skip
    db.commit()
    p = arrange.plan(db, ctx.organization_id, None)
    return ArrangeOut(connected=True, provider=conn.provider, layout=conn.layout, items=[ItemOut(**vars(i)) for i in p.items[:3000]],
                      counts=p.counts, applied=applied)  # fmt: skip


@router.get("/arrange/zip")
def arrange_zip(year: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Varianta locală: aceeași aranjare, ca arhivă zip."""
    ctx.require(POSTING_ROLES)
    data, _ = arrange.to_zip(db, ctx.organization_id, year)
    name = f"documente-pe-proiecte{'-' + str(year) if year else ''}.zip"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ─────────────────────────────── mape confirmative ───────────────────────────────


class ZipIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=4)


class MatchIn(BaseModel):
    path: str
    document_id: uuid.UUID


class ApplyIn(ZipIn):
    matches: list[MatchIn] = Field(min_length=1, max_length=2000)


class SuggestionOut(BaseModel):
    document_id: uuid.UUID
    label: str
    score: int
    reasons: list[str]
    has_original: bool


class FileOut(BaseModel):
    path: str
    size: int
    suggestions: list[SuggestionOut]


class SupportingOut(BaseModel):
    files: list[FileOut]


class ApplyRow(BaseModel):
    path: str
    document_id: uuid.UUID
    result: str


def _files(body: ZipIn) -> dict[str, bytes]:
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul nu este codificat corect") from None
    if not data or len(data) > MAX_ZIP:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Arhiva trebuie să aibă cel mult 60 MB")
    try:
        files = arrange.read_zip(data, body.file_name)
    except zipfile.BadZipFile:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Arhiva zip nu se poate deschide") from None
    if not files:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Arhiva nu are fișiere")
    return files


@router.post("/supporting/preview", response_model=SupportingOut)
def supporting_preview(body: ZipIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> SupportingOut:
    """Propunerile de potrivire fișier → document (nu salvează nimic)."""
    ctx.require(POSTING_ROLES)
    files = _files(body)
    found = arrange.match(db, ctx.organization_id, list(files))
    return SupportingOut(files=[FileOut(path=p, size=len(files[p]), suggestions=[SuggestionOut(**vars(c)) for c in found[p]]) for p in files])


@router.post("/supporting/apply", response_model=list[ApplyRow])
def supporting_apply(body: ApplyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[ApplyRow]:
    """Pune fișierele confirmate ca originale ale documentelor (arhiva se trimite din nou, cu alegerile)."""
    ctx.require(POSTING_ROLES)
    files = _files(body)
    out, used = [], set()
    for m in body.matches:
        if m.path not in files:
            out.append(ApplyRow(path=m.path, document_id=m.document_id, result="fișierul nu e în arhivă"))
            continue
        doc = db.scalar(select(Document).where(Document.id == m.document_id, Document.organization_id == ctx.organization_id))
        if doc is None:
            out.append(ApplyRow(path=m.path, document_id=m.document_id, result="documentul nu există"))
            continue
        if doc.id in used:
            out.append(ApplyRow(path=m.path, document_id=m.document_id, result="documentul are deja un fișier ales mai sus"))
            continue
        result = arrange.attach(db, doc, m.path, files[m.path])
        if result == "attached":
            used.add(doc.id)
            write_audit(db, action="create", entity="stored_files", entity_id=doc.id, organization_id=ctx.organization_id,
                        user_id=ctx.user.id, new_values={"document_id": str(doc.id), "file": m.path[-200:], "source": "mapă confirmativă"})  # fmt: skip
        out.append(ApplyRow(path=m.path, document_id=m.document_id, result="pus ca original" if result == "attached" else result))
    db.commit()
    return out
