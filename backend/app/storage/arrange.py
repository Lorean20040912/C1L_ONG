"""„Aranjează documentele în Drive” și „Import mape confirmative”.

Aranjarea pe proiecte (`storage_connections.layout = "project"`):

    <organizație>/<cod proiect – titlu>/<cod linie – denumire>/<data> <tip> <număr> <partener>.<ext>
    <organizație>/Fără proiect/<an>/<fel: Facturi primite, Bancă, Casă, Acte…>/<data> <tip> <număr> <partener>.<ext>

Aceeași funcție de cale o folosesc încărcarea / mutarea din fundal (`service.compute_placement`) și arhiva zip
descărcabilă, așa că aranjarea e idempotentă: a doua rulare nu mută și nu dublează nimic. Numele primește
`[id8]` doar când două documente ar avea exact același nume în aceeași mapă.

Importul mapelor confirmative: fișierele dintr-o arhivă zip se potrivesc cu documentele după număr, sumă, dată
și partener (din numele fișierului și al mapelor); utilizatorul confirmă, iar fișierul devine originalul
documentului (scanul local + stocarea, dacă e configurată). Un document are un singur original.
"""

import io
import re
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Counterparty
from app.documents.models import Document
from app.fix6.models import ScannedFile
from app.grants.models import BudgetLine, Grant
from app.storage.base import join_path, safe_name
from app.storage.models import StoredFile
from app.workspaces.models import Organization

NO_PROJECT = "Fără proiect"
NO_LINE = "Fără linie de buget"
ATTACHED_NOTE = "mapă confirmativă"  # ScannedFile.note: originalul adus din mapele confirmative (nu e un scan de procesat)
EXT = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/heic": ".heic",
       "text/xml": ".xml", "application/xml": ".xml",
       "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx"}  # fmt: skip
MIME = {v: k for k, v in EXT.items() if k != "application/xml"} | {".jpeg": "image/jpeg"}


# ─────────────────────────────── calea pe proiecte ───────────────────────────────


def _ext(file_name: str | None, mime: str | None) -> str:
    m = re.search(r"(\.[A-Za-z0-9]{2,5})$", file_name or "")
    if m:
        return m.group(1).lower()
    return EXT.get(mime or "", ".pdf")


def _links(db: Session, doc: Document) -> tuple[uuid.UUID | None, uuid.UUID | None, str | None, str | None]:
    """(linia de buget, grantul, partenerul, tipul) ale documentului — și pentru plăți către persoane, trezorerie, donații."""
    from app.donations.models import Donation, DonationUse
    from app.payroll.models import IndividualPayment, Person
    from app.storage.service import _line_and_grant
    from app.treasury.models import TreasuryDoc, TreasuryDocLine
    from app.treasury.service import KINDS as TREASURY_KINDS

    line, grant = _line_and_grant(db, doc)
    line_id, grant_id = (line.id if line else None), (grant.id if grant else None)
    partner = kind = None
    if doc.counterparty_id:
        partner = db.scalar(select(Counterparty.name).where(Counterparty.id == doc.counterparty_id))
    ip = db.scalar(select(IndividualPayment).where(IndividualPayment.document_id == doc.id))
    if ip is not None:
        line_id, grant_id = line_id or ip.budget_line_id, grant_id or ip.grant_id
        partner = partner or db.scalar(select(Person.full_name).where(Person.id == ip.person_id))
        kind = "plată persoană fizică"
    td = db.scalar(select(TreasuryDoc).where(TreasuryDoc.document_id == doc.id))
    if td is not None:
        first = db.scalar(select(TreasuryDocLine.budget_line_id).where(TreasuryDocLine.treasury_doc_id == td.id,
                                                                       TreasuryDocLine.budget_line_id.is_not(None)).limit(1))  # fmt: skip
        line_id, grant_id = line_id or td.budget_line_id or first, grant_id or td.grant_id
        if td.person_id and not partner:
            partner = db.scalar(select(Person.full_name).where(Person.id == td.person_id))
        partner = partner or td.payee_name
        kind = TREASURY_KINDS.get(td.kind, "").lower() or None
    don = db.scalar(select(Donation).where(Donation.document_id == doc.id))
    use = db.scalar(select(DonationUse).where(DonationUse.document_id == doc.id)) if don is None else None
    if use is not None:
        don = db.get(Donation, use.donation_id)
        line_id = line_id or use.budget_line_id
    if don is not None:
        line_id, grant_id = line_id or don.budget_line_id, grant_id or don.grant_id
        if not partner:
            if don.donor_counterparty_id:
                partner = db.scalar(select(Counterparty.name).where(Counterparty.id == don.donor_counterparty_id))
            elif don.donor_person_id:
                partner = db.scalar(select(Person.full_name).where(Person.id == don.donor_person_id))
            partner = partner or don.donor_name
        kind = kind if td is not None else ("folosire donație" if use is not None else "act de donație")
    if line_id and not grant_id:
        grant_id = db.scalar(select(BudgetLine.grant_id).where(BudgetLine.id == line_id))
    return line_id, grant_id, partner, kind


