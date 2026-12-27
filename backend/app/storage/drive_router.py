"""Google Drive din ecranul facturilor: răsfoirea oricărui folder, previzualizarea fișierului, preluarea fișierelor
alese ca documente scanate (citite apoi de AI) și alegerea folderului în care se salvează originalele."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.storage.base import StorageError
from app.storage.gdrive import PREVIEW_MIMES

router = APIRouter(prefix="/organizations/{organization_id}/drive", tags=["Google Drive"])

PREVIEW_MAX = 15 * 1024 * 1024
MIME_BY_EXT = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}


def _fail(exc: StorageError) -> HTTPException:
    msg = str(exc)
    if "invalid_grant" in msg or "401" in msg or "expired" in msg.lower():
        return HTTPException(status.HTTP_409_CONFLICT, "Accesul la Google Drive a expirat: apăsați „Reconectează Google Drive”")
    return HTTPException(status.HTTP_502_BAD_GATEWAY, msg)


def _drive(db: Session, ctx: OrgContext):
    from app.storage.gdrive import GoogleDriveStorage
    from app.storage.service import build_backend, get_connection

    conn = get_connection(db, ctx.organization_id, provider="google_drive")
    if conn is None or conn.provider != "google_drive":
        raise HTTPException(status.HTTP_409_CONFLICT, "Google Drive nu e conectat: apăsați „Conectează Google Drive”")
    if conn.auth_mode == "oauth" and not conn.credentials_enc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Reconectați Google Drive: apăsați „Conectează Google Drive”")
    try:
        backend = build_backend(conn)
    except StorageError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    if not isinstance(backend, GoogleDriveStorage) and not hasattr(backend, "browse"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Stocarea conectată nu este Google Drive")
    return conn, backend


@router.get("/status")
def drive_status(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    from app.core.config import get_settings
    from app.storage.service import get_connection

    conn = get_connection(db, ctx.organization_id, provider="google_drive")
    s = get_settings()
    ok = bool(conn and conn.provider == "google_drive" and (conn.auth_mode != "oauth" or conn.credentials_enc))
    return {"connected": ok, "oauth_ready": bool(s.google_oauth_client_id and s.google_oauth_client_secret),
            "save_folder": conn.root_path if conn else None, "provider": conn.provider if conn else None}  # fmt: skip


@router.get("/browse")
def browse(folder: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    conn, backend = _drive(db, ctx)
    try:
        out = backend.browse(folder)
    except StorageError as exc:
        raise _fail(exc) from None
    out["save_folder"] = conn.root_path or "root"
    return out


@router.get("/files/{file_id}")
def file_content(file_id: str, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Fișierul din Drive, pentru previzualizare în pagină (PDF / poză)."""
    _, backend = _drive(db, ctx)
    try:
        meta = backend.meta(file_id)
        if meta.get("mimeType") not in PREVIEW_MIMES:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Se previzualizează doar PDF, poze și XML")
        if int(meta.get("size") or 0) > PREVIEW_MAX:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Fișierul e prea mare pentru previzualizare")
        data = backend.download(file_id)
    except StorageError as exc:
        raise _fail(exc) from None
    return Response(content=data, media_type=meta.get("mimeType") or "application/octet-stream",
                    headers={"Cache-Control": "private, max-age=300"})  # fmt: skip


class ImportIn(BaseModel):
    file_ids: list[str] = Field(min_length=1, max_length=50)
    extract: bool = True


