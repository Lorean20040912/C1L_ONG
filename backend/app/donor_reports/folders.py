"""Mapele cu documentele confirmative ale raportului, aranjate ca la finanțator:

    Raport 2 01.05.2026 - 31.08.2026/
      0. Documente adiționale/
      1 Costuri de personal/1.1.1 Coordonator/06 iunie 2026/PLATA SALARIULUI.pdf, IMP PE VENIT.pdf, CAM.pdf, CAS.pdf, Borderou.pdf
      2.3.2 Afiș/factura….pdf, ordin de plata 45.pdf
      7.1.3 Telefon/06 iunie 2026/factura….pdf, ordin de plata….pdf

Luna apare ca submapă doar când linia are plăți în mai multe luni. Fiecare fișier vine din originalul documentului
(scan, fișier încărcat, original arhivat) sau din fișierele adăugate la raport; ce lipsește se arată cu roșu.
"""

import io
import re
import uuid
import zipfile
from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.documents.models import Document, Invoice, PaymentOrder
from app.donor_reports.models import DonorReport, DonorReportFile, DonorReportRow
from app.donor_reports.service import MONTHS, grant_lines
from app.fix6.models import ScannedFile
from app.storage.models import StorageConnection, StoredFile

KIND_FILE = {"salary": "PLATA SALARIULUI", "income_tax": "IMP PE VENIT", "cnam": "CAM", "cnas": "CAS"}
EXT = {"application/pdf": ".pdf", "image/webp": ".webp", "image/heic": ".heic", "image/png": ".png", "image/jpeg": ".jpg", "text/xml": ".xml", "application/xml": ".xml"}


def safe(s: str | None, limit: int = 80) -> str:
    s = re.sub(r'[\\/:*?"<>|\n\r\t]+', " ", s or "").strip(" .")
    return re.sub(r"\s{2,}", " ", s)[:limit].strip() or "fără nume"


def _short(name: str) -> str:
    """Denumirea liniei fără „Act.1 …”, fără paranteze lungi — cât să încapă în numele mapei."""
    n = re.sub(r"^\s*act(ivitatea)?\.?\s*[\d.,]+\s*", "", name or "", flags=re.I)
    n = re.sub(r"\s*\([^)]{25,}\)", "", n)
    return safe(n, 60)


def original(db: Session, doc_id: uuid.UUID) -> tuple[bytes | None, str | None, str | None]:
    """(conținut, mime, nume) al originalului documentului — fără descărcare din stocare dacă există local."""
    doc = db.get(Document, doc_id)
    if doc is None:
        return None, None, None
    sf = db.get(ScannedFile, doc_id)
    if sf is not None and sf.content:
        return sf.content, doc.mime_type, doc.file_name
    st = db.scalar(select(StoredFile).where(StoredFile.document_id == doc_id))
    if st is not None:
        if st.content:
            return st.content, st.mime_type, st.file_name
        if st.remote_id and st.connection_id:
            from app.storage.base import StorageError
            from app.storage.service import build_backend

            conn = db.get(StorageConnection, st.connection_id)
            try:
                return build_backend(conn).download(st.remote_id), st.mime_type, st.file_name
            except (StorageError, Exception):  # noqa: BLE001 — stocarea indisponibilă: fișierul apare ca lipsă
                return None, st.mime_type, st.file_name
    return None, doc.mime_type, doc.file_name


def _mime(db: Session, doc_id: uuid.UUID, doc: Document) -> str:
    """Felul fișierului care chiar există (scanul sau originalul din arhivă, ex. XML-ul din e-Factura)."""
    if db.get(ScannedFile, doc_id) is None:
        st = db.scalar(select(StoredFile.mime_type).where(StoredFile.document_id == doc_id))
        if st:
            return st
    return doc.mime_type or "application/pdf"


def _has(db: Session, doc_id: uuid.UUID) -> bool:
    if db.get(ScannedFile, doc_id) is not None:
        return True
    return db.scalar(select(StoredFile.id).where(StoredFile.document_id == doc_id)) is not None


def root_name(report: DonorReport) -> str:
    return safe(f"Raport {report.number} {report.period_start:%d.%m.%Y} - {report.period_end:%d.%m.%Y}", 90)