def project_placement(db: Session, doc: Document, file_name: str | None, mime: str | None) -> tuple[list[str], str]:
    from app.storage.service import TYPE_LABELS, _kind_folder

    org = db.get(Organization, doc.organization_id)
    org_name = safe_name(org.name if org else None, "Organizație")
    line_id, grant_id, partner, kind = _links(db, doc)
    grant = db.get(Grant, grant_id) if grant_id else None
    line = db.get(BudgetLine, line_id) if line_id else None
    if grant is not None:
        parts = [org_name, safe_name(f"{grant.code} – {grant.title}"), safe_name(f"{line.code} – {line.name}" if line else None, NO_LINE)]
    else:
        when = doc.doc_date or (doc.created_at.date() if doc.created_at else None)
        parts = [org_name, NO_PROJECT, str(when.year) if when else "fără dată", _kind_folder(db, doc)]
    label = kind or TYPE_LABELS.get(doc.type.value if doc.type else "other", "document")
    stem = " ".join(x for x in (f"{doc.doc_date:%Y-%m-%d}" if doc.doc_date else "", label, doc.doc_number or "", partner or "") if x)
    return parts, safe_name(stem, "document", 140) + _ext(file_name, mime)


def _with_id(name: str, doc_id: uuid.UUID) -> str:
    stem, dot, ext = name.rpartition(".")
    return f"{stem} [{str(doc_id)[:8]}].{ext}" if dot else f"{name} [{str(doc_id)[:8]}]"


def unique_in_storage(db: Session, sf: StoredFile, parts: list[str], name: str) -> str:
    """Numele rămâne simplu; `[id8]` doar dacă alt fișier al organizației are deja exact aceeași cale."""
    taken = db.scalar(select(StoredFile.id).where(StoredFile.organization_id == sf.organization_id, StoredFile.id != sf.id,
                                                  StoredFile.desired_path == join_path(parts, name)).limit(1))  # fmt: skip
    return _with_id(name, sf.document_id) if taken is not None else name


# ─────────────────────────────── previzualizare / aplicare / zip ───────────────────────────────


@dataclass
class Item:
    document_id: uuid.UUID
    doc_number: str | None
    doc_date: date | None
    path: str
    current: str | None
    action: str  # same / move / upload / zip_only


@dataclass
class ArrangePlan:
    items: list[Item] = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def _documents_with_original(db: Session, org: uuid.UUID, year: int | None) -> list[tuple[Document, str | None, str | None, StoredFile | None]]:
    stored = {sf.document_id: sf for sf in db.scalars(select(StoredFile).where(StoredFile.organization_id == org, StoredFile.document_id.is_not(None)))}
    scanned = set(db.scalars(select(ScannedFile.document_id).where(ScannedFile.organization_id == org)))
    ids = set(stored) | scanned
    if not ids:
        return []
    q = select(Document).where(Document.id.in_(ids), Document.organization_id == org, Document.deletion_mark.is_not(True))
    out = []
    for doc in db.scalars(q.order_by(Document.doc_date, Document.doc_number)):
        if year and (doc.doc_date is None or doc.doc_date.year != year):
            continue
        sf = stored.get(doc.id)
        out.append((doc, (sf.file_name if sf else None) or doc.file_name, (sf.mime_type if sf else None) or doc.mime_type, sf))
    return out


