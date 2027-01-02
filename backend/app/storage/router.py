"""Stocarea externă: configurare, stare, încărcare / redeschidere a originalelor. Sub `/organizations/{id}/storage`."""

import base64
import binascii
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.core.config import get_settings
from app.core.crypto import encrypt
from app.core.db import get_db
from app.documents.models import Document
from app.fix6.models import ScannedFile
from app.storage import service
from app.storage.base import StorageError
from app.storage.gdrive import service_account_from_env
from app.storage.models import StorageConnection, StoredFile

router = APIRouter(prefix="/organizations/{organization_id}/storage", tags=["stocare externă"])
MAX_BYTES = 10 * 1024 * 1024


class ConnectionIn(BaseModel):
    provider: str = Field(pattern="^(local|google_drive)$")
    name: str = Field(default="Stocare originale", min_length=1, max_length=100)
    root_path: str | None = Field(default=None, max_length=300)
    auth_mode: str | None = Field(default=None, pattern="^(service_account|oauth)$")
    is_active: bool = True
    refresh_token: str | None = Field(default=None, max_length=2000)  # doar scriere; gol = se păstrează cel vechi


class ConnectionOut(BaseModel):
    configured: bool
    id: uuid.UUID | None = None
    provider: str | None = None
    name: str | None = None
    root_path: str | None = None
    auth_mode: str | None = None
    is_active: bool = False
    has_refresh_token: bool = False
    last_check_at: datetime | None = None
    last_check_ok: bool | None = None
    last_check_message: str | None = None
    last_sync_at: datetime | None = None
    env: dict
    counts: dict


class FileOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID | None
    bank_import_id: uuid.UUID | None
    file_name: str | None
    status: str
    attempts: int
    last_error: str | None
    remote_url: str | None
    remote_path: str | None
    desired_path: str | None
    uploaded_at: datetime | None
    updated_at: datetime | None


class OriginalIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=200)
    mime_type: str = Field(default="application/octet-stream", max_length=100)
    content_base64: str = Field(min_length=4)


def _env() -> dict:
    s = get_settings()
    try:
        sa = service_account_from_env() is not None
    except StorageError:
        sa = False
    return {
        "local_available": bool(s.storage_local_root), "service_account_configured": sa,
        "oauth_client_configured": bool(s.google_oauth_client_id and s.google_oauth_client_secret),
    }  # fmt: skip


def _counts(db: Session, org: uuid.UUID) -> dict:
    rows = dict(db.execute(select(StoredFile.status, func.count()).where(StoredFile.organization_id == org).group_by(StoredFile.status)).all())
    return {k: int(rows.get(k, 0)) for k in ("pending", "uploaded", "error")}


def _conn_out(db: Session, org: uuid.UUID) -> ConnectionOut:
    c = service.get_connection(db, org, only_active=False)
    base = dict(env=_env(), counts=_counts(db, org))
    if c is None:
        return ConnectionOut(configured=False, **base)
    return ConnectionOut(
        configured=True, id=c.id, provider=c.provider, name=c.name, root_path=c.root_path, auth_mode=c.auth_mode,
        is_active=c.is_active, has_refresh_token=bool(c.credentials_enc), last_check_at=c.last_check_at,
        last_check_ok=c.last_check_ok, last_check_message=c.last_check_message, last_sync_at=c.last_sync_at, **base,
    )  # fmt: skip


def _file(db: Session, ctx: OrgContext, file_id: uuid.UUID) -> StoredFile:
    sf = db.scalar(select(StoredFile).where(StoredFile.id == file_id, StoredFile.organization_id == ctx.organization_id))
    if sf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fișierul nu a fost găsit")
    return sf


def _doc(db: Session, ctx: OrgContext, doc_id: uuid.UUID) -> Document:
    doc = db.scalar(select(Document).where(Document.id == doc_id, Document.organization_id == ctx.organization_id))
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu a fost găsit")
    return doc