def tree(db: Session, report: DonorReport) -> list[dict]:
    """Lista fișierelor: `{path: [mape…], name, doc_id | file_id | borderou, missing}`."""
    lines = grant_lines(db, report.grant_id)
    rows = [r for r in db.scalars(select(DonorReportRow).where(DonorReportRow.report_id == report.id).order_by(DonorReportRow.position))
            if not r.excluded]  # fmt: skip
    files = list(db.execute(select(DonorReportFile.id, DonorReportFile.row_id, DonorReportFile.budget_line_id, DonorReportFile.file_name)
                            .where(DonorReportFile.report_id == report.id)).all())  # fmt: skip
    def period_of(r) -> tuple[int, int] | None:
        """Luna mapei: la salarii și contribuții — luna salariului (ca „04 aprilie 2026” cu CAM, CAS, IMP, PLATA), altfel luna plății."""
        if r.kind in KIND_FILE:
            for text in ((r.description or "").lower(), (r.docs_text or "").lower()):  # „luna 10.2026”, nu data „01.01.2026”
                m = re.search(r"(?<![\d.])(\d{2})\.(\d{4})\b", text)
                if m and 1 <= int(m.group(1)) <= 12:
                    return int(m.group(2)), int(m.group(1))
                m = re.search(r"\b(" + "|".join(MONTHS) + r")\s+(\d{4})\b", text)
                if m:
                    return int(m.group(2)), MONTHS.index(m.group(1)) + 1
        return (r.pay_date.year, r.pay_date.month) if r.pay_date else None

    months_per_line: dict = defaultdict(set)
    for r in rows:
        if period_of(r):
            months_per_line[r.budget_line_id].add(period_of(r))
    salary_lines = {r.budget_line_id for r in rows if r.kind in KIND_FILE}

    def line_path(lid) -> list[str]:
        ln = lines.get(lid)
        if ln is None:
            return ["Fără linie de buget"]
        parts = [safe(f"{ln.code} {_short(ln.name)}")]
        if lid in salary_lines and ln.parent_id in lines:
            top = lines[ln.parent_id]
            while top.parent_id in lines:
                top = lines[top.parent_id]
            parts.insert(0, safe(f"{top.code} {_short(top.name)}"))
        return parts

    out: list[dict] = []
    seen: set = set()

    def add(path, name, **src):
        key = ("/".join(path), name)
        n = 2
        base, ext = (name.rsplit(".", 1) + [""])[:2] if "." in name else (name, "")
        while key in seen:
            name = f"{base} ({n}).{ext}" if ext else f"{base} ({n})"
            key = ("/".join(path), name)
            n += 1
        seen.add(key)
        out.append({"path": path, "name": name, **src})

    borderou_done: set = set()
    for r in rows:
        path = line_path(r.budget_line_id)
        per = period_of(r)
        if per and len(months_per_line[r.budget_line_id]) > 1:
            path = path + [f"{per[1]:02d} {MONTHS[per[1] - 1]} {per[0]}"]
        row_files = [f for f in files if f.row_id == r.id]
        for raw in r.doc_ids or []:
            did = uuid.UUID(raw)
            doc = db.get(Document, did)
            if doc is None:
                continue
            mime = _mime(db, did, doc)
            is_po = db.scalar(select(PaymentOrder.id).where(PaymentOrder.document_id == did)) is not None
            is_inv = db.scalar(select(Invoice.id).where(Invoice.document_id == did)) is not None
            if is_po and r.kind in KIND_FILE:
                stem = KIND_FILE[r.kind]
            elif is_po:
                stem = f"ordin de plata {doc.doc_number or ''}".strip()
            elif is_inv:
                stem = f"factura {doc.doc_number or ''}".strip()
            else:
                stem = f"{doc.doc_number or 'document'}"
            key = ("/".join(path), did)
            if key in seen:
                continue
            seen.add(key)
            has = _has(db, did)
            if not has and row_files:
                continue  # documentul fără scan e acoperit de fișierele atașate la rând
            if not has and is_po:  # ordinul fără original: copia generată de program, dar originalul băncii rămâne de adus
                add(path, safe(f"{stem} (copie din program)") + ".pdf", po_pdf=str(did), row_id=str(r.id), missing=True)
                continue
            add(path, safe(stem) + EXT.get(mime, ".pdf"), doc_id=str(did), row_id=str(r.id), missing=not has)
        if r.kind in KIND_FILE:
            if per and ("/".join(path), per) not in borderou_done:
                borderou_done.add(("/".join(path), per))
                add(path, f"Borderou de calcul {per[1]:02d}.{per[0]}.pdf", borderou=f"{per[0]}-{per[1]:02d}", missing=False)
        for f in row_files:
            add(path, safe(f.file_name, 120), file_id=str(f.id), missing=False)
        if not r.doc_ids and not row_files:  # plata fără niciun document: se vede cu roșu ce trebuie adus
            label = " ".join(x for x in (r.pay_doc or "", r.payee or r.description or "") if x) or "plată"
            add(path, safe(f"{label} (documente lipsă)", 120) + ".pdf", row_id=str(r.id), missing=True)
    for f in files:
        if f.row_id is None:
            path = line_path(f.budget_line_id) if f.budget_line_id else ["0. Documente adiționale"]
            add(path, safe(f.file_name, 120), file_id=str(f.id), missing=False)
    if not any(x["path"][:1] == ["0. Documente adiționale"] for x in out):
        out.insert(0, {"path": ["0. Documente adiționale"], "name": None, "missing": False})
    return out


