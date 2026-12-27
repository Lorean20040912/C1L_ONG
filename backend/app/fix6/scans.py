"""Documente scanate: încărcare, recunoaștere AI a câmpurilor, verificare și validare de către contabil."""

import base64
import binascii
import hashlib
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.ai.providers import AIError, AINotConfigured, InvoiceReader, get_invoice_reader
from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Counterparty
from app.core.db import get_db
from app.core.enums import DocumentStatus, DocumentType
from app.documents.duplicates import PURCHASE_TYPES, duplicate_invoice, duplicate_message
from app.documents.models import Document, Invoice
from app.fix6.models import DocumentSource, ScannedFile
from app.storage.service import reconcile_document, register_document

router = APIRouter(prefix="/organizations/{organization_id}/scanned-documents", tags=["documente scanate"])

MAX_BYTES = 10 * 1024 * 1024  # poze
MAX_PDF_BYTES = 50 * 1024 * 1024  # PDF: pachetul din scaner cu zeci sau sute de facturi
MIME = {"application/pdf", "image/png", "image/jpeg"}


def max_bytes(mime: str | None) -> int:
    return MAX_PDF_BYTES if mime == "application/pdf" else MAX_BYTES


def too_big(mime: str | None) -> str:
    return "fișier gol sau peste " + ("50 MB" if mime == "application/pdf" else "10 MB (pozele; PDF-urile până la 50 MB)")


def optional_reader() -> InvoiceReader | None:
    """Furnizorul AI pentru împărțirea PDF-urilor mari; None dacă AI nu e configurat (încărcarea merge și fără)."""
    try:
        return get_invoice_reader()
    except AINotConfigured:
        return None

def invoice_reader() -> InvoiceReader:
    """Furnizorul AI ales prin `AI_PROVIDER` (anthropic / azure_openai / azure_docint)."""
    try:
        return get_invoice_reader()
    except AINotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None


class ScanOut(BaseModel):
    id: uuid.UUID
    file_name: str | None
    mime_type: str | None
    status: DocumentStatus
    type: DocumentType | None
    counterparty_id: uuid.UUID | None
    counterparty: str | None
    doc_number: str | None
    doc_date: date | None
    total_amount: Decimal | None
    currency: str | None
    source_id: uuid.UUID | None
    ai_fields: dict | None
    ai_at: datetime | None
    is_posted: bool
    # furnizorul citit de AI care nu există încă în catalog: se propune adăugarea lui
    new_supplier: dict | None = None
    # PDF-ul cu mai multe facturi împărțit la încărcare: documentele create, în ordinea paginilor (primul = acesta)
    parts: list[uuid.UUID] | None = None
    split_warning: str | None = None


class ScanIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=200)
    mime_type: str
    content_base64: str = Field(min_length=4)
    source_id: uuid.UUID | None = None


class ScanPatch(BaseModel):
    type: DocumentType | None = None
    counterparty_id: uuid.UUID | None = None
    doc_number: str | None = None
    doc_date: date | None = None
    total_amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)


SERIES_RE = re.compile(r"([A-Za-zĂÂÎȘȚăâîșțŞşŢţ]+)[\s\-/№.]*(\d.*)")


def split_number(text: str | None) -> tuple[str | None, str | None]:
    """„EAA 1234567” → („EAA”, „1234567”): pe factura din Moldova seria (literele) stă înaintea numărului."""
    t = (text or "").strip()
    m = SERIES_RE.fullmatch(t)
    return (m.group(1).upper(), m.group(2).strip()) if m else (None, t or None)


def full_number(series: str | None, number: str | None) -> str | None:
    """Seria și numărul împreună, cum sunt tipărite pe factură (fără a dubla seria deja lipită)."""
    if not number:
        return number
    return f"{series}{number}" if series and not number.upper().startswith(series.upper()) else number


def scan_series(fields: dict | None) -> str | None:
    """Seria facturii: cea scrisă de contabil („series_set”), altfel cea citită de AI."""
    f = fields or {}
    return (f.get("series_set") or None) if "series_set" in f else f.get("series")


def _out(db: Session, doc: Document) -> ScanOut:
    sf = db.get(ScannedFile, doc.id)
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    return ScanOut(
        id=doc.id, file_name=doc.file_name, mime_type=doc.mime_type, status=doc.status, type=doc.type,
        counterparty_id=doc.counterparty_id, counterparty=cp.name if cp else None,
        doc_number=full_number(scan_series(sf.ai_fields if sf else None), doc.doc_number),
        doc_date=doc.doc_date, total_amount=doc.total_amount, currency=doc.currency,
        source_id=sf.source_id if sf else None, ai_fields=sf.ai_fields if sf else None, ai_at=sf.ai_at if sf else None,
        is_posted=bool(doc.is_posted), new_supplier=_new_supplier(doc, sf),
    )  # fmt: skip


def _new_supplier(doc: Document, sf) -> dict | None:
    f = (sf.ai_fields or {}) if sf else {}
    if doc.counterparty_id or not f.get("supplier_name"):
        return None
    return {"name": f["supplier_name"], "idno": f.get("supplier_idno")}


class SupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    idno: str | None = Field(default=None, pattern=r"^\d{13}$")