def plan(db: Session, org: uuid.UUID, year: int | None = None, connected: bool = True) -> ArrangePlan:
    result = ArrangePlan()
    seen: dict[str, uuid.UUID] = {}
    for doc, name, mime, sf in _documents_with_original(db, org, year):
        parts, fname = project_placement(db, doc, name, mime)
        path = join_path(parts, fname)
        if path in seen and seen[path] != doc.id:
            path = join_path(parts, _with_id(fname, doc.id))
        seen[path] = doc.id
        if sf is None:
            action = "upload" if connected else "zip_only"
        elif sf.remote_path == path or (sf.remote_path is None and sf.desired_path == path):
            action = "same"
        else:
            action = "move"
        result.items.append(Item(doc.id, doc.doc_number, doc.doc_date, path, sf.remote_path if sf else None, action))
    for it in result.items:
        result.counts[it.action] = result.counts.get(it.action, 0) + 1
    return result


def apply(db: Session, org: uuid.UUID, conn) -> dict:
    """Trece conexiunea pe aranjarea pe proiecte, pune la încărcare scanurile fără fișier în stocare și mută restul."""
    from app.storage.service import reconcile_org, register_document

    conn.layout = "project"
    db.flush()
    uploaded = 0
    for doc, name, mime, sf in _documents_with_original(db, org, None):
        if sf is None:
            scan = db.get(ScannedFile, doc.id)
            if scan is not None and scan.content and register_document(db, doc, scan.content, name, mime):
                uploaded += 1
    moved = reconcile_org(db, org)
    return {"queued_uploads": uploaded, "queued_moves": moved}


def to_zip(db: Session, org: uuid.UUID, year: int | None = None) -> tuple[bytes, list[str]]:
    """Aceeași aranjare, descărcată ca arhivă zip (când Drive nu e conectat)."""
    from app.donor_reports.folders import original

    buf, missing = io.BytesIO(), []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for it in plan(db, org, year, connected=False).items:
            data, _, _ = original(db, it.document_id)
            if not data:
                missing.append(it.path)
                continue
            z.writestr(it.path, data)
        if missing:
            z.writestr("LIPSESC.txt", "Documente al căror fișier nu s-a putut citi:\n" + "\n".join(missing))
    return buf.getvalue(), missing


# ─────────────────────────────── import mape confirmative ───────────────────────────────

_DATE_RES = (
    (re.compile(r"(?<!\d)(\d{4})[-_.](\d{2})[-_.](\d{2})(?!\d)"), (1, 2, 3)),
    (re.compile(r"(?<!\d)(\d{2})[-_.](\d{2})[-_.](\d{4})(?!\d)"), (3, 2, 1)),
)
_AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)[.,](\d{2})(?![\d])")


def plain(text: str | None) -> str:
    t = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in t if not unicodedata.combining(ch))


def clues(path: str) -> dict:
    """Numerele, sumele, datele și cuvintele din calea fișierului (mape + nume)."""
    text = path.rsplit(".", 1)[0] if "." in path.rsplit("/", 1)[-1] else path
    dates = set()
    for rx, (yi, mi, di) in _DATE_RES:
        for m in rx.finditer(text):
            try:
                dates.add(date(int(m.group(yi)), int(m.group(mi)), int(m.group(di))))
            except ValueError:
                pass
    amounts = set()
    no_dates = text
    for rx, _ in _DATE_RES:
        no_dates = rx.sub(" ", no_dates)
    for m in _AMOUNT_RE.finditer(no_dates):
        try:
            amounts.add(Decimal(re.sub(r"[ \u00a0]", "", m.group(1)) + "." + m.group(2)))
        except InvalidOperation:
            pass
    cleaned = plain(text)
    tokens = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", cleaned)) | set(re.findall(r"[a-z0-9]+", cleaned))
    return {"dates": dates, "amounts": amounts, "tokens": tokens, "text": cleaned}


def _number_keys(number: str | None) -> set[str]:
    n = plain(number).strip()
    if not n:
        return set()
    keys = {n, re.sub(r"[^a-z0-9]", "", n)}
    digits = re.sub(r"\D", "", n)
    if len(digits) >= 3:
        keys.add(digits.lstrip("0") or digits)
    return {k for k in keys if len(k) >= 2}


@dataclass
class Candidate:
    document_id: uuid.UUID
    label: str
    score: int
    reasons: list[str]
    has_original: bool