def content(db: Session, report: DonorReport, item: dict) -> tuple[bytes | None, str]:
    if item.get("doc_id"):
        data, mime, _ = original(db, uuid.UUID(item["doc_id"]))
        return data, mime or "application/octet-stream"
    if item.get("file_id"):
        f = db.get(DonorReportFile, uuid.UUID(item["file_id"]))
        return (f.content, f.mime_type or "application/octet-stream") if f else (None, "")
    if item.get("po_pdf"):
        return payment_order_pdf(db, uuid.UUID(item["po_pdf"])), "application/pdf"
    if item.get("borderou"):
        from app.l5 import borderou

        y, m = map(int, item["borderou"].split("-"))
        try:
            return borderou.to_pdf(borderou.build(db, report.organization_id, y, m)), "application/pdf"
        except Exception:  # noqa: BLE001 — luna fără salarii calculate
            return None, ""
    return None, ""


def to_zip(db: Session, report: DonorReport, extra: dict[str, bytes] | None = None) -> tuple[bytes, list[str]]:
    buf = io.BytesIO()
    missing: list[str] = []
    root = root_name(report)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for item in tree(db, report):
            folder = "/".join([root, *item["path"]])
            if item["name"] is None:
                z.writestr(folder + "/", b"")
                continue
            data, _ = content(db, report, item)
            if data is None or item.get("missing"):
                missing.append(f"{'/'.join(item['path'])}/{item['name']}")
            if data is None:
                continue
            z.writestr(f"{folder}/{item['name']}", data)
        for name, data in (extra or {}).items():
            z.writestr(f"{root}/{name}", data)
        if missing:
            z.writestr(f"{root}/LIPSESC.txt", "Documente fără original în program:\n" + "\n".join(missing))
    return buf.getvalue(), missing


def to_storage(db: Session, report: DonorReport, backend, extra: dict[str, bytes] | None = None, base: list[str] | None = None) -> dict:
    """Pune mapele în stocarea aleasă (Google Drive sau mapa de pe calculator)."""
    root = [*(base or []), root_name(report)]
    done, missing, errors = 0, [], []
    for item in tree(db, report):
        if item["name"] is None:
            continue
        data, mime = content(db, report, item)
        if data is None or item.get("missing"):
            missing.append(f"{'/'.join(item['path'])}/{item['name']}")
        if data is None:
            continue
        try:
            backend.upload([*root, *item["path"]], item["name"], data, mime)
            done += 1
        except Exception as exc:  # noqa: BLE001 — se raportează, celelalte fișiere merg mai departe
            errors.append(f"{item['name']}: {exc}")
    for name, data in (extra or {}).items():
        try:
            backend.upload(root, name, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            done += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
    return {"uploaded": done, "missing": missing, "errors": errors, "folder": "/".join(root)}


def month_label(d: date) -> str:
    return f"{d.month:02d} {MONTHS[d.month - 1]} {d.year}"


def payment_order_pdf(db: Session, doc_id: uuid.UUID) -> bytes | None:
    """Copia ordinului de plată din datele programului — pentru mapă, până se aduce ordinul din bancă (cu ștampila / semnătura
    băncii). Nu e formularul băncii și scrie asta pe ea."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.bank.models import BankAccount
    from app.catalogs.models import Counterparty
    from app.l7.tabular import _register_fonts
    from app.workspaces.models import Organization

    doc = db.get(Document, doc_id)
    po = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc_id))
    if doc is None or po is None:
        return None
    org = db.get(Organization, doc.organization_id)
    acc = db.get(BankAccount, po.bank_account_id) if po.bank_account_id else None
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    font, bold = _register_fonts()
    p = lambda s, f=font, sz=10: Paragraph(str(s or "—"), ParagraphStyle("x", fontName=f, fontSize=sz, leading=sz + 3))  # noqa: E731
    amount = f"{(doc.total_amount or 0):,.2f}".replace(",", " ").replace(".", ",")
    try:
        payer_iban = acc.iban if acc else None
    except Exception:  # noqa: BLE001 — cheia de criptare schimbată: IBAN-ul nu se poate citi
        payer_iban = None
    rows = [["Plătitor", p(getattr(org, "name", None))], ["IDNO plătitor", p(getattr(org, "idno", None))],
            ["Contul plătitorului", p(" · ".join(x for x in (payer_iban, getattr(acc, "bank_name", None)) if x))],
            ["Beneficiar", p(po.beneficiary_name or getattr(cp, "name", None))], ["IDNO beneficiar", p(po.beneficiary_idno)],
            ["Contul beneficiarului", p(po.beneficiary_iban)], ["Suma", p(f"{amount} {doc.currency or 'MDL'}", bold, 11)],
            ["Destinația plății", p(po.purpose)]]  # fmt: skip
    tbl = Table([[p(a, bold, 9), b] for a, b in rows], colWidths=[48 * mm, 122 * mm])
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, "#888888"), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm).build([
        p(f"Ordin de plată nr. {doc.doc_number or '—'} din {doc.doc_date.strftime('%d.%m.%Y') if doc.doc_date else '—'}", bold, 14),
        Spacer(1, 3 * mm),
        p("Copie făcută de program din datele plății. Nu este formularul băncii: originalul (din banca online sau cu ștampila "
          "băncii) se pune în mapă în locul ei.", font, 8),
        Spacer(1, 6 * mm), tbl])  # fmt: skip
    return buf.getvalue()