@router.post("/{doc_id}/create-supplier", response_model=ScanOut)
def create_supplier(doc_id: uuid.UUID, body: SupplierIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Adaugă în catalog furnizorul nou citit de AI (după verificarea denumirii și a IDNO) și îl pune pe document."""
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    cp = None
    if body.idno:
        cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == ctx.organization_id, Counterparty.idno == body.idno))
    if cp is None:
        sf = db.get(ScannedFile, doc.id)
        vat = re.sub(r"\D", "", str(((sf.ai_fields or {}) if sf else {}).get("supplier_vat_code") or ""))
        cp = Counterparty(organization_id=ctx.organization_id, name=body.name.replace('\\"', '"').strip(), idno=body.idno, kind="supplier",
                          is_resident=True, country="MD", vat_code=vat if len(vat) == 7 else None)  # fmt: skip
        db.add(cp)
        db.flush()
        write_audit(db, action="create", entity="counterparties", entity_id=cp.id, organization_id=ctx.organization_id,
                    user_id=ctx.user.id, new_values={"name": cp.name, "idno": cp.idno, "source": "scan"})  # fmt: skip
    doc.counterparty_id = cp.id
    db.commit()
    return _out(db, doc)


def _doc(db: Session, ctx: OrgContext, doc_id: uuid.UUID, lock: bool = False) -> Document:
    q = select(Document).where(Document.id == doc_id, Document.organization_id == ctx.organization_id,
                               exists().where(ScannedFile.document_id == Document.id))  # fmt: skip
    doc = db.scalar(q.with_for_update() if lock else q)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul scanat nu a fost găsit")
    return doc


@router.get("", response_model=list[ScanOut])
def list_scans(status_filter: DocumentStatus | None = None, ctx: OrgContext = Depends(get_org_context),
               db: Session = Depends(get_db)):  # fmt: skip
    q = (select(Document)
         .where(Document.organization_id == ctx.organization_id, Document.deletion_mark.is_not(True),
                exists().where(ScannedFile.document_id == Document.id))
         .order_by(Document.created_at.desc()).limit(500))  # fmt: skip
    if status_filter:
        q = q.where(Document.status == status_filter)
    return [_out(db, d) for d in db.scalars(q)]


@router.post("", response_model=ScanOut, status_code=201)
def upload_scan(body: ScanIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db),
                reader: InvoiceReader | None = Depends(optional_reader)):  # fmt: skip
    """Încărcarea unui scan. PDF-ul cu mai multe facturi se împarte în câte un document pe factură („parts”);
    recunoașterea fiecăruia se cere apoi separat (/extract)."""
    ctx.require(POSTING_ROLES)
    if body.mime_type not in MIME:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Se acceptă doar PDF, PNG sau JPEG")
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul nu este codificat corect") from None
    if not data or len(data) > max_bytes(body.mime_type):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul trebuie să aibă între 1 octet și " +
                            ("50 MB" if body.mime_type == "application/pdf" else "10 MB (PDF-urile până la 50 MB)"))  # fmt: skip
    if body.source_id and db.scalar(select(DocumentSource.id).where(DocumentSource.id == body.source_id,
                                    DocumentSource.organization_id == ctx.organization_id)) is None:  # fmt: skip
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Sursa nu aparține organizației")
    from app.fix6.split import SplitAIError, SplitError

    warnings: list[str] = []
    try:
        docs = create_scans(db, ctx.organization_id, ctx.user.id, data, body.file_name, body.mime_type, body.source_id,
                            reader=reader, warnings=warnings)  # fmt: skip
    except SplitAIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"PDF-ul nu a putut fi împărțit în facturi: {exc} Încercați mai târziu.") from None
    except SplitError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    if docs is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Acest fișier a fost deja încărcat")
    db.commit()
    out = _out(db, docs[0])
    if len(docs) > 1:
        out.parts = [d.id for d in docs]
    out.split_warning = "; ".join(warnings) or None
    return out


def _known(db: Session, org_id: uuid.UUID, digest: str) -> bool:
    return db.scalar(select(Document.id).where(Document.organization_id == org_id, Document.sha256 == digest)) is not None


def create_scans(db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None, data: bytes, file_name: str, mime: str,
                 source_id: uuid.UUID | None = None, *, keep_original: bool = True, reader=None,
                 note: str | None = None, warnings: list[str] | None = None) -> list[Document] | None:  # fmt: skip
    """Documentele scanate din fișier: unul, sau câte unul pe factură dacă PDF-ul are mai multe (vezi `split_pdf`).
    None dacă același fișier (după conținut) a fost deja încărcat — verificat înainte de împărțire, ca reîncărcarea să
    nu consume cereri AI. Toate părțile intră în aceeași tranzacție (fără commit), ca să nu rămână un pachet pe jumătate.
    Primul document poartă amprenta fișierului întreg; celelalte, amprenta fișierului + paginile lor.
    `SplitError` (din `split_pdf`) trece mai departe: nu s-a salvat nimic."""
    from datetime import timedelta

    from app.fix6.split import part_name, split_pdf

    digest = hashlib.sha256(data).hexdigest()
    if _known(db, org_id, digest):
        return None
    parts = split_pdf(data, reader, mime)
    split = len(parts) > 1
    loose = [p.pages[0] for p in parts if p.ungrouped]
    if split and loose and warnings is not None:
        warnings.append(f"„{file_name}”: paginile de la {loose[0] + 1} nu au putut fi grupate pe facturi (AI-ul nu a "
                        "răspuns): fiecare e un document separat, verificați-le")  # fmt: skip
    docs = []
    for k, part in enumerate(parts):
        sha = digest if k == 0 else hashlib.sha256(f"{digest}:{','.join(map(str, part.pages))}".encode()).hexdigest()
        if k and _known(db, org_id, sha):
            continue
        name = part_name(file_name, k + 1, part.pages) if split else file_name
        content = part.data if split else data
        # ordinea din listă (cele mai noi întâi) = ordinea facturilor din pachet
        doc = Document(organization_id=org_id, type=DocumentType.other, status=DocumentStatus.new, file_name=name[:200],
                       mime_type=mime, sha256=sha, uploaded_by=user_id,
                       **({"created_at": func.now() - timedelta(milliseconds=k)} if split else {}))  # fmt: skip
        db.add(doc)
        db.flush()
        part_note = f"din „{file_name}”, pag. {part.pages[0] + 1}-{part.pages[-1] + 1} din pachet" if split else None
        db.add(ScannedFile(document_id=doc.id, organization_id=org_id, source_id=source_id, content=content,
                           note="; ".join(x for x in (note, part_note) if x) or None))  # fmt: skip
        db.flush()
        if keep_original:
            register_document(db, doc, content, doc.file_name, mime)  # originalul pleacă în stocarea externă (dacă e configurată)
        write_audit(db, action="create", entity="scanned_documents", entity_id=doc.id, organization_id=org_id,
                    user_id=user_id, new_values={"file": doc.file_name, **({"pages": [p + 1 for p in part.pages]} if split else {})})  # fmt: skip
        docs.append(doc)
    return docs


INBOX = ["De încărcat"]  # folderul din Drive (sau din folderul local) unde se pun facturile scanate, pe luni sau grămadă
DONE = "Preluate"
EXT_MIME = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
INBOX_BATCH = 25  # câte facturi la o apăsare (cota zilnică a AI-ului gratuit); fișierul început se termină


@router.post("/drive-inbox")
def drive_inbox(extract: bool = True, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Preia facturile scanate din folderul „De încărcat” al stocării organizației (Google Drive sau folder local):
    fiecare PDF / poză devine document scanat și, dacă AI e configurat, se recunoaște imediat. Originalul se mută în
    „De încărcat/Preluate/<subfolderul lui>”, ca să nu se ia de două ori; duplicatele (același conținut) se sar."""
    from app.storage.base import StorageError
    from app.storage.service import build_backend, get_connection

    ctx.require(POSTING_ROLES)
    conn = get_connection(db, ctx.organization_id, provider="google_drive")
    if conn is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Conectați întâi Google Drive la Administrare → Stocare originale")
    try:
        backend = build_backend(conn)
        files = backend.list_files(INBOX, skip=DONE)
    except StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    from app.fix6.split import SplitError

    try:
        split_reader = get_invoice_reader()  # și pentru împărțirea PDF-urilor cu mai multe facturi
    except AINotConfigured:
        split_reader = None
    reader = split_reader if extract else None
    out = {"found": len(files), "imported": 0, "recognized": 0, "duplicates": 0, "skipped": [], "errors": [], "left": 0,
           "files": 0, "split": 0, "document_ids": []}
    todo = []
    for rid, rel in files:
        ext = "." + rel.rsplit(".", 1)[-1].lower() if "." in rel else ""
        if ext not in EXT_MIME:
            out["skipped"].append(rel)
        else:
            todo.append((rid, rel, EXT_MIME[ext]))
    # cota pe apăsare se numără în facturi (un PDF din scaner poate avea zeci): fișierul început se termină,
    # după atingerea pragului nu se mai ia altul
    done = 0
    ai_error = None
    ai_fails = 0  # erori AI la rând: după două, restul rămân de citit (cota s-a terminat / serviciul e căzut)
    for rid, rel, mime in todo:
        if out["imported"] >= INBOX_BATCH:
            break
        done += 1
        folder, _, name = rel.rpartition("/")
        try:
            data = backend.download(rid)
            if not data or len(data) > max_bytes(mime):
                out["errors"].append(f"{rel}: {too_big(mime)}")
                continue
            # originalul e deja în Drive
            warnings: list[str] = []
            try:
                docs = create_scans(db, ctx.organization_id, ctx.user.id, data, name[:200], mime, keep_original=False,
                                    reader=split_reader, warnings=warnings)  # fmt: skip
            except SplitError as exc:
                db.rollback()
                out["errors"].append(f"{rel}: {exc}")  # fișierul rămâne în „De încărcat”, se reia data viitoare
                continue
            out["errors"] += warnings
            if docs is None:
                out["duplicates"] += 1
            else:
                db.commit()
                out["files"] += 1
                out["imported"] += len(docs)
                out["split"] += len(docs) > 1
                out["document_ids"] += [str(d.id) for d in docs]
                for doc in docs:
                    if reader is None or ai_error:
                        continue
                    try:
                        extract_fields(doc.id, ctx, db, reader)
                        out["recognized"] += 1
                        ai_fails = 0
                    except HTTPException as exc:
                        db.rollback()
                        out["errors"].append(f"{doc.file_name}: {exc.detail}")
                        ai_fails = ai_fails + 1 if exc.status_code == status.HTTP_502_BAD_GATEWAY else 0
                        if ai_fails >= 2:
                            ai_error = str(exc.detail)
            backend.move(rid, [*INBOX, DONE, *(folder.split("/") if folder else [])], name)
        except StorageError as exc:
            db.rollback()
            out["errors"].append(f"{rel}: {exc}")
    if ai_error:
        out["errors"].append("AI-ul nu mai răspunde: documentele rămase se citesc din listă („Citește cu AI”).")
    out["left"] = len(todo) - done
    db.commit()
    return out


@router.get("/{doc_id}", response_model=ScanOut)
def get_scan(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> ScanOut:
    """Un document scanat (pentru verificarea facturilor chiar în fereastra Google Drive / mape locale)."""
    return _out(db, _doc(db, ctx, doc_id))


@router.get("/{doc_id}/file")
def scan_file(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    doc = _doc(db, ctx, doc_id)
    sf = db.get(ScannedFile, doc.id)
    return Response(sf.content, media_type=doc.mime_type or "application/octet-stream",
                    headers={"Content-Disposition": f'inline; filename="{doc.id}"'})  # fmt: skip


@router.post("/{doc_id}/extract", response_model=ScanOut)
def extract_fields(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db),
                   reader: InvoiceReader = Depends(invoice_reader)):  # fmt: skip
    """Recunoașterea AI: completează doar câmpurile goale; contabilul le verifică înainte de validare."""
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    if doc.status in (DocumentStatus.validated, DocumentStatus.rejected):
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul validat sau respins nu se mai recunoaște")
    sf = db.get(ScannedFile, doc.id)
    try:
        raw = reader.read(sf.content, doc.mime_type or "application/octet-stream")
    except AIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    if not raw:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "AI nu a putut citi documentul; completați manual")
    from app.ai.invoice_lines import normalize_fields

    fields = normalize_fields({k: v for k, v in raw.items() if v not in (None, "")})
    prev = sf.ai_fields or {}
    # la o nouă citire, valorile puse anterior tot de AI (necorectate de om) se înlocuiesc
    if doc.currency and doc.currency == prev.get("currency"):
        doc.currency = None
    if doc.doc_date and str(doc.doc_date) == str(prev.get("doc_date")):
        doc.doc_date = None
    sf.ai_fields = {**fields, "series_set": prev["series_set"]} if "series_set" in prev else fields  # seria scrisă de om rămâne
    sf.ai_at = datetime.now(timezone.utc)
    if not doc.doc_number and fields.get("doc_number"):
        doc.doc_number = str(fields["doc_number"])[:50]
    if not doc.doc_date and fields.get("doc_date"):
        try:
            doc.doc_date = date.fromisoformat(str(fields["doc_date"]))
        except ValueError:
            pass
    if doc.total_amount is None and isinstance(fields.get("total_amount"), (int, float)) and fields["total_amount"] > 0:
        doc.total_amount = Decimal(str(fields["total_amount"])).quantize(Decimal("0.01"))
    if not doc.currency and isinstance(fields.get("currency"), str) and len(fields["currency"]) == 3:
        doc.currency = fields["currency"].upper()
    if doc.type == DocumentType.other and fields.get("document_type") in {t.value for t in DocumentType}:
        doc.type = DocumentType(fields["document_type"])
    if not doc.counterparty_id and fields.get("supplier_idno"):
        doc.counterparty_id = db.scalar(select(Counterparty.id).where(
            Counterparty.organization_id == ctx.organization_id, Counterparty.idno == str(fields["supplier_idno"])))  # fmt: skip
    if not doc.counterparty_id and fields.get("supplier_name") and not fields.get("supplier_idno"):
        doc.counterparty_id = db.scalar(select(Counterparty.id).where(
            Counterparty.organization_id == ctx.organization_id,
            func.lower(Counterparty.name) == str(fields["supplier_name"]).strip().lower()).limit(1))  # fmt: skip
    doc.status = DocumentStatus.to_review
    write_audit(db, action="update", entity="scanned_documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"ai_fields": sorted(fields)})  # fmt: skip
    db.commit()
    return _out(db, doc)


@router.patch("/{doc_id}", response_model=ScanOut)
def patch_scan(doc_id: uuid.UUID, body: ScanPatch, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    if doc.status == DocumentStatus.validated:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul validat nu se mai modifică; redeschideți-l")
    changes = body.model_dump(exclude_unset=True)
    cp_id = changes.get("counterparty_id")
    if cp_id and db.scalar(select(Counterparty.id).where(Counterparty.id == cp_id, Counterparty.organization_id == ctx.organization_id)) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Contrapartida nu aparține organizației")
    if "doc_number" in changes:
        # contabilul scrie numărul cum e pe factură („EAA1234567”): seria se păstrează separat, pentru registrul TVA
        series, changes["doc_number"] = split_number(changes["doc_number"])
        sf = db.get(ScannedFile, doc.id)
        if sf is not None:
            sf.ai_fields = {**(sf.ai_fields or {}), "series_set": series or ""}
    for k, v in changes.items():
        setattr(doc, k, v.upper() if k == "currency" and v else v)
    _refuse_duplicate(db, doc)
    if doc.status in (DocumentStatus.new, DocumentStatus.rejected):
        doc.status = DocumentStatus.to_review
    reconcile_document(db, doc.id)  # tipul / data / numărul schimbă numele și luna fișierului din stocare
    db.commit()
    return _out(db, doc)


class LineKindIn(BaseModel):
    index: int | None = Field(default=None, ge=0, le=999)
    indexes: list[int] = Field(default_factory=list, max_length=500)  # mai multe rânduri bifate odată
    kind: str | None = None  # None: înapoi la propunerea programului
    group: str = Field(default="lines", pattern=r"^(lines|vat|kind)$")


@router.get("/{doc_id}/line-kinds")
def line_kinds(doc_id: uuid.UUID, group: str = "lines", ctx: OrgContext = Depends(get_org_context),
               db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Felul propus pentru fiecare rând citit (mijloc fix / OMVSD / materiale / mărfuri / servicii), cu motivul și contul,
    și cum arată factura cu gruparea aleasă — înainte de „Creează factura”."""
    from app.ai.intake import plan_view

    doc = _doc(db, ctx, doc_id)
    sf = db.get(ScannedFile, doc.id)
    fields = (sf.ai_fields if sf else None) or {}
    if not fields.get("lines"):
        return {"lines": [], "grouped": [], "warnings": [], "group": group}
    group = group if group in ("lines", "vat", "kind") else "lines"
    return plan_view(db, ctx.organization_id, fields, Decimal(doc.total_amount) if doc.total_amount else None, doc.doc_date, group,
                     **_transport_opts(db, ctx, doc))  # fmt: skip


@router.post("/{doc_id}/line-kind")
def set_line_kind(doc_id: uuid.UUID, body: LineKindIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Contabilul alege felul rândurilor (unul sau mai multe bifate) înainte de „Creează factura”."""
    from app.ai.classify import KINDS

    ctx.require(POSTING_ROLES)
    if body.kind is not None and body.kind not in KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fel necunoscut")
    doc = _doc(db, ctx, doc_id, lock=True)
    if doc.status in (DocumentStatus.validated, DocumentStatus.rejected) and db.scalar(select(Invoice.id).where(Invoice.document_id == doc.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Factura e deja creată: schimbați felul în tabelul ei")
    sf = db.get(ScannedFile, doc.id)
    fields = dict((sf.ai_fields if sf else None) or {})
    lines = [dict(r) if isinstance(r, dict) else r for r in (fields.get("lines") or [])]
    targets = sorted(set(body.indexes + ([body.index] if body.index is not None else [])))
    if not targets or any(t >= len(lines) or not isinstance(lines[t], dict) for t in targets):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rândul nu există")
    for t in targets:
        if body.kind:
            lines[t]["kind_set"] = body.kind
        else:
            lines[t].pop("kind_set", None)
    fields["lines"] = lines
    sf.ai_fields = fields
    db.commit()
    return line_kinds(doc_id, body.group, ctx, db)


def _refuse_duplicate(db: Session, doc: Document) -> None:
    """Factura din scan cu același număr, furnizor și an ca una existentă se refuză (ca la introducerea manuală)."""
    if doc.type not in PURCHASE_TYPES:
        return
    sf = db.get(ScannedFile, doc.id)
    series = scan_series(sf.ai_fields if sf else None)
    dup = duplicate_invoice(db, organization_id=doc.organization_id, counterparty_id=doc.counterparty_id,
                            doc_number=doc.doc_number, doc_date=doc.doc_date, series=series, exclude_id=doc.id,
                            total=doc.total_amount)  # fmt: skip
    if dup is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, duplicate_message(db, dup, full_number(db.scalar(select(Invoice.series).where(Invoice.document_id == dup.id)), dup.doc_number) or "", doc.doc_date))


def _missing(doc: Document) -> list[str]:
    miss = []
    if doc.type in (None, DocumentType.other):
        miss.append("tipul documentului")
    if not doc.doc_date:
        miss.append("data")
    if not doc.total_amount:
        miss.append("suma")
    if doc.type in (DocumentType.invoice, DocumentType.e_invoice, DocumentType.act) and not doc.counterparty_id:
        miss.append("furnizorul")
    return miss


@router.post("/{doc_id}/validate", response_model=ScanOut)
def validate_scan(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    if doc.status == DocumentStatus.validated:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul este deja validat")
    miss = _missing(doc)
    if miss:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Completați înainte de validare: " + ", ".join(miss))
    _refuse_duplicate(db, doc)
    doc.status = DocumentStatus.validated
    doc.validated_by = ctx.user.id
    doc.validated_at = datetime.now()
    write_audit(db, action="update", entity="scanned_documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"status": "validated"})  # fmt: skip
    db.commit()
    return _out(db, doc)


@router.post("/{doc_id}/reject", response_model=ScanOut)
def reject_scan(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul este înregistrat contabil; anulați întâi înregistrarea")
    doc.status = DocumentStatus.rejected
    db.commit()
    return _out(db, doc)


@router.post("/{doc_id}/reopen", response_model=ScanOut)
def reopen_scan(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul este înregistrat contabil; anulați întâi înregistrarea")
    doc.status = DocumentStatus.to_review
    doc.validated_by = None
    doc.validated_at = None
    db.commit()
    return _out(db, doc)


@router.delete("/{doc_id}", status_code=204)
def delete_scan(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    if doc.is_posted or doc.status == DocumentStatus.validated:
        raise HTTPException(status.HTTP_409_CONFLICT, "Documentul validat sau înregistrat nu se șterge")
    doc.deletion_mark = True
    db.commit()


class ToInvoiceOut(BaseModel):
    document_id: uuid.UUID
    lines: int
    decisions: list[dict]
    kinds: list[dict] = []
    warnings: list[str] = []


class ToInvoiceIn(BaseModel):
    # un rând pe cotă de TVA (și fel): „7 000 cu TVA 8%” + „5 000 cu TVA 20%”, fără nomenclator pe poziții
    group_by_vat: bool = False
    group: str | None = Field(default=None, pattern=r"^(lines|vat|kind)$")  # are întâietate față de group_by_vat
    # bunurile (materiale / mărfuri) se caută în nomenclator după denumire; cele noi se adaugă
    create_items: bool = True


UNITS = {"buc": "buc", "bucata": "buc", "bucati": "buc", "bucăți": "buc", "bucată": "buc", "шт": "buc", "pcs": "buc",
         "kg": "kg", "кг": "kg", "l": "l", "litri": "l", "litru": "l", "л": "l", "m": "m", "m2": "m²", "m²": "m²",
         "m3": "m³", "m³": "m³", "t": "t", "tona": "t", "set": "set", "pachet": "pach", "pach": "pach", "cutie": "cutie",
         "bax": "bax", "rola": "rolă", "rolă": "rolă", "foaie": "foaie", "pereche": "pereche"}  # fmt: skip


def _unit(u: str | None) -> str:
    if not u:
        return "buc"
    key = u.strip().lower().rstrip(".")
    return UNITS.get(key, key[:12] or "buc")


def _org_context(db: Session, org_id: uuid.UUID, on: date) -> tuple[bool, Decimal, bool]:
    """(plătitor de TVA, pragul mijloacelor fixe, firmă de comerț) la data facturii."""
    from app.features.service import active_features
    from app.verifications.settings import load_config
    from app.workspaces.models import Organization

    org = db.get(Organization, org_id)
    payer = bool(org and org.vat_payer_from and org.vat_payer_from <= on)
    codes = {f.code for f in active_features(db, org_id, on)}
    return payer, load_config(db, org_id).fixed_asset_threshold, bool(codes & {"retail", "wholesale"})


def _org_catering(db: Session, org_id: uuid.UUID, on: date) -> bool:
    """Firma are și alimentație publică (fast-food, cafenea): alimentele pot fi materie primă, nu doar marfă."""
    from app.features.service import active_features

    return "catering" in {f.code for f in active_features(db, org_id, on)}


def _known_items(db: Session, org_id: uuid.UUID) -> tuple[dict[str, str], dict[str, "StockItem"]]:  # noqa: F821
    from app.ai.classify import ACCOUNT_KIND, norm
    from app.catalogs.models import Account
    from app.stocks.models import StockItem

    kinds, items = {}, {}
    for item, code in db.execute(select(StockItem, Account.code).outerjoin(Account, Account.id == StockItem.account_id)
                                 .where(StockItem.organization_id == org_id, StockItem.is_active.is_(True))):  # fmt: skip
        key = norm(item.name)
        items.setdefault(key, item)
        if code and code.split(".")[0] in ACCOUNT_KIND:
            kinds.setdefault(key, ACCOUNT_KIND[code.split(".")[0]])
    return kinds, items


def _stock_item(db: Session, org_id: uuid.UUID, items: dict, name: str, unit: str | None, kind: str, rate) -> uuid.UUID | None:
    """Bunul din nomenclator după denumire; dacă lipsește, se adaugă (contul 211 / 217 după fel)."""
    from app.ai.classify import KIND_ACCOUNT, norm
    from app.catalogs.models import Account
    from app.stocks.models import StockItem

    key = norm(name)
    if key in items:
        return items[key].id
    # aceeași denumire citită cu mici diferențe (o literă, diacritice, un spațiu) — același bun
    import difflib

    digits = re.findall(r"\d+", key)
    close = [c for c in difflib.get_close_matches(key, list(items), n=3, cutoff=0.93) if re.findall(r"\d+", c) == digits]
    if close:  # cifrele (model, gramaj, dimensiuni) trebuie să fie aceleași
        items[key] = items[close[0]]
        return items[close[0]].id
    from app.catalogs.subaccounts import DEFAULT_SUB

    base = KIND_ACCOUNT[kind]
    acc = (db.scalar(select(Account.id).where(Account.organization_id == org_id, Account.code == DEFAULT_SUB.get(base, "-")))
           or db.scalar(select(Account.id).where(Account.organization_id == org_id, Account.code == base)))  # fmt: skip
    n = db.scalar(select(func.count()).select_from(StockItem).where(StockItem.organization_id == org_id)) or 0
    while True:
        n += 1
        code = f"N{n:05d}"
        if not db.scalar(select(StockItem.id).where(StockItem.organization_id == org_id, StockItem.code == code)):
            break
    item = StockItem(organization_id=org_id, code=code, name=name[:200], unit=_unit(unit), account_id=acc,
                     item_kind="goods" if kind == "goods" else "material", vat_rate=rate)  # fmt: skip
    db.add(item)
    db.flush()
    items[key] = item
    return item.id


def _match_rules(db: Session, org_id: uuid.UUID, cp_id: uuid.UUID | None) -> dict[str, tuple]:
    """Potrivirile confirmate: denumirea de pe factură → (bunul, factorul); cele ale furnizorului înaintea celor generale."""
    from app.stocks.models import ItemMatchRule, StockItem

    keys = ["*"] + ([str(cp_id)] if cp_id else [])
    out: dict[str, tuple] = {}
    rows = db.execute(select(ItemMatchRule, StockItem).join(StockItem, StockItem.id == ItemMatchRule.stock_item_id)
                      .where(ItemMatchRule.organization_id == org_id, ItemMatchRule.counterparty_key.in_(keys),
                             StockItem.is_active.is_(True)))  # fmt: skip
    for rule, item in sorted(rows, key=lambda r: r[0].counterparty_key != "*"):  # ale furnizorului ultimele: câștigă
        out[rule.source_key] = (item, Decimal(rule.factor))
    return out


def candidates(items: dict, name: str, exclude: uuid.UUID | None = None, n: int = 3) -> list[dict]:
    """Cele mai apropiate bunuri din nomenclator, cu procentul de asemănare (de la 50%), pentru alegere dintr-un clic."""
    import difflib

    from app.ai.classify import norm

    key = norm(name)
    seen, out = set(), []
    scored = sorted(((difflib.SequenceMatcher(None, key, k).ratio(), it) for k, it in items.items()), key=lambda x: -x[0])
    for score, it in scored:
        if score < 0.5 or len(out) >= n:
            break
        if it.id == exclude or it.id in seen:
            continue
        seen.add(it.id)
        out.append({"id": str(it.id), "code": it.code, "name": it.name, "unit": it.unit, "score": round(score * 100)})
    return out


def _item_view(items: dict, item_id, description: str, how: str | None) -> dict:
    """Bunul legat de rând (și cum: regulă / găsit / adăugat) și alternativele cele mai apropiate."""
    if item_id is None:
        return {}
    item = next((it for it in items.values() if it.id == item_id), None)
    view = {"id": str(item_id), "code": item.code, "name": item.name, "unit": item.unit} if item else {"id": str(item_id)}
    return {"item": view, "matched_by": how, "candidates": candidates(items, description, exclude=item_id)}


def _item_kind(db: Session, item) -> str | None:
    from app.ai.classify import ACCOUNT_KIND
    from app.catalogs.models import Account

    code = db.scalar(select(Account.code).where(Account.id == item.account_id)) if item.account_id else None
    return ACCOUNT_KIND.get(code.split(".")[0]) if code else None


@router.post("/{doc_id}/to-invoice", response_model=ToInvoiceOut)
def scan_to_invoice(doc_id: uuid.UUID, body: ToInvoiceIn | None = None, ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)):  # fmt: skip
    """Factura primită din documentul scanat: rândurile citite de AI cu felul fiecăruia (MF / OMVSD / materiale /
    mărfuri / servicii) și motivul, bunurile în nomenclator, contul după regula furnizorului; originalul rămâne atașat."""
    from app.ai.invoice_lines import build_plan
    from app.autopost.service import apply_rules
    from app.documents.models import Invoice

    body = body or ToInvoiceIn()
    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    if db.scalar(select(Invoice.id).where(Invoice.document_id == doc.id)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Factura a fost deja creată din acest document")
    if doc.type in (None, DocumentType.other):
        doc.type = DocumentType.invoice
    if doc.type not in (DocumentType.invoice, DocumentType.e_invoice, DocumentType.act):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Doar o factură sau un act se transformă în factură primită")
    miss = _missing(doc)
    if not doc.doc_number:
        miss.append("numărul")
    if miss:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Completați întâi: " + ", ".join(miss))
    _refuse_duplicate(db, doc)
    sf = db.get(ScannedFile, doc.id)
    fields = (sf.ai_fields if sf else None) or {}
    payer, threshold, trade = _org_context(db, ctx.organization_id, doc.doc_date)
    known, items = _known_items(db, ctx.organization_id)
    plan = build_plan(fields, Decimal(doc.total_amount), payer=payer, threshold=threshold, trade=trade,
                      group_by_vat=body.group_by_vat, group=body.group, known=known,
                      catering=_org_catering(db, ctx.organization_id, doc.doc_date), **_transport_opts(db, ctx, doc))  # fmt: skip
    grouped = (body.group or ("vat" if body.group_by_vat else "lines")) != "lines"
    if doc.counterparty_id and any((pl.vat_rate or 0) > 0 for pl in plan.lines):
        # factura are TVA: furnizorul e plătitor (codul TVA citit de pe factură), altfel factura nu s-ar mai putea modifica
        from app.catalogs.models import Counterparty
        from app.registry.service import pays_vat

        cp = db.get(Counterparty, doc.counterparty_id)
        if cp is not None and not pays_vat(db, cp):
            code = re.sub(r"\D", "", str(fields.get("supplier_vat_code") or ""))
            if len(code) == 7:
                cp.vat_code = code
                plan.warnings.append(f"Furnizorului „{cp.name}” i s-a completat codul TVA {code} de pe factură.")
            else:
                plan.warnings.append(f"Factura are TVA, dar furnizorul „{cp.name}” nu e plătitor de TVA în catalog / registru: "
                                     "completați codul TVA în fișa lui sau puneți rândurile „Fără TVA”.")  # fmt: skip
    invoice = Invoice(document_id=doc.id, series=(str(scan_series(fields))[:10] if scan_series(fields) else None))
    from app.ai.classify import norm

    lines, matched, rules = plan_invoice_lines(db, ctx.organization_id, doc.counterparty_id, plan, items, grouped=grouped,
                                               create_items=body.create_items)  # fmt: skip
    invoice.lines = lines
    db.add(invoice)
    doc.total_amount = sum((pl.amount for pl in plan.lines), Decimal(0))
    if doc.status != DocumentStatus.validated:
        doc.status, doc.validated_by, doc.validated_at = DocumentStatus.validated, ctx.user.id, datetime.now()
    db.flush()
    decisions = apply_rules(db, ctx.organization_id, doc.id, ctx.user.id)
    write_audit(db, action="scan_to_invoice", entity="documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"lines": len(lines), "group": body.group or ("vat" if body.group_by_vat else "lines")})  # fmt: skip
    by_pos = {d.line_position: d for d in decisions}
    out = ToInvoiceOut(
        document_id=doc.id, lines=len(lines), warnings=plan.warnings,
        decisions=[{"line": d.line_position, "confidence": d.confidence, "reason": d.reason} for d in decisions],
        kinds=[{"line": i, "description": pl.description, "kind": pl.kind, "amount": str(pl.amount), "vat_rate": str(pl.vat_rate) if pl.vat_rate is not None else None,
                "confidence": pl.confidence, "reason": pl.reason, "account": (by_pos[i].reason if i in by_pos else None),
                "factor": f"{rules[norm(pl.description)][1].normalize():f}" if matched.get(i) == "regula" else "1",
                **_item_view(items, ln.stock_item_id, pl.description, matched.get(i))}
               for i, (pl, ln) in enumerate(zip(plan.lines, lines, strict=True))],
    )  # fmt: skip
    db.commit()
    return out


def _kind_account_id(db: Session, org_id: uuid.UUID, kind: str) -> uuid.UUID | None:
    """Contul felului (subcontul implicit, dacă există): 217.1 mărfuri, 211 materiale, 213 OMVSD, 123 MF."""
    from app.ai.classify import KIND_ACCOUNT
    from app.catalogs.models import Account
    from app.catalogs.subaccounts import DEFAULT_SUB

    base = KIND_ACCOUNT.get(kind)
    if not base:
        return None
    return (db.scalar(select(Account.id).where(Account.organization_id == org_id, Account.code == DEFAULT_SUB.get(base, "-")))
            or db.scalar(select(Account.id).where(Account.organization_id == org_id, Account.code == base)))  # fmt: skip


def plan_invoice_lines(db: Session, org_id: uuid.UUID, cp_id: uuid.UUID | None, plan, items: dict, *, grouped: bool,
                       create_items: bool = True) -> tuple[list, dict[int, str], dict]:  # fmt: skip
    """Rândurile facturii primite din plan (scan, e-Factura, Drive, mape): felul fiecăruia, bunul din nomenclator
    (potrivirea ținută minte pentru furnizor sau unul nou pentru materiale / mărfuri). Comun tuturor surselor."""
    from app.ai.classify import LABELS, norm
    from app.core.enums import LineKind
    from app.documents.models import InvoiceLine
    from app.stocks.models import StockItem

    lines = []
    rules = _match_rules(db, org_id, cp_id) if not grouped else {}
    matched: dict[int, str] = {}
    before = {it.id for it in items.values()}
    for i, pl in enumerate(plan.lines):
        item_id = None
        rule = rules.get(norm(pl.description))
        if rule:
            # potrivirea confirmată anterior: bunul ales de contabil, cantitatea în unitatea de evidență (suma neschimbată)
            item, factor = rule
            item_id, matched[i] = item.id, "regula"
            if factor != 1 and pl.quantity:
                pl.quantity = (pl.quantity * factor).quantize(Decimal("0.001"))
                pl.unit_price = (pl.unit_price / factor).quantize(Decimal("0.0001")) if pl.unit_price else None
                pl.unit = item.unit
            kind = _item_kind(db, item)
            if kind and kind != pl.kind and not pl.chosen:  # felul ales de contabil rămâne
                pl.kind, pl.confidence = kind, "high"
                pl.reason = f"Potrivire confirmată cu „{item.name}” din nomenclator: {LABELS[kind]}."
        elif create_items and not grouped and pl.kind in ("goods", "material"):
            item_id = _stock_item(db, org_id, items, pl.description, pl.unit, pl.kind, pl.vat_rate)
            matched[i] = "nou" if item_id not in before else "nomenclator"
        # bunul din nomenclator e pe contul altui fel (ex. 211), iar contabilul a ales mărfuri: contul felului ales
        account_id = None
        if item_id and pl.chosen:
            item_kind = _item_kind(db, db.get(StockItem, item_id))
            if item_kind and item_kind != pl.kind:
                account_id = _kind_account_id(db, org_id, pl.kind)
        # OMVSD se primesc pe 213; darea în exploatare (cheltuiala) se bifează pe rând când se folosesc efectiv
        lines.append(InvoiceLine(position=i, description=pl.description, quantity=pl.quantity, unit=pl.unit, unit_price=pl.unit_price,
                                 vat_rate=pl.vat_rate, amount=pl.amount, line_kind=LineKind(pl.kind), stock_item_id=item_id,
                                 account_id=account_id, put_into_use=pl.kind not in ("low_value_item", "fixed_asset")))  # fmt: skip
    return lines, matched, rules


def _transport_opts(db: Session, ctx: OrgContext, doc: Document) -> dict:
    """Transportul se repartizează pe bunuri doar dacă furnizorul nu are deja o regulă pentru acel rând."""
    from app.autopost.service import match_rule

    return {"spread_transport": True,
            "has_rule": lambda desc: match_rule(db, ctx.organization_id, doc.counterparty_id, desc) is not None}  # fmt: skip


def _original(db: Session, ctx: OrgContext, doc: Document, line) -> tuple:
    """Cantitatea, prețul și unitatea de pe factura furnizorului pentru rând (din citirea AI), ca factorul ambalajului să se
    aplice mereu față de factură, nu peste o legare anterioară. Rândul schimbat de mână rămâne cu valorile lui."""
    from app.ai.classify import norm
    from app.ai.invoice_lines import build_plan

    sf = db.get(ScannedFile, doc.id)
    fields = (sf.ai_fields if sf else None) or {}
    if fields.get("lines") and doc.doc_date:
        payer, threshold, trade = _org_context(db, ctx.organization_id, doc.doc_date)
        plan = build_plan(fields, Decimal(doc.total_amount or 0), payer=payer, threshold=threshold, trade=trade,
                          **_transport_opts(db, ctx, doc))  # fmt: skip
        if 0 <= line.position < len(plan.lines) and norm(plan.lines[line.position].description) == norm(line.description):
            pl = plan.lines[line.position]
            if pl.amount == line.amount:
                return pl.quantity, pl.unit_price, pl.unit
    return line.quantity, line.unit_price, line.unit


def _factor(orig_q, q) -> str:
    try:
        return f"{(Decimal(q) / Decimal(orig_q)).quantize(Decimal('0.0001')).normalize():f}" if orig_q and q else "1"
    except (ArithmeticError, TypeError, ValueError):
        return "1"


@router.get("/{doc_id}/invoice-lines")
def invoice_lines(doc_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Rândurile facturii create din scan, cu bunul legat și alternativele — legarea se poate schimba până la înregistrare."""
    from app.ai.classify import LABELS
    from app.documents.models import Invoice

    doc = _doc(db, ctx, doc_id)
    invoice = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Factura din acest document nu a fost creată încă")
    _, items = _known_items(db, ctx.organization_id)
    rows = [{"line": ln.position, "description": ln.description, "kind": ln.line_kind.value, "amount": str(ln.amount),
             "vat_rate": f"{Decimal(ln.vat_rate).normalize():f}" if ln.vat_rate is not None else None, "confidence": "high",
             "reason": LABELS.get(ln.line_kind.value, ""), "factor": _factor(_original(db, ctx, doc, ln)[0], ln.quantity),
             "in_use": bool(ln.put_into_use),
             **_item_view(items, ln.stock_item_id, ln.description, None)}
            for ln in sorted(invoice.lines, key=lambda x: x.position)]  # fmt: skip
    return {"rows": rows, "warnings": [], "posted": doc.is_posted}


class InvoiceKindIn(BaseModel):
    line: int = Field(ge=0, le=999)
    kind: str
    in_use: bool | None = None  # MF / OMVSD: dat în exploatare chiar la cumpărare (MF → 123.5 în loc de 121.3)
    repost: bool = False  # factura înregistrată: se anulează înregistrarea, se schimbă felul și se reînregistrează


@router.post("/{doc_id}/invoice-line-kind")
def invoice_line_kind(doc_id: uuid.UUID, body: InvoiceKindIn, ctx: OrgContext = Depends(get_org_context),
                      db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Schimbă felul unui rând al facturii create din scan (până la înregistrare): contul se alege din nou; materialele și
    mărfurile primesc bunul din nomenclator, celelalte rămân fără (bunul adăugat automat și nefolosit se scoate)."""
    from app.ai.classify import KINDS, LABELS
    from app.autopost.service import apply_rules
    from app.core.enums import LineKind
    from app.documents.models import Invoice, InvoiceLine
    from app.stocks.models import ItemMatchRule, StockDocLine, StockItem

    ctx.require(POSTING_ROLES)
    if body.kind not in KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fel necunoscut")
    doc = _doc(db, ctx, doc_id, lock=True)
    invoice = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Factura din acest document nu a fost creată încă")
    reposted = False
    if doc.is_posted:
        if not body.repost:
            raise HTTPException(status.HTTP_409_CONFLICT, "Factura e înregistrată: confirmați reînregistrarea ca să schimbați felul")
        from app.documents.posting import unpost_invoice
        from app.posting.engine import PostingError

        try:
            unpost_invoice(db, ctx.organization_id, doc.id, ctx.user.id)
        except PostingError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
        reposted = True
    line = next((ln for ln in invoice.lines if ln.position == body.line), None)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rândul nu există")
    old_kind, old_item = line.line_kind.value, line.stock_item_id
    line.line_kind = LineKind(body.kind)
    line.put_into_use = body.kind not in ("low_value_item", "fixed_asset")  # MF: întâi 121.3, apoi actul de exploatare
    if body.in_use is not None and body.kind in ("low_value_item", "fixed_asset"):
        line.put_into_use = body.in_use
    line.account_id = None
    _, items = _known_items(db, ctx.organization_id)
    if body.kind in ("goods", "material"):
        if line.stock_item_id is None:
            line.stock_item_id = _stock_item(db, ctx.organization_id, items, line.description, line.unit, body.kind, line.vat_rate)
        item = db.get(StockItem, line.stock_item_id)
        if item is not None and re.fullmatch(r"N\d{5}", item.code or ""):  # adăugat automat: contul după felul nou
            from app.ai.classify import KIND_ACCOUNT
            from app.catalogs.models import Account
            from app.catalogs.subaccounts import DEFAULT_SUB

            base = KIND_ACCOUNT[body.kind]
            acc = (db.scalar(select(Account.id).where(Account.organization_id == ctx.organization_id, Account.code == DEFAULT_SUB.get(base, "-")))
                   or db.scalar(select(Account.id).where(Account.organization_id == ctx.organization_id, Account.code == base)))  # fmt: skip
            item.account_id, item.item_kind = acc or item.account_id, body.kind
        elif item is not None and _item_kind(db, item) not in (None, body.kind):
            line.account_id = _kind_account_id(db, ctx.organization_id, body.kind)  # bunul rămâne, contul felului ales
    else:
        line.stock_item_id = None
    db.flush()
    if old_item and old_item != line.stock_item_id:
        used = db.scalar(select(func.count()).select_from(InvoiceLine).where(InvoiceLine.stock_item_id == old_item)) or 0
        used += db.scalar(select(func.count()).select_from(StockDocLine).where(StockDocLine.stock_item_id == old_item)) or 0
        used += db.scalar(select(func.count()).select_from(ItemMatchRule).where(ItemMatchRule.stock_item_id == old_item)) or 0
        old = db.get(StockItem, old_item)
        if not used and old is not None and re.fullmatch(r"N\d{5}", old.code or ""):
            old.is_active = False
    apply_rules(db, ctx.organization_id, doc.id, ctx.user.id)
    if reposted:
        from app.documents.posting import post_invoice
        from app.posting.engine import PostingError

        try:
            post_invoice(db, ctx.organization_id, doc.id, ctx.user.id)
        except PostingError as exc:
            db.rollback()
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Nu s-a putut reînregistra: {exc}") from None
    write_audit(db, action="scan_line_kind", entity="documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, old_values={"line": body.line, "kind": old_kind}, new_values={"kind": body.kind})  # fmt: skip
    db.commit()
    _, items = _known_items(db, ctx.organization_id)
    return {"line": body.line, "kind": body.kind, "reason": f"Ales de contabil: {LABELS[body.kind]}.", "confidence": "high",
            "in_use": bool(line.put_into_use), "reposted": reposted,
            **_item_view(items, line.stock_item_id, line.description, "nou" if line.stock_item_id and line.stock_item_id != old_item else None)}  # fmt: skip


class MatchIn(BaseModel):
    line: int  # poziția rândului (de la 0, ca în „kinds”)
    stock_item_id: uuid.UUID
    factor: Decimal = Field(default=Decimal(1), gt=0, le=100000)  # câte unități de evidență are o unitate a furnizorului
    remember: bool = True  # data viitoare, la același furnizor, aceeași denumire → același bun


@router.get("/{doc_id}/items")
def search_items(doc_id: uuid.UUID, q: str = "", ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    """Căutare în nomenclator pentru legarea unui rând (cele mai apropiate 10, cu procent)."""
    _doc(db, ctx, doc_id)
    _, items = _known_items(db, ctx.organization_id)
    from app.ai.classify import norm

    import difflib

    key = norm(q)
    hits = sorted(({"id": str(it.id), "code": it.code, "name": it.name, "unit": it.unit,
                    "score": round(difflib.SequenceMatcher(None, key, k).ratio() * 100)}
                   for k, it in items.items() if key and key in k), key=lambda x: -x["score"])[:10]  # fmt: skip
    return hits or candidates(items, q, n=10)


@router.post("/{doc_id}/match")
def match_line(doc_id: uuid.UUID, body: MatchIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Leagă rândul facturii create din scan de alt bun din nomenclator (opțional cu factorul ambalajului: 1 bax = 12 buc)
    și ține minte alegerea pentru furnizor. Bunul adăugat automat și rămas nefolosit se șterge."""
    from app.ai.classify import LABELS, norm
    from app.autopost.service import apply_rules
    from app.core.enums import LineKind
    from app.documents.models import Invoice, InvoiceLine
    from app.stocks.models import ItemMatchRule, StockDocLine, StockItem

    ctx.require(POSTING_ROLES)
    doc = _doc(db, ctx, doc_id, lock=True)
    invoice = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Factura din acest document nu a fost creată încă")
    if doc.is_posted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Factura e înregistrată: anulați înregistrarea, apoi schimbați bunul")
    line = next((ln for ln in invoice.lines if ln.position == body.line), None)
    item = db.get(StockItem, body.stock_item_id)
    if line is None or item is None or item.organization_id != ctx.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rândul sau bunul nu a fost găsit")
    old_id = line.stock_item_id
    orig_q, orig_p, orig_unit = _original(db, ctx, doc, line)
    line.stock_item_id = item.id
    if orig_q:  # factorul se aplică față de factura furnizorului (de câte ori s-ar apăsa „Leagă”)
        line.quantity = (Decimal(orig_q) * body.factor).quantize(Decimal("0.001"))
        line.unit_price = (Decimal(orig_p) / body.factor).quantize(Decimal("0.0001")) if orig_p else None
        line.unit = item.unit if body.factor != 1 else orig_unit
    kind = _item_kind(db, item)
    if kind in ("goods", "material") and kind != line.line_kind.value:
        line.line_kind = LineKind(kind)
    line.account_id = None  # contul se alege din nou după bun / fel
    db.flush()
    if old_id and old_id != item.id:
        used = db.scalar(select(func.count()).select_from(InvoiceLine).where(InvoiceLine.stock_item_id == old_id)) or 0
        used += db.scalar(select(func.count()).select_from(StockDocLine).where(StockDocLine.stock_item_id == old_id)) or 0
        used += db.scalar(select(func.count()).select_from(ItemMatchRule).where(ItemMatchRule.stock_item_id == old_id)) or 0
        old = db.get(StockItem, old_id)
        if not used and old is not None and re.fullmatch(r"N\d{5}", old.code or ""):
            old.is_active = False  # adăugat automat de scan și nefolosit pe facturi: nu mai apare în nomenclator
    if body.remember:
        cp_key = str(doc.counterparty_id) if doc.counterparty_id else "*"
        key = norm(line.description)[:300]
        rule = db.scalar(select(ItemMatchRule).where(ItemMatchRule.organization_id == ctx.organization_id,
                                                     ItemMatchRule.counterparty_key == cp_key, ItemMatchRule.source_key == key))  # fmt: skip
        if rule is None:
            rule = ItemMatchRule(organization_id=ctx.organization_id, counterparty_key=cp_key, source_key=key, created_by=ctx.user.id,
                                 stock_item_id=item.id)  # fmt: skip
            db.add(rule)
        rule.stock_item_id, rule.factor = item.id, body.factor
    db.flush()
    apply_rules(db, ctx.organization_id, doc.id, ctx.user.id)
    write_audit(db, action="scan_match_item", entity="documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"line": body.line, "item": str(item.id), "factor": str(body.factor),
                                                 "remember": body.remember})  # fmt: skip
    db.commit()
    return {"line": body.line, "item": {"id": str(item.id), "code": item.code, "name": item.name, "unit": item.unit},
            "quantity": str(line.quantity) if line.quantity is not None else None,
            "unit_price": str(line.unit_price) if line.unit_price is not None else None, "kind": line.line_kind.value,
            "kind_label": LABELS.get(line.line_kind.value), "remembered": body.remember}
