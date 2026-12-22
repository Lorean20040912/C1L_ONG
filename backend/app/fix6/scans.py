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
from app.documents.models import Document
from app.fix6.models import DocumentSource, ScannedFile
from app.storage.service import reconcile_document, register_document

router = APIRouter(prefix="/organizations/{organization_id}/scanned-documents", tags=["documente scanate"])

MAX_BYTES = 10 * 1024 * 1024
MIME = {"application/pdf", "image/png", "image/jpeg"}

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


def _out(db: Session, doc: Document) -> ScanOut:
    sf = db.get(ScannedFile, doc.id)
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    return ScanOut(
        id=doc.id, file_name=doc.file_name, mime_type=doc.mime_type, status=doc.status, type=doc.type,
        counterparty_id=doc.counterparty_id, counterparty=cp.name if cp else None, doc_number=doc.doc_number,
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
        cp = Counterparty(organization_id=ctx.organization_id, name=body.name.strip(), idno=body.idno, kind="supplier",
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
def upload_scan(body: ScanIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(POSTING_ROLES)
    if body.mime_type not in MIME:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Se acceptă doar PDF, PNG sau JPEG")
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul nu este codificat corect") from None
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul trebuie să aibă între 1 octet și 10 MB")
    if body.source_id and db.scalar(select(DocumentSource.id).where(DocumentSource.id == body.source_id,
                                    DocumentSource.organization_id == ctx.organization_id)) is None:  # fmt: skip
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Sursa nu aparține organizației")
    digest = hashlib.sha256(data).hexdigest()
    if db.scalar(select(Document.id).where(Document.organization_id == ctx.organization_id, Document.sha256 == digest)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Acest fișier a fost deja încărcat")
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.other, status=DocumentStatus.new,
                   file_name=body.file_name, mime_type=body.mime_type, sha256=digest, uploaded_by=ctx.user.id)  # fmt: skip
    db.add(doc)
    db.flush()
    db.add(ScannedFile(document_id=doc.id, organization_id=ctx.organization_id, source_id=body.source_id, content=data))
    db.flush()
    register_document(db, doc, data, body.file_name, body.mime_type)  # originalul pleacă în stocarea externă (dacă e configurată)
    write_audit(db, action="create", entity="scanned_documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"file": body.file_name})  # fmt: skip
    db.commit()
    return _out(db, doc)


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
    sf.ai_fields = fields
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
    for k, v in changes.items():
        setattr(doc, k, v.upper() if k == "currency" and v else v)
    _refuse_duplicate(db, doc)
    if doc.status in (DocumentStatus.new, DocumentStatus.rejected):
        doc.status = DocumentStatus.to_review
    reconcile_document(db, doc.id)  # tipul / data / numărul schimbă numele și luna fișierului din stocare
    db.commit()
    return _out(db, doc)


def _refuse_duplicate(db: Session, doc: Document) -> None:
    """Factura din scan cu același număr, furnizor și an ca una existentă se refuză (ca la introducerea manuală)."""
    if doc.type not in PURCHASE_TYPES:
        return
    dup = duplicate_invoice(db, organization_id=doc.organization_id, counterparty_id=doc.counterparty_id,
                            doc_number=doc.doc_number, doc_date=doc.doc_date, exclude_id=doc.id)  # fmt: skip
    if dup is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, duplicate_message(db, dup, doc.doc_number or "", doc.doc_date))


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
    acc = db.scalar(select(Account.id).where(Account.organization_id == org_id, Account.code == KIND_ACCOUNT[kind]))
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


@router.post("/{doc_id}/to-invoice", response_model=ToInvoiceOut)
def scan_to_invoice(doc_id: uuid.UUID, body: ToInvoiceIn | None = None, ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)):  # fmt: skip
    """Factura primită din documentul scanat: rândurile citite de AI cu felul fiecăruia (MF / OMVSD / materiale /
    mărfuri / servicii) și motivul, bunurile în nomenclator, contul după regula furnizorului; originalul rămâne atașat."""
    from app.ai.invoice_lines import build_plan
    from app.autopost.service import apply_rules
    from app.core.enums import LineKind
    from app.documents.models import Invoice, InvoiceLine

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
                      group_by_vat=body.group_by_vat, known=known)  # fmt: skip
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
    invoice = Invoice(document_id=doc.id, series=(str(fields["series"])[:10] if fields.get("series") else None))
    lines = []
    for i, pl in enumerate(plan.lines):
        item_id = None
        if body.create_items and not body.group_by_vat and pl.kind in ("goods", "material"):
            item_id = _stock_item(db, ctx.organization_id, items, pl.description, pl.unit, pl.kind, pl.vat_rate)
        # OMVSD se primesc pe 213; darea în exploatare (cheltuiala) se bifează pe rând când se folosesc efectiv
        lines.append(InvoiceLine(position=i, description=pl.description, quantity=pl.quantity, unit=pl.unit, unit_price=pl.unit_price,
                                 vat_rate=pl.vat_rate, amount=pl.amount, line_kind=LineKind(pl.kind), stock_item_id=item_id,
                                 put_into_use=pl.kind != "low_value_item"))  # fmt: skip
    invoice.lines = lines
    db.add(invoice)
    doc.total_amount = sum((pl.amount for pl in plan.lines), Decimal(0))
    if doc.status != DocumentStatus.validated:
        doc.status, doc.validated_by, doc.validated_at = DocumentStatus.validated, ctx.user.id, datetime.now()
    db.flush()
    decisions = apply_rules(db, ctx.organization_id, doc.id, ctx.user.id)
    write_audit(db, action="scan_to_invoice", entity="documents", entity_id=doc.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"lines": len(lines), "group_by_vat": body.group_by_vat})  # fmt: skip
    by_pos = {d.line_position: d for d in decisions}
    out = ToInvoiceOut(
        document_id=doc.id, lines=len(lines), warnings=plan.warnings,
        decisions=[{"line": d.line_position, "confidence": d.confidence, "reason": d.reason} for d in decisions],
        kinds=[{"line": i, "description": pl.description, "kind": pl.kind, "amount": str(pl.amount), "vat_rate": str(pl.vat_rate) if pl.vat_rate is not None else None,
                "confidence": pl.confidence, "reason": pl.reason, "account": (by_pos[i].reason if i in by_pos else None)}
               for i, pl in enumerate(plan.lines)],
    )  # fmt: skip
    db.commit()
    return out