def _candidates(db: Session, org: uuid.UUID) -> list[tuple[Document, str | None]]:
    return db.execute(
        select(Document, Counterparty.name).outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
        .where(Document.organization_id == org, Document.deletion_mark.is_not(True), Document.doc_number.is_not(None))
        .order_by(Document.doc_date.desc()).limit(20000)
    ).all()  # fmt: skip


def match(db: Session, org: uuid.UUID, paths: list[str], limit: int = 3) -> dict[str, list[Candidate]]:
    docs = _candidates(db, org)
    with_original = set(db.scalars(select(ScannedFile.document_id).where(ScannedFile.organization_id == org)))
    with_original |= set(db.scalars(select(StoredFile.document_id).where(StoredFile.organization_id == org, StoredFile.document_id.is_not(None),
                                                                         StoredFile.mime_type.not_ilike("%xml%"))))  # fmt: skip
    out: dict[str, list[Candidate]] = {}
    for path in paths:
        c = clues(path)
        found = []
        for doc, partner in docs:
            score, why = 0, []
            keys = _number_keys(doc.doc_number)
            digits_tokens = {t.lstrip("0") or t for t in c["tokens"] if t.isdigit()}
            if keys & c["tokens"] or (keys & digits_tokens and any(len(k) >= 3 for k in keys & digits_tokens)):
                score += 3
                why.append("numărul")
            if doc.total_amount is not None and Decimal(doc.total_amount) in c["amounts"]:
                score += 2
                why.append("suma")
            if doc.doc_date is not None and doc.doc_date in c["dates"]:
                score += 2
                why.append("data")
            words = [w for w in re.findall(r"[a-z0-9]+", plain(partner)) if len(w) >= 4 and w not in ("srl", "societatea", "asociatia", "obsteasca")]
            if words and any(w in c["text"] for w in words):
                score += 1
                why.append("partenerul")
            if score >= 3:
                label = " ".join(x for x in (f"{doc.doc_date:%d.%m.%Y}" if doc.doc_date else "", f"nr. {doc.doc_number}",
                                             partner or "", f"{doc.total_amount} lei" if doc.total_amount is not None else "") if x)  # fmt: skip
                found.append(Candidate(doc.id, label, score, why, doc.id in with_original))
        found.sort(key=lambda x: (-x.score, x.label))
        out[path] = found[:limit]
    return out


def read_zip(data: bytes, single_name: str) -> dict[str, bytes]:
    """Fișierele arhivei (fără mape goale și fișiere ascunse); un singur fișier neîmpachetat rămâne cu numele lui."""
    if data[:2] != b"PK" or single_name.lower().endswith((".docx", ".xlsx")):
        return {single_name: data}
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename
            base = name.rsplit("/", 1)[-1]
            if info.is_dir() or not base or base.startswith((".", "~$")) or "__MACOSX" in name:
                continue
            if info.file_size > 20 * 1024 * 1024:
                continue
            files[name] = z.read(info)
    return files


def mime_of(name: str) -> str:
    return MIME.get(_ext(name, None), "application/octet-stream")


def attach(db: Session, doc: Document, name: str, data: bytes) -> str:
    """Pune fișierul ca original al documentului; întoarce „attached” sau motivul pentru care nu s-a pus."""
    from app.storage.service import get_connection, queue_upload, register_document

    mime = mime_of(name)
    short = name.rsplit("/", 1)[-1][:200]
    prev = db.scalar(select(StoredFile).where(StoredFile.document_id == doc.id))
    if db.get(ScannedFile, doc.id) is not None or (prev is not None and "xml" not in (prev.mime_type or "")):
        return "documentul are deja original"
    db.add(ScannedFile(document_id=doc.id, organization_id=doc.organization_id, content=data, note=ATTACHED_NOTE))
    if not doc.file_name:
        doc.file_name, doc.mime_type = short, mime
    db.flush()
    if prev is not None:  # e-Factura: XML-ul arhivat lasă locul scanului (ca la „Atașează originalul”)
        prev.content, prev.file_name, prev.mime_type, prev.size_bytes = data, short, mime, len(data)
        prev.remote_id = prev.remote_url = prev.remote_path = None
        prev.status, prev.last_error, prev.attempts = "pending", None, 0
        db.flush()
        queue_upload(db, prev.id)
    elif get_connection(db, doc.organization_id) is not None:
        register_document(db, doc, data, short, mime)
    return "attached"