@router.get("/connection", response_model=ConnectionOut)
def get_connection(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    return _conn_out(db, ctx.organization_id)


@router.put("/connection", response_model=ConnectionOut)
def put_connection(body: ConnectionIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    if body.provider == "google_drive" and not body.auth_mode:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți modul de autentificare Google (cont de serviciu sau OAuth)")
    # un rând pe furnizor: alegerea „mapă pe calculator” nu șterge conexiunea Google Drive (rămâne pentru răsfoire / salvare)
    c = service.get_connection(db, ctx.organization_id, only_active=False, provider=body.provider)
    old = None
    for other in db.scalars(select(StorageConnection).where(StorageConnection.organization_id == ctx.organization_id)):
        other.is_default = other is c
    if c is None:
        c = StorageConnection(organization_id=ctx.organization_id, provider=body.provider, name=body.name, is_default=True, owner_user_id=ctx.user.id)
        db.add(c)
    else:
        old = {"provider": c.provider, "root_path": c.root_path, "auth_mode": c.auth_mode, "is_active": c.is_active}
    c.provider, c.name, c.root_path, c.is_active = body.provider, body.name, (body.root_path or "").strip() or None, body.is_active
    c.auth_mode = body.auth_mode if body.provider == "google_drive" else None
    if body.refresh_token and body.provider == "google_drive":
        c.credentials_enc = encrypt(body.refresh_token.strip())
    c.last_check_at = c.last_check_ok = c.last_check_message = None  # configurația s-a schimbat: se verifică din nou
    db.flush()
    write_audit(db, action="update" if old else "create", entity="storage_connections", entity_id=c.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values=old, new_values={"provider": c.provider, "root_path": c.root_path, "auth_mode": c.auth_mode,
                "is_active": c.is_active, "refresh_token": "schimbat" if body.refresh_token else None})  # fmt: skip
    db.commit()
    return _conn_out(db, ctx.organization_id)


@router.post("/connection/check", response_model=ConnectionOut)
def check_connection(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    c = service.get_connection(db, ctx.organization_id, only_active=False)
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Stocarea nu este configurată")
    try:
        msg, ok = service.build_backend(c).check(), True
    except StorageError as exc:
        msg, ok = str(exc), False
    c.last_check_at, c.last_check_ok, c.last_check_message = datetime.now(timezone.utc), ok, msg
    write_audit(db, action="check", entity="storage_connections", entity_id=c.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"ok": ok})  # fmt: skip
    db.commit()
    return _conn_out(db, ctx.organization_id)


@router.get("/files", response_model=list[FileOut])
def list_files(status_filter: str | None = None, limit: int = 200, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(StoredFile).where(StoredFile.organization_id == ctx.organization_id)
    if status_filter:
        q = q.where(StoredFile.status == status_filter)
    rows = db.scalars(q.order_by(StoredFile.updated_at.desc()).limit(max(1, min(limit, 500))))
    return [FileOut.model_validate(r, from_attributes=True) for r in rows]


def _requeue(db: Session, sf: StoredFile) -> None:
    sf.status, sf.last_error, sf.attempts = "pending", None, 0
    sf.updated_at = datetime.now(timezone.utc)
    service.queue_upload(db, sf.id)


@router.post("/files/{file_id}/retry", response_model=FileOut)
def retry_file(file_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    sf = _file(db, ctx, file_id)
    _requeue(db, sf)
    write_audit(db, action="retry", entity="stored_files", entity_id=sf.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return FileOut.model_validate(sf, from_attributes=True)


@router.post("/retry-failed")
def retry_failed(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    rows = list(db.scalars(select(StoredFile).where(StoredFile.organization_id == ctx.organization_id, StoredFile.status == "error")))
    for sf in rows:
        _requeue(db, sf)
    write_audit(db, action="retry", entity="stored_files", organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"count": len(rows)})
    db.commit()
    return {"requeued": len(rows)}


@router.post("/backfill")
def backfill(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Pune la încărcare scanurile existente care nu au încă fișier în stocare (după configurarea stocării)."""
    ctx.require(ADMIN_ROLES)
    if service.get_connection(db, ctx.organization_id) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Configurați și activați mai întâi stocarea externă")
    docs = db.scalars(
        select(Document).where(
            Document.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True),
            exists().where(ScannedFile.document_id == Document.id),
            ~exists().where(StoredFile.document_id == Document.id),
        ).limit(2000)
    )  # fmt: skip
    n = 0
    for d in docs:
        sf = db.get(ScannedFile, d.id)
        if service.register_document(db, d, sf.content):
            n += 1
    write_audit(db, action="backfill", entity="stored_files", organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"count": n})
    db.commit()
    return {"queued": n}


@router.post("/resync-paths")
def resync_paths(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Recalculează calea tuturor originalelor (grant / linie schimbate) și pune mutările în coadă."""
    ctx.require(ADMIN_ROLES)
    n = service.reconcile_org(db, ctx.organization_id)
    db.commit()
    return {"changed": n}


@router.post("/documents/{document_id}/original", response_model=FileOut, status_code=201)
def attach_original(document_id: uuid.UUID, body: OriginalIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Atașează originalul unui document existent (factură, ordin de plată etc.) și îl pune la încărcare."""
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, document_id)
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul nu este codificat corect") from None
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul trebuie să aibă între 1 octet și 10 MB")
    if service.get_connection(db, ctx.organization_id) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Stocarea externă nu este configurată sau este dezactivată")
    prev = db.scalar(select(StoredFile).where(StoredFile.document_id == doc.id))
    if prev is not None and "xml" not in (prev.mime_type or ""):
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul are deja un original în stocare")
    if prev is not None:  # e-Factura: XML-ul arhivat rămâne în stocare; originalul documentului devine scanul atașat
        prev.content, prev.file_name, prev.mime_type, prev.size_bytes = data, body.file_name, body.mime_type, len(data)
        prev.remote_id = prev.remote_url = prev.remote_path = None
        prev.status, prev.last_error, prev.attempts = "pending", None, 0
        db.flush()
        service.queue_upload(db, prev.id)
        sf = prev
    else:
        sf = service.register_document(db, doc, data, body.file_name, body.mime_type)
    write_audit(db, action="create", entity="stored_files", entity_id=sf.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"document_id": str(doc.id), "file": body.file_name})  # fmt: skip
    db.commit()
    return FileOut.model_validate(sf, from_attributes=True)


@router.get("/documents/{document_id}/original", response_model=FileOut | None)
def document_original(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Originalul documentului; `null` dacă nu are (cazul obișnuit — nu e o eroare)."""
    _doc(db, ctx, document_id)
    sf = db.scalar(select(StoredFile).where(StoredFile.document_id == document_id, StoredFile.organization_id == ctx.organization_id))
    return FileOut.model_validate(sf, from_attributes=True) if sf else None


@router.get("/files/{file_id}/content")
def file_content(file_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Conținutul originalului, pentru stocările fără link (folder local) sau cât timp încărcarea e în așteptare."""
    sf = _file(db, ctx, file_id)
    data = sf.content
    if data is None and sf.remote_id:
        c = db.get(StorageConnection, sf.connection_id) if sf.connection_id else None
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Conexiunea de stocare nu mai există")
        try:
            data = service.build_backend(c).download(sf.remote_id)
        except StorageError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conținutul nu este disponibil")
    return Response(data, media_type=sf.mime_type or "application/octet-stream", headers={"Content-Disposition": f'inline; filename="{sf.id}"'})


# ───────────── „Conectează contul Google” (OAuth, fără copiat de token-uri) ─────────────

oauth_router = APIRouter(prefix="/storage/google", tags=["stocare externă"])


def _redirect_uri() -> str:
    return get_settings().app_base_url.rstrip("/") + "/api/storage/google/callback"


@router.get("/google/authorize")
def google_authorize(ctx: OrgContext = Depends(get_org_context)) -> dict:
    """Adresa paginii Google de consimțământ; după acceptare Google readuce utilizatorul pe `/storage/google/callback`."""
    import time
    import urllib.parse

    import jwt

    from app.storage.gdrive import SCOPE

    ctx.require(ADMIN_ROLES)
    s = get_settings()
    if not (s.google_oauth_client_id and s.google_oauth_client_secret):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Serverul nu are GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET")
    state = jwt.encode({"org": str(ctx.organization_id), "uid": str(ctx.user.id), "exp": int(time.time()) + 900}, s.jwt_secret, algorithm=s.jwt_algorithm)
    q = urllib.parse.urlencode({"client_id": s.google_oauth_client_id, "redirect_uri": _redirect_uri(), "response_type": "code", "scope": SCOPE,
                                "access_type": "offline", "prompt": "consent", "state": state})
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + q}


@oauth_router.get("/callback")
def google_callback(code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)) -> Response:
    import json
    import urllib.error
    import urllib.parse
    import urllib.request

    import jwt

    from app.storage.gdrive import TOKEN_URI

    s = get_settings()
    back = s.app_base_url.rstrip("/") + "/"
    try:
        st = jwt.decode(state, s.jwt_secret, algorithms=[s.jwt_algorithm])
    except jwt.PyJWTError:
        return Response("Cerere invalidă sau expirată. Reîncercați din aplicație.", status_code=400)
    if error or not code:
        return Response(status_code=303, headers={"Location": back + "?google=refuzat"})
    form = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "redirect_uri": _redirect_uri(),
                                   "client_id": s.google_oauth_client_id, "client_secret": s.google_oauth_client_secret}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(TOKEN_URI, data=form, method="POST"), timeout=30) as r:  # noqa: S310
            tok = json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError):
        return Response(status_code=303, headers={"Location": back + "?google=eroare"})
    refresh = tok.get("refresh_token")
    if not refresh:
        return Response(status_code=303, headers={"Location": back + "?google=fara-token"})
    org = uuid.UUID(st["org"])
    c = service.get_connection(db, org, only_active=False, provider="google_drive")
    if c is None:
        first = service.get_connection(db, org, only_active=False) is None
        c = StorageConnection(organization_id=org, provider="google_drive", name="Google Drive", is_default=first, owner_user_id=uuid.UUID(st["uid"]))
        db.add(c)
    c.provider, c.auth_mode, c.is_active = "google_drive", "oauth", True
    c.credentials_enc = encrypt(refresh)
    c.last_check_at = c.last_check_ok = c.last_check_message = None
    db.flush()
    write_audit(db, action="update", entity="storage_connections", entity_id=c.id, organization_id=org, user_id=uuid.UUID(st["uid"]),
                old_values=None, new_values={"provider": "google_drive", "auth_mode": "oauth", "refresh_token": "conectat prin Google"})
    db.commit()
    return Response(status_code=303, headers={"Location": back + "?google=conectat"})


class PayrollArchiveIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


@router.post("/archive-payroll")
def archive_payroll(body: PayrollArchiveIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Pune acum în arhivă borderoul de calcul al lunii (automat se pune la plata salariului)."""
    from app.storage.jobs import archive_payroll as run

    ctx.require(POSTING_ROLES)
    try:
        path = run(db, ctx.organization_id, body.year, body.month)
    except StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    except Exception:  # noqa: BLE001 - luna fără salarii calculate
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna nu are salarii calculate") from None
    if path is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Alegeți întâi unde se păstrează documentele")
    return {"path": path}
