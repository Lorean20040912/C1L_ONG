"""Verificarea ordinelor înainte de exportul în bancă și alegerea formatului după banca contului plătitor.

Tot ce ar respinge banca se vede aici, pe fiecare ordin, înainte să se creeze fișierul: IBAN-uri (cifre de control),
codul fiscal, denumirea, suma, destinația, numărul, valuta. Avertismentele nu opresc exportul.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bank.exporters import clean_doc_number, clean_purpose, is_treasury, treasury_purpose
from app.bank.models import BankAccount, BankFormat
from app.catalogs.models import Counterparty
from app.core import iban as ib
from app.core.enums import PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.workspaces.models import Organization

EXPORT = "export_payments"
# BIC-ul băncii plătitorului → profilul de export standard (docs/09: ce primește fiecare bancă)
FORMAT_BY_BIC = {
    "AGRNMD2X": "MAIB",
    "MOBBMD22": "OTP Bank",
    "FTMDMD2X": "FinComBank",
    "VICBMD2X": "Victoriabank / Moldindconbank (BS-Client)",
    "MOLDMD2X": "Victoriabank / Moldindconbank (BS-Client)",
    "ENEGMD22": "Victoriabank / Moldindconbank (BS-Client)",
    "PRCBMD22": "Victoriabank / Moldindconbank (BS-Client)",
}
STATUS = {"draft": "de trimis", "exported": "exportat", "executed": "executat"}


@dataclass
class OrderCheck:
    document_id: uuid.UUID
    doc_number: str | None
    bank_account_id: uuid.UUID | None
    format_id: uuid.UUID | None = None
    format_name: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def bank_bic(bank: BankAccount) -> str | None:
    return ib.info(bank.iban).bic or (bank.bank_code if bank.bank_code and len(bank.bank_code) in (8, 11) else None)


def format_for_bank(db: Session, organization_id: uuid.UUID, bank: BankAccount) -> BankFormat | None:
    """Profilul de export al băncii contului: cel propriu al organizației, altfel cel standard."""
    name = FORMAT_BY_BIC.get(bank_bic(bank) or "")
    if not name:
        return None
    rows = list(db.scalars(select(BankFormat).where(BankFormat.direction == EXPORT, BankFormat.bank_name == name,
                                               BankFormat.organization_id.in_([organization_id]) | BankFormat.organization_id.is_(None))))  # fmt: skip
    return sorted(rows, key=lambda f: f.organization_id is None)[0] if rows else None


def purpose_limit(fmt: BankFormat | None) -> int | None:
    """Câte caractere din destinație primește formatul (OTP 210, MAIB DE1 + DE2); None = fără limită cunoscută."""
    if fmt is None:
        return None
    layout = fmt.layout or {}
    if layout.get("exporter") == "client_bank_exchange" or layout.get("purpose_length"):
        return int(layout.get("purpose_length", 210))
    sizes = [f.get("part_length", f.get("length")) for f in layout.get("fields", []) if f.get("value") == "purpose"]
    return sum(sizes) if sizes and all(sizes) else None


def check_orders(
    db: Session,
    organization_id: uuid.UUID,
    rows: list[tuple[Document, PaymentOrder]],
    fmt: BankFormat | None = None,
    force: bool = False,
    today: date | None = None,
) -> list[OrderCheck]:
    org = db.get(Organization, organization_id)
    today = today or date.today()
    banks: dict[uuid.UUID, BankAccount] = {}
    formats: dict[uuid.UUID, BankFormat | None] = {}
    numbers: dict[tuple, int] = {}
    for doc, order in rows:
        if order.bank_account_id:
            key = (order.bank_account_id, clean_doc_number(doc.doc_number))
            numbers[key] = numbers.get(key, 0) + 1
    out = []
    for doc, order in rows:
        refresh_beneficiary(db, doc, order)
        c = OrderCheck(doc.id, doc.doc_number, order.bank_account_id)
        err, warn = c.errors.append, c.warnings.append
        if doc.deletion_mark:
            err("este marcat pentru ștergere")
        if order.direction != PaymentDirection.outgoing:
            err("este o încasare — se exportă doar plățile")
        bank = None
        if order.bank_account_id:
            if order.bank_account_id not in banks:
                banks[order.bank_account_id] = db.get(BankAccount, order.bank_account_id)
            bank = banks[order.bank_account_id]
        if bank is None:
            err("nu are contul bancar plătitor")
        else:
            if e := ib.error(bank.iban):
                err(f"IBAN-ul plătitorului: {e}")
            if bank.id not in formats:
                formats[bank.id] = fmt or format_for_bank(db, organization_id, bank)
            chosen = formats[bank.id]
            if chosen is None:
                err(f"nu se știe formatul băncii {bank.bank_name or bank.iban} — alegeți formatul")
            else:
                c.format_id, c.format_name = chosen.id, chosen.bank_name
                expected = FORMAT_BY_BIC.get(bank_bic(bank) or "")
                if fmt and expected and chosen.bank_name != expected:
                    warn(f"contul e la {bank.bank_name or expected}, iar formatul ales e {chosen.bank_name} — banca poate refuza fișierul")
                text = clean_purpose(order.purpose)
                if (chosen.layout or {}).get("treasury_format") and is_treasury(order.beneficiary_iban):
                    text = treasury_purpose(order.purpose, doc.total_amount or 0, org.idno or "", org.name or "")
                if (limit := purpose_limit(chosen)) and len(text) > limit:
                    warn(f"destinația are {len(text)} caractere — se taie la {limit}")
            if (doc.currency or bank.currency) != "MDL":
                err(f"plata în {doc.currency or bank.currency} se trimite prin formularul SWIFT al băncii, nu prin fișier")
        if not re.fullmatch(r"\d{13}", org.idno or ""):
            err("codul fiscal (IDNO) al organizației nu are 13 cifre — completați-l în Administrare")
        if not order.beneficiary_iban:
            err("nu are IBAN-ul beneficiarului — alegeți „Contul beneficiarului” în ordin")
        else:
            info = ib.info(order.beneficiary_iban)
            if info.error:
                err(f"IBAN-ul beneficiarului: {info.error}")
            elif bank and info.iban == ib.normalize(bank.iban):
                err("IBAN-ul beneficiarului este chiar contul plătitor")
        if not (order.beneficiary_name or "").strip():
            err("nu are denumirea beneficiarului")
        resident = is_resident(db, doc, order)
        idno = (order.beneficiary_idno or "").strip()
        if resident and not re.fullmatch(r"\d{13}", idno):
            err("codul fiscal al beneficiarului (IDNO / IDNP) trebuie să aibă 13 cifre" if idno else "nu are codul fiscal al beneficiarului (IDNO / IDNP)")
        if not doc.total_amount or doc.total_amount <= 0:
            err("suma trebuie să fie pozitivă")
        if not clean_purpose(order.purpose):
            err("nu are destinația plății")
        number = clean_doc_number(doc.doc_number)
        if not number:
            err("numărul ordinului trebuie să conțină cifre")
        elif numbers.get((order.bank_account_id, number), 0) > 1:
            warn(f"numărul {number} se repetă în acest lot")
        if order.bank_status in ("exported", "executed") and not force:
            err(f"a fost deja {STATUS[order.bank_status]} — bifați „exportă din nou” dacă trebuie retrimis")
        if doc.doc_date and doc.doc_date < today:
            warn(f"data ordinului ({doc.doc_date:%d.%m.%Y}) e în trecut — banca îl execută cu data de azi sau îl refuză")
        if not doc.is_posted:
            warn("nu este înregistrat în contabilitate")
        out.append(c)
    return out


def is_resident(db: Session, doc: Document, order: PaymentOrder) -> bool:
    """Nerezident: IBAN din altă țară sau contrapartida marcată nerezidentă."""
    if order.beneficiary_iban and not ib.normalize(order.beneficiary_iban).startswith("MD"):
        return False
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    return not (cp and cp.is_resident is False)


def refresh_beneficiary(db: Session, doc: Document, order: PaymentOrder) -> None:
    """Ordinul netrimis încă la bancă preia din fișa beneficiarului ce lipsește (denumirea, IDNO) —
    de ex. IDNO-ul completat după ce s-a creat ordinul. Ce s-a trimis deja nu se schimbă."""
    if order.bank_status in ("exported", "executed") or not doc.counterparty_id:
        return
    cp = db.get(Counterparty, doc.counterparty_id)
    if cp is None:
        return
    if not (order.beneficiary_name or "").strip():
        order.beneficiary_name = cp.name
    if not (order.beneficiary_idno or "").strip() and cp.idno:
        order.beneficiary_idno = cp.idno