@router.post("/import")
def import_files(body: ImportIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Fișierele alese devin documente scanate (aceleași fișiere nu se iau de două ori) și se citesc cu AI.
    Originalele rămân unde sunt în Drive."""
    from app.ai.providers import AINotConfigured, get_invoice_reader
    from app.fix6.scans import create_scans, extract_fields, max_bytes, too_big
    from app.fix6.split import SplitError

    ctx.require(POSTING_ROLES)
    _, backend = _drive(db, ctx)
    try:
        # PDF-ul din scaner cu mai multe facturi se împarte (cu AI, dacă e configurat) și când citirea se cere separat
        split_reader = get_invoice_reader()
    except AINotConfigured:
        split_reader = None
    reader = split_reader if body.extract else None
    out = {"imported": 0, "recognized": 0, "duplicates": 0, "errors": [], "document_ids": [], "split": 0}
    for fid in dict.fromkeys(body.file_ids):
        try:
            meta = backend.meta(fid)
            name = (meta.get("name") or "fișier")[:200]
            mime = meta.get("mimeType") or MIME_BY_EXT.get(name.rsplit(".", 1)[-1].lower(), "")
            if mime not in MIME_BY_EXT.values():
                out["errors"].append(f"{name}: se preiau doar PDF, PNG sau JPEG")
                continue
            data = backend.download(fid)
        except StorageError as exc:
            out["errors"].append(f"{fid}: {exc}")
            continue
        if not data or len(data) > max_bytes(mime):
            out["errors"].append(f"{name}: {too_big(mime)}")
            continue
        warnings: list[str] = []
        try:
            docs = create_scans(db, ctx.organization_id, ctx.user.id, data, name, mime, keep_original=False,
                                reader=split_reader, warnings=warnings)  # fmt: skip
        except SplitError as exc:
            db.rollback()
            out["errors"].append(f"{name}: {exc}")
            continue
        out["errors"] += warnings
        if docs is None:
            out["duplicates"] += 1
            continue
        db.commit()
        out["imported"] += len(docs)
        out["split"] += len(docs) > 1
        for doc in docs:
            out["document_ids"].append(str(doc.id))
            out.setdefault("files", []).append({"id": fid, "name": doc.file_name, "document_id": str(doc.id)})
            if reader is not None:
                try:
                    extract_fields(doc.id, ctx, db, reader)
                    out["recognized"] += 1
                except HTTPException as exc:
                    db.rollback()
                    out["errors"].append(f"{doc.file_name}: {exc.detail}")
    db.commit()
    return out


class SaveFolderIn(BaseModel):
    folder_id: str = Field(min_length=1, max_length=200)


@router.put("/save-folder")
def save_folder(body: SaveFolderIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Folderul din Drive în care programul salvează originalele (pe organizație / an-lună)."""
    from app.audit.service import write_audit

    ctx.require(ADMIN_ROLES)
    conn, backend = _drive(db, ctx)
    if body.folder_id == "shared":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți un folder anume, nu lista „Partajate cu mine”")
    try:
        name = backend.browse(body.folder_id)["folder"]["name"]
    except StorageError as exc:
        raise _fail(exc) from None
    conn.root_path = None if body.folder_id == "root" else body.folder_id
    write_audit(db, action="update", entity="storage_connections", entity_id=conn.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"root_path": conn.root_path})  # fmt: skip
    db.commit()
    return {"save_folder": conn.root_path or "root", "name": name}



class SaveIn(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=100)
    folder_id: str | None = Field(default=None, max_length=200)  # gol = folderul de salvare ales


@router.post("/save")
def save_to_drive(body: SaveIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Copiază în Drive facturile alese: originalul scanat sau XML-ul din e-Factura, cu numele „data nr partener”."""
    import uuid as _uuid

    from sqlalchemy import select

    from app.catalogs.models import Counterparty
    from app.documents.models import Document
    from app.efactura.models import EfacturaMessage
    from app.fix6.models import ScannedFile

    ctx.require(POSTING_ROLES)
    conn, backend = _drive(db, ctx)
    folder = body.folder_id or conn.root_path or "root"
    if folder == "shared":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți un folder anume")
    out = {"saved": 0, "errors": [], "folder": folder}
    old_root = backend.root_id
    backend.root_id = folder
    try:
        for raw in dict.fromkeys(body.document_ids):
            try:
                did = _uuid.UUID(raw)
            except ValueError:
                continue
            doc = db.get(Document, did)
            if doc is None or doc.organization_id != ctx.organization_id:
                out["errors"].append(f"{raw}: nu există")
                continue
            cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
            stem = " ".join(x for x in [doc.doc_date.isoformat() if doc.doc_date else "", doc.doc_number or "", cp.name if cp else ""] if x)
            stem = "".join(ch for ch in stem if ch not in '\\/:*?"<>|')[:120] or "factura"
            sf = db.scalar(select(ScannedFile).where(ScannedFile.document_id == doc.id))
            msg = db.scalar(select(EfacturaMessage).where(EfacturaMessage.document_id == doc.id, EfacturaMessage.payload_xml.is_not(None)))
            if sf is not None and sf.content:
                ext = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}.get(doc.mime_type or "", "")
                data, mime, name = sf.content, doc.mime_type or "application/octet-stream", stem + ext
            elif msg is not None:
                data, mime, name = msg.payload_xml.encode(), "text/xml", stem + ".xml"
            else:
                out["errors"].append(f"{doc.doc_number or raw}: nu are fișier (nici scan, nici XML e-Factura)")
                continue
            try:
                backend.upload([], name, data, mime)
                out["saved"] += 1
            except StorageError as exc:
                out["errors"].append(f"{name}: {exc}")
    finally:
        backend.root_id = old_root
    return out


class UploadIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=4)
    mime_type: str | None = Field(default=None, max_length=100)
    folder_id: str | None = Field(default=None, max_length=200)  # gol = folderul de salvare ales


@router.post("/upload")
def upload_file(body: UploadIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Salvează în Drive un fișier făcut de program (raport, borderou, tabel), în mapa aleasă de utilizator."""
    import base64
    import binascii

    from app.storage.base import safe_name

    conn, backend = _drive(db, ctx)
    folder = body.folder_id or conn.root_path or "root"
    if folder == "shared":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți un folder anume")
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Conținut invalid") from None
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Fișierul depășește 50 MB")
    backend.root_id = folder
    try:
        ref = backend.upload([], safe_name(body.file_name, "document", 150), data, body.mime_type)
    except StorageError as exc:
        raise _fail(exc) from None
    return {"id": ref.remote_id, "url": ref.url, "folder": folder}
