"""Lista pentru proiectul salarial după șablonul MAIB („Cerere plată salarii” → „Import din fișier” → „Descărcați
șablon”): coloanele Nume, Prenume, IDNP, IBAN, Suma Salariu, în formatele txt (^), csv (,), dbf și xls(x).

dbf: NUME C35, PRENUME C35, IDNP C15, IBAN C32, SUMA_SALAR N15.2, fără rând gol. Diacriticele se scriu fără semne
(ă/â → a, î → i, ș → s, ț → t), cum primește banca în fișierele fără Unicode."""

import io
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from app.bank.exporters import write_dbf

FORMATS = ("dbf", "csv", "txt", "xlsx")
HEAD = ["Nume", "Prenume", "IDNP", "IBAN", "Suma Salariu"]
DBF_FIELDS = [
    {"name": "NUME", "type": "C", "length": 35},
    {"name": "PRENUME", "type": "C", "length": 35},
    {"name": "IDNP", "type": "C", "length": 15},
    {"name": "IBAN", "type": "C", "length": 32},
    {"name": "SUMA_SALAR", "type": "N", "length": 15, "decimals": 2},
]


@dataclass
class SalaryRow:
    full_name: str
    idnp: str
    iban: str
    amount: Decimal


def ascii_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def split_name(full_name: str) -> tuple[str, str]:
    """„Nume Prenume [Patronimic]” → (Nume, Prenume …), ca în lista angajaților."""
    parts = ascii_text(full_name).split(" ", 1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def write(rows: list[SalaryRow], fmt: str) -> bytes:
    if fmt not in FORMATS:
        raise ValueError(f"formatul {fmt}: dbf, csv, txt sau xlsx")
    data = [[*split_name(r.full_name), r.idnp, r.iban.replace(" ", "").upper(), Decimal(r.amount)] for r in rows]
    if fmt == "dbf":
        return write_dbf(DBF_FIELDS, data, "cp1251")
    if fmt == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        ws.append(HEAD)
        for n, p, idnp, iban, amount in data:
            ws.append([n, p, idnp, iban, float(amount)])
            ws.cell(row=ws.max_row, column=3).number_format = "@"
            ws.cell(row=ws.max_row, column=5).number_format = "0.00"
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    sep, head = (",", HEAD) if fmt == "csv" else ("^", [*HEAD[:4], "Suma_Salariu"])
    lines = [sep.join(head)] + [sep.join([n, p, idnp, iban, f"{amount:.2f}"]) for n, p, idnp, iban, amount in data]
    return ("\r\n".join(lines) + "\r\n").encode("cp1251", errors="replace")
