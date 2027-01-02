"""Încărcarea registrelor publice în tabelul `registry_companies`.

- RSUD, întreprinderile (ASP, XLSX): IDNO, denumirea, forma org.-juridică, adresa, CUATM, conducătorii,
  genurile de activitate, data înregistrării / lichidării. Aici sunt SRL, SA, ÎI și gospodăriile țărănești.
- RSUD, organizațiile necomerciale (ASP, XLSX): asociații obștești, fundații, instituții private...
- SFS, lista plătitorilor de TVA la sfârșitul anului (PDF) și listele trimestriale ale celor anulați (PDF).

Fondatorii (persoane fizice) nu se păstrează: pentru contabilitate ajung denumirea, adresa și conducătorul.
"""

import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session


BATCH = 2000
IDNO_RX = re.compile(r"^\d{13}$")


def _plain(value: str) -> str:
    """Fără diacritice (ASP scrie „ţ/ş” cu sedilă, alții „ț/ș” cu virgulă), litere mici."""
    s = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower().strip()


def entity_type_of(legal_form: str | None, source: str | None = None) -> str:
    """Forma organizatorico-juridică din registru → tipul entității din program."""
    f = _plain(legal_form or "")
    if "gospodari" in f and "asociati" not in f:
        return "gt"
    if f.startswith("intreprindere individuala"):
        return "ii"
    if f.startswith("societate cu raspundere limitata"):
        return "srl"
    if f.startswith("societate pe actiuni"):
        return "sa"
    if f in ("asociatie obsteasca", "miscare obsteasca", "asociatie"):
        return "ngo_association"
    if f in ("fundatie", "institutie privata"):
        return "ngo_foundation"
    if source == "rson":
        return "ngo_other"
    return "other"


def _idno(value) -> str | None:
    if value is None or value == "":
        return None
    s = str(int(value)) if isinstance(value, (int, float)) else str(value).strip()
    return s if IDNO_RX.match(s) else None


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value.strip()):
        d, m, y = value.strip().split(".")
        return date(int(y), int(m), int(d))
    return None


def _cuatm(value) -> str | None:
    if value in (None, "", 0):
        return None
    s = str(int(value)) if isinstance(value, (int, float)) else str(value).strip()
    return s.zfill(4) if s.isdigit() else s


def _director(value) -> str | None:
    """„NUME PRENUME [Administrator], ...” → primul conducător, fără rol."""
    if not value:
        return None
    first = str(value).split(",")[0]
    return re.sub(r"\s*\[.*?\]\s*", "", first).strip() or None


def _text(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


@dataclass
class Row:
    idno: str
    name: str
    legal_form: str | None
    address: str | None
    cuatm: str | None
    director: str | None
    caem: str | None
    registered_on: date | None
    liquidated_on: date | None
    source: str


def xlsx_as_of(path: str) -> date | None:
    """Data datelor din titlul foii ASP: „(starea pînă la 14.12.2026)”."""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True)
    try:
        for row in wb.worksheets[0].iter_rows(max_row=6, values_only=True):
            for cell in row:
                if isinstance(cell, str) and (found := re.findall(r"\d{2}\.\d{2}\.\d{4}", cell)):
                    return _date(found[-1])
    finally:
        wb.close()
    return None


def _header_index(rows: Iterator[tuple], first: str) -> tuple[int, Iterator[tuple]]:
    """Sare peste titlul foii până la rândul de antet care începe cu `first`."""
    for _ in range(20):
        row = next(rows)
        if row and isinstance(row[0], str) and row[0].strip().startswith(first):
            return 0, rows
    raise ValueError(f"Antetul „{first}” nu a fost găsit în fișier")


def read_rsud(path: str) -> Iterator[Row]:
    """Întreprinderile: IDNO | Data înreg. | Denumirea | Forma | Adresa | CUATM | Conducători | Fondatori | CAEM | Licențiate | Lichidare."""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True)
    ws = wb.worksheets[0]
    _, rows = _header_index(ws.iter_rows(values_only=True), "IDNO")
    for r in rows:
        idno = _idno(r[0])
        if not idno or not r[2]:
            continue
        yield Row(idno, str(r[2]).strip(), _text(r[3]), _text(r[4]), _cuatm(r[5]), _director(r[6]), _text(r[8]),
                  _date(r[1]), _date(r[10]), "rsud")  # fmt: skip
    wb.close()


def read_rson(path: str) -> Iterator[Row]:
    """Organizațiile necomerciale: IDNO | Data înreg. | Forma juridică | Denumirea | CUATM | Adresa | Conducător | Lichidare."""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True)
    ws = wb.worksheets[0]
    _, rows = _header_index(ws.iter_rows(values_only=True), "IDNO")
    for r in rows:
        idno = _idno(r[0])
        if not idno or not r[3]:
            continue
        form = r[2] if isinstance(r[2], str) else None
        yield Row(idno, str(r[3]).strip(), _text(form), _text(r[5]), _cuatm(r[4]), _director(r[6]), None,
                  _date(r[1]), _date(r[7]), "rson")  # fmt: skip
    wb.close()


VAT_LINE = re.compile(r"^\s*\d+\s+(\d{13}|E\d{12})\s+(.+?)\s+(\d{2}\.\d{2}\.\d{4})\s*$")
AS_OF = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s*$")


def pdf_lines(path: str) -> Iterator[str]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    try:
        for i in range(len(pdf)):
            yield from pdf[i].get_textpage().get_text_range().splitlines()
    finally:
        pdf.close()


def read_vat_pdf(path: str) -> tuple[date | None, list[tuple[str, str, date]]]:
    """Lista SFS (plătitori sau anulați): data listei (ultima dată din titlu) și rândurile (IDNO, denumire, dată)."""
    as_of, out = None, []
    for ln in pdf_lines(path):
        m = VAT_LINE.match(ln)
        if m:
            if IDNO_RX.match(m.group(1)):
                out.append((m.group(1), m.group(2).strip(), _date(m.group(3))))
        elif as_of is None and ("situa" in ln or "perioada" in ln):
            dates = re.findall(r"\d{2}\.\d{2}\.\d{4}", ln)
            as_of = _date(dates[-1]) if dates else None
    return as_of, out


def _batches(items: Iterable, size: int = BATCH) -> Iterator[list]:
    batch = []
    for it in items:
        batch.append(it)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


UPSERT = text(
    """
    INSERT INTO registry_companies (idno, name, legal_form, address, cuatm, director, caem, registered_on, liquidated_on, source)
    VALUES (:idno, :name, :legal_form, :address, :cuatm, :director, :caem, :registered_on, :liquidated_on, :source)
    ON CONFLICT (idno) DO UPDATE SET name = EXCLUDED.name, legal_form = EXCLUDED.legal_form, address = EXCLUDED.address,
        cuatm = EXCLUDED.cuatm, director = EXCLUDED.director, caem = EXCLUDED.caem, registered_on = EXCLUDED.registered_on,
        liquidated_on = EXCLUDED.liquidated_on, source = EXCLUDED.source
    """
)


def _record(db: Session, kind: str, resource: str, as_of: date | None, rows: int) -> None:
    db.execute(
        text(
            "INSERT INTO registry_imports (kind, resource, as_of, rows, imported_at) VALUES (:k, :r, :a, :n, now()) "
            "ON CONFLICT (kind) DO UPDATE SET resource = EXCLUDED.resource, as_of = EXCLUDED.as_of, rows = EXCLUDED.rows, "
            "imported_at = now()"
        ),
        {"k": kind, "r": resource, "a": as_of, "n": rows},
    )


def import_units(db: Session, rows: Iterable[Row], kind: str, resource: str, as_of: date | None) -> int:
    n = 0
    for batch in _batches(rows):
        db.execute(UPSERT, [vars(r) for r in batch])
        n += len(batch)
    _record(db, kind, resource, as_of, n)
    return n


def import_vat_payers(db: Session, as_of: date | None, rows: list[tuple[str, str, date]], resource: str) -> int:
    """Lista completă la o dată: cine nu mai e în listă își pierde marca de plătitor."""
    db.execute(text("UPDATE registry_companies SET vat_name = NULL, vat_registered_on = NULL, vat_cancelled_on = NULL"))
    for batch in _batches(rows):
        db.execute(
            text(
                "INSERT INTO registry_companies (idno, name, source, vat_name, vat_registered_on) "
                "VALUES (:i, :n, 'sfs_tva', :n, :d) "
                "ON CONFLICT (idno) DO UPDATE SET vat_name = EXCLUDED.vat_name, vat_registered_on = EXCLUDED.vat_registered_on"
            ),
            [{"i": i, "n": n, "d": d} for i, n, d in batch],
        )
    _record(db, "vat_payers", resource, as_of, len(rows))
    return len(rows)


def import_vat_cancelled(db: Session, as_of: date | None, rows: list[tuple[str, str, date]], resource: str, kind: str) -> int:
    """Anulările de după lista plătitorilor: se marchează doar dacă anularea e după înregistrare."""
    for batch in _batches(rows):
        db.execute(
            text(
                "UPDATE registry_companies SET vat_cancelled_on = :d WHERE idno = :i AND vat_registered_on IS NOT NULL "
                "AND vat_registered_on < :d AND (vat_cancelled_on IS NULL OR vat_cancelled_on < :d)"
            ),
            [{"i": i, "d": d} for i, _n, d in batch],
        )
    _record(db, kind, resource, as_of, len(rows))
    return len(rows)
