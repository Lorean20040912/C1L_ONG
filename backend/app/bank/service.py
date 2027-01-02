"""Importul extraselor și exportul ordinelor de plată (docs/09, docs/02 §6).

Import: fișier → rânduri normalizate (parsers) → cheia anti-dublură → contrapartida (IDNO, apoi IBAN)
→ propunerea de grant după istoric → ordin de plată-ciornă (sau legătura cu ordinul exportat deja)
→ contabilul confirmă și înregistrează (`post_transactions`).

Funcțiile nu fac commit (le face ruta).
"""

import hashlib
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.bank.classify import guess_operation
from app.bank.export_check import check_orders, is_resident
from app.bank.exporters import ExportError, ExportOrder, clean_doc_number, export_orders
from app.bank.models import (
    BankAccount,
    BankFormat,
    BankImport,
    BankTransaction,
    PaymentBatch,
)
from app.bank.parsers import ParseError, StatementRow, parse_amount, parse_statement
from app.bank.rates import RateError, fresh_rate
from app.catalogs.models import Account, Counterparty
from app.core import iban as ib
from app.core.crypto_bank import normalize_iban
from app.core.enums import DocumentType, PaymentDirection, SubcontoType
from app.documents.models import Document, PaymentOrder, PaymentOrderLine
from app.documents.posting import BASE_CURRENCY, order_kind, post_payment
from app.grants.models import Grant
from app.posting.engine import PostingError
from app.storage.service import register_bank_import
from app.treasury.service import OPS
from app.workspaces.models import Organization

IMPORT, EXPORT = "import_statement", "export_payments"
FILE_EXTENSIONS = {"dbf": "dbf", "xml": "xml", "csv": "csv", "txt": "txt", "dbo": "txt"}


class BankError(PostingError):
    """Eroare de date (→ 422)."""


def format_for(db: Session, organization_id: uuid.UUID, format_id: uuid.UUID, direction: str) -> BankFormat:
    fmt = db.get(BankFormat, format_id)
    if fmt is None or fmt.organization_id not in (None, organization_id):
        raise BankError("Profilul băncii nu a fost găsit")
    if fmt.direction != direction:
        raise BankError("Profilul ales nu este pentru " + ("importul extraselor" if direction == IMPORT else "export"))
    return fmt


def bank_account_for(db: Session, organization_id: uuid.UUID, bank_account_id: uuid.UUID) -> BankAccount:
    bank = db.get(BankAccount, bank_account_id)
    if bank is None or bank.organization_id != organization_id:
        raise BankError("Contul bancar nu aparține organizației")
    return bank


# ───────────────────────── import ─────────────────────────


def dedup_key(bank: BankAccount, row: StatementRow, occurrence: int = 1) -> str:
    """Cont bancar + dată + nr. document + sumă + D/C (+ IBAN contrapartidă); rândurile identice din același
    fișier se deosebesc prin numărul apariției, deci reimportul aceluiași fișier dă aceleași chei."""
    dc = "D" if row.direction == PaymentDirection.outgoing else "C"
    parts = [str(bank.id), row.tx_date.isoformat(), clean_doc_number(row.doc_number) or (row.doc_number or ""),
             f"{row.amount:.2f}", dc, row.counterparty_iban or "", str(occurrence)]  # fmt: skip
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def find_counterparty(
    db: Session, organization_id: uuid.UUID, idno: str | None, iban: str | None
) -> Counterparty | None:
    if idno:
        found = db.scalar(
            select(Counterparty).where(Counterparty.organization_id == organization_id, Counterparty.idno == idno)
        )
        if found:
            return found
    if iban:
        for cp in db.scalars(
            select(Counterparty).where(Counterparty.organization_id == organization_id, Counterparty.iban_enc.is_not(None))
        ):
            if normalize_iban(cp.iban_enc) == iban:
                return cp
        from app.l2.models import CounterpartyBankAccount

        # celelalte conturi ale partenerului (aduse din 1C sau adăugate în fișă)
        cp_id = db.scalar(select(CounterpartyBankAccount.counterparty_id).where(
            CounterpartyBankAccount.organization_id == organization_id, CounterpartyBankAccount.iban == iban).limit(1))  # fmt: skip
        if cp_id:
            return db.get(Counterparty, cp_id)
    return None


def _grant_by_tranche(db: Session, organization_id: uuid.UUID, row: StatementRow, cp_name: str | None):
    """Încasarea de la finanțator, încă fără istoric: grantul deschis cu tranșe neprimite al cărui cod e scris în
    destinația plății, altfel cel al cărui finanțator are numele plătitorului. Doar dacă e unul singur."""
    import re

    from app.grants.models import Donor, Grant, GrantDonor, GrantTranche

    if row.direction != PaymentDirection.incoming:
        return None
    rows = db.execute(
        select(Grant.id, Grant.code, Donor.name)
        .outerjoin(GrantDonor, GrantDonor.grant_id == Grant.id)
        .outerjoin(Donor, Donor.id == GrantDonor.donor_id)
        .where(Grant.organization_id == organization_id, Grant.is_closed.is_not(True),
               select(GrantTranche.id).where(GrantTranche.grant_id == Grant.id, GrantTranche.received_document_id.is_(None),
                                             GrantTranche.status.in_(("planned", "recognized"))).exists())
    ).all()  # fmt: skip

    def words(t: str | None) -> set[str]:
        return {w for w in re.split(r"[^a-z0-9]+", (t or "").lower()) if len(w) > 2}

    purpose = (row.purpose or "").upper()
    squeezed = purpose.replace(" ", "")  # extrasele rup cuvintele: „G15 352”
    by_code = {g for g, code, _ in rows if code and len(code) >= 4 and any(
        re.search(rf"(?<![A-Z0-9]){re.escape(code.upper().replace(' ', ''))}(?![0-9])", t) for t in (purpose, squeezed))}  # fmt: skip
    if len(by_code) == 1:
        return by_code.pop()
    payer = words(cp_name or row.counterparty_name)
    by_donor = {g for g, _, donor in rows if donor and (dw := words(donor) - {"fundatia", "fundația", "moldova", "the"}) and dw <= payer}
    return by_donor.pop() if len(by_donor) == 1 else None


def _grant_by_bank_account(db: Session, organization_id: uuid.UUID, bank: BankAccount, on_date) -> uuid.UUID | None:
    """Proiectul al cărui cont bancar e acesta și în a cărui perioadă cade rândul (unul singur, altfel None)."""
    from app.grants.models import Grant

    ids = db.scalars(select(Grant.id).where(Grant.organization_id == organization_id, Grant.bank_account_id == bank.id,
                                            Grant.start_date <= on_date, Grant.end_date >= on_date)).all()  # fmt: skip
    return ids[0] if len(ids) == 1 else None


def suggest_grant(db: Session, organization_id: uuid.UUID, bank: BankAccount, counterparty_id: uuid.UUID | None,
                  row: StatementRow | None = None, cp_name: str | None = None):
    """Contul dedicat grantului, altfel grantul ultimei plăți către / de la aceeași contrapartidă, altfel (încasare)
    grantul cu tranșe neprimite după cod în destinație sau după numele finanțatorului."""
    if bank.grant_id:
        return bank.grant_id
    if row is not None and row.direction == PaymentDirection.incoming and (by_code := _grant_by_tranche(db, organization_id, row, None)):
        return by_code  # codul grantului scris în destinație bate istoricul partenerului (finanțatorul are mai multe granturi)
    if row is not None and (by_account := _grant_by_bank_account(db, organization_id, bank, row.tx_date)):
        return by_account
    if counterparty_id is None:
        return _grant_by_tranche(db, organization_id, row, cp_name) if row is not None else None
    last = db.scalar(
        select(PaymentOrderLine.grant_id)
        .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
        .join(Document, Document.id == PaymentOrder.document_id)
        .where(
            Document.organization_id == organization_id,
            Document.counterparty_id == counterparty_id,
            PaymentOrderLine.grant_id.is_not(None),
        )
        .order_by(Document.is_posted.desc(), Document.doc_date.desc(), Document.created_at.desc())
        .limit(1)
    )
    if last is None and row is not None:
        return _grant_by_tranche(db, organization_id, row, cp_name)
    return last


def _receipt_kind(db: Session, organization_id: uuid.UUID, counterparty_id: uuid.UUID | None, kind: str) -> str:
    """Încasarea pentru servicii de la un partener cu facturi neachitate (Dt 221 deschis) stinge creanța, nu e venit nou."""
    if kind != "service_income" or counterparty_id is None:
        return kind
    from sqlalchemy import func

    from app.posting.models import EntryLine, EntryLineAnalytics

    def total(side: str, column) -> Decimal:
        return db.scalar(
            select(func.coalesce(func.sum(EntryLine.amount), 0))
            .join(EntryLineAnalytics, EntryLineAnalytics.entry_line_id == EntryLine.id)
            .join(Account, Account.id == column)
            .where(EntryLine.organization_id == organization_id, Account.code.like("221%"),
                   EntryLineAnalytics.subconto_type == SubcontoType.counterparty, EntryLineAnalytics.side == side,
                   EntryLineAnalytics.ref_id == counterparty_id)
        )  # fmt: skip

    return "customer" if total("D", EntryLine.debit_account_id) > total("K", EntryLine.credit_account_id) else kind


def _kind_from_purpose(db: Session, organization_id: uuid.UUID, order: PaymentOrder,
                       counterparty_id: uuid.UUID | None = None) -> str | None:
    """Felul plății citit din destinație când în 1C a fost dusă ca plată către furnizor / de la cumpărător: plata la
    buget, comisionul băncii, încasarea pentru servicii fără factură, donația (doar la organizațiile necomerciale)."""
    from app.treasury.service import org_is_ngo

    kind = _receipt_kind(db, organization_id, counterparty_id, guess_operation(order.direction, order.purpose, order.beneficiary_name))
    if kind not in ("social", "budget", "bank_fee", "service_income", "donation"):
        return None
    if kind == "donation" and not org_is_ngo(db, organization_id):
        return None
    return kind


def _donor_grant(db: Session, organization_id: uuid.UUID, tx: BankTransaction, doc: Document) -> uuid.UUID | None:
    """Grantul ultimei tranșe venite din același cont al plătitorului (finanțatorul care a mai dat tranșe pe proiect),
    început înainte de încasare (tranșa finală vine deseori după sfârșitul proiectului, la raportul final)."""
    if not tx.counterparty_iban:
        return None
    from app.posting.models import EntryLine

    return db.scalar(
        select(EntryLine.grant_id)
        .join(BankTransaction, BankTransaction.document_id == EntryLine.document_id)
        .join(Grant, Grant.id == EntryLine.grant_id)
        .where(EntryLine.organization_id == organization_id, EntryLine.document_id != doc.id,
               BankTransaction.counterparty_iban == tx.counterparty_iban,
               BankTransaction.direction == PaymentDirection.incoming, BankTransaction.tx_date < doc.doc_date,
               Grant.start_date <= doc.doc_date, Grant.is_closed.is_not(True))
        .order_by(BankTransaction.tx_date.desc())
        .limit(1)
    )  # fmt: skip


def _exported_order(db: Session, organization_id: uuid.UUID, bank: BankAccount, row: StatementRow):
    """Ordinul nostru (exportat sau ciornă) pe care îl confirmă rândul: nr. document + sumă + IBAN."""
    if row.direction != PaymentDirection.outgoing or not row.doc_number:
        return None
    candidates = db.execute(
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(
            Document.organization_id == organization_id,
            PaymentOrder.bank_account_id == bank.id,
            PaymentOrder.direction == PaymentDirection.outgoing,
            Document.total_amount == row.amount,
            or_(PaymentOrder.bank_status.is_(None), PaymentOrder.bank_status != "executed"),
        )
    ).all()
    number = clean_doc_number(row.doc_number)
    for doc, order in candidates:
        if clean_doc_number(doc.doc_number) != number:
            continue
        if row.counterparty_iban and order.beneficiary_iban and normalize_iban(order.beneficiary_iban) != row.counterparty_iban:
            continue
        return doc, order
    return None


def _recorded_payment(db: Session, organization_id: uuid.UUID, bank: BankAccount, row: StatementRow) -> Document | None:
    """Plata deja înregistrată pe acest cont (de ex. adusă din 1C): aceeași zi, același sens, aceeași sumă și încă
    nelegată de alt rând de extras — rândul o confirmă, nu face o ciornă nouă (fără dubluri în contabilitate)."""
    linked = select(BankTransaction.document_id).where(BankTransaction.document_id.is_not(None))
    return db.scalar(
        select(Document)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(
            Document.organization_id == organization_id,
            PaymentOrder.bank_account_id == bank.id,
            PaymentOrder.direction == row.direction,
            Document.doc_date == row.tx_date,
            Document.total_amount == row.amount,
            Document.id.not_in(linked),
        )
        .order_by(Document.doc_number)
        .limit(1)
    )


def _mistyped_payment(db: Session, organization_id: uuid.UUID, bank: BankAccount, row: StatementRow,
                      cp_id: uuid.UUID | None) -> Document | None:  # fmt: skip
    """Plata adusă din 1C cu altă sumă decât în extras (tastată greșit): aceeași zi, același sens, același partener și
    aceeași destinație, singura de felul ei și nelegată de alt rând. Extrasul e dovada băncii: rândul o confirmă."""
    from app.bank.classify import _plain
    from app.onec_import.models import OnecIdMap

    if not cp_id or not row.purpose:
        return None
    linked = select(BankTransaction.document_id).where(BankTransaction.document_id.is_not(None))
    onec = select(OnecIdMap.local_id).where(OnecIdMap.organization_id == organization_id)
    want = _plain(row.purpose).replace(" ", "")[:40]
    found = [
        (doc, order)
        for doc, order in db.execute(
            select(Document, PaymentOrder)
            .join(PaymentOrder, PaymentOrder.document_id == Document.id)
            .where(Document.organization_id == organization_id, PaymentOrder.bank_account_id == bank.id,
                   PaymentOrder.direction == row.direction, Document.doc_date == row.tx_date,
                   Document.counterparty_id == cp_id, Document.total_amount != row.amount,
                   Document.id.not_in(linked), Document.id.in_(onec))  # fmt: skip
        )
        if len(want) >= 12 and _plain(order.purpose).replace(" ", "")[:40] == want
    ]
    return found[0][0] if len(found) == 1 else None


def _fix_amount(db: Session, organization_id: uuid.UUID, doc: Document, amount: Decimal, user_id) -> None:
    """Suma documentului după extras; înregistrările vechi se anulează (se refac la confirmarea rândului)."""
    from app.posting.engine import unpost_document

    old = doc.total_amount
    if doc.is_posted:
        unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    order = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc.id))
    if order is not None and order.lines and old:
        ratio = Decimal(amount) / Decimal(old)
        for ln in order.lines:
            ln.amount = (Decimal(ln.amount) * ratio).quantize(Decimal("0.01"))
        order.lines[-1].amount += Decimal(amount) - sum((Decimal(ln.amount) for ln in order.lines), Decimal(0))
    doc.total_amount = amount
    db.flush()
    write_audit(db, action="update", entity="documents", entity_id=doc.id, organization_id=organization_id, user_id=user_id,
                old_values={"total_amount": str(old)}, new_values={"total_amount": str(amount), "reason": "suma din extrasul bancar"})  # fmt: skip


def _bank_side_elsewhere(db: Session, organization_id: uuid.UUID, doc: Document, bank_account_id: uuid.UUID,
                         direction: PaymentDirection) -> bool:  # fmt: skip
    """Rândurile documentului nu ating contul contabil al contului bancar din extras pe latura băncii (Kt la plată,
    Dt la încasare)."""
    from app.posting.models import EntryLine

    bank = db.get(BankAccount, bank_account_id)
    if bank is None or not bank.account_id:
        return False
    lines = db.scalars(select(EntryLine).where(EntryLine.organization_id == organization_id, EntryLine.document_id == doc.id)).all()
    side = "credit_account_id" if direction == PaymentDirection.outgoing else "debit_account_id"
    return bool(lines) and all(getattr(ln, side) != bank.account_id for ln in lines)


def onec_closed_years(db: Session, organization_id: uuid.UUID) -> set[int]:
    """Anii ținuți integral în 1C (plăți bancare aduse din 1C până în decembrie): acolo contabilitatea e cea din 1C,
    deja verificată și raportată — rândurile de extras care nu se regăsesc nu devin ciorne noi."""
    from sqlalchemy import extract, func

    from app.onec_import.models import OnecIdMap

    rows = db.execute(
        select(extract("year", Document.doc_date), func.max(Document.doc_date))
        .join(OnecIdMap, (OnecIdMap.local_id == Document.id) & (OnecIdMap.organization_id == organization_id))
        .where(Document.organization_id == organization_id, Document.type == DocumentType.payment_order)
        .group_by(extract("year", Document.doc_date))
    ).all()
    return {int(y) for y, last in rows if last and last.month == 12}


def _own_by_number(own_ibans: set[str], number: str) -> str | None:
    """IBAN-ul propriu al cărui număr de cont (fără prefixul MDxxAG000…) e cel dat: un singur cont, cel puțin 8 cifre."""
    digits = number.strip()
    if not digits.isdigit() or len(digits) < 8:
        return None
    found = [i for i in own_ibans if i and i.endswith(digits)]
    return found[0] if len(found) == 1 else None


def _adopt_currency(db: Session, organization_id: uuid.UUID, bank: BankAccount, rows: list[StatementRow]) -> None:
    """Contul fără nicio operație ia valuta din extras (în 1C contul valutar putea fi trecut în lei): altfel toate
    rândurile ar fi refuzate. Contul contabil al contului în valută: 243.1 (conturi curente în valută, în țară)."""
    from app.posting.models import EntryLineAnalytics

    found = {r.currency for r in rows if r.currency and r.currency.isalpha()}
    if len(found) != 1 or (cur := found.pop()) == bank.currency:
        return
    used = db.scalar(select(BankTransaction.id).join(BankImport, BankImport.id == BankTransaction.import_id)
                     .where(BankImport.bank_account_id == bank.id).limit(1)) or db.scalar(  # fmt: skip
        select(EntryLineAnalytics.entry_line_id).where(EntryLineAnalytics.subconto_type == SubcontoType.bank_account,
                                            EntryLineAnalytics.ref_id == bank.id).limit(1))  # fmt: skip
    if used:
        return
    old = bank.currency
    bank.currency = cur
    if cur != BASE_CURRENCY:
        acc = db.get(Account, bank.account_id) if bank.account_id else None
        if acc is None or not acc.code.startswith("243"):
            bank.account_id = db.scalar(select(Account.id).where(Account.organization_id == organization_id,
                                                                 Account.code.in_(("243.1", "243"))).order_by(Account.code.desc()).limit(1)) or bank.account_id  # fmt: skip
    db.flush()
    write_audit(db, action="update", entity="bank_accounts", entity_id=bank.id, organization_id=organization_id, user_id=None,
                old_values={"currency": old}, new_values={"currency": cur, "reason": "valuta din extrasul bancar"})  # fmt: skip


def _twin_transfer(db: Session, organization_id: uuid.UUID, bank: BankAccount, other: BankAccount, row: StatementRow):
    """Documentul transferului între conturile proprii creat din extrasul celuilalt cont (sens opus, aceeași zi și
    sumă), încă nelegat de un rând al acestui cont."""
    opposite = PaymentDirection.incoming if row.direction == PaymentDirection.outgoing else PaymentDirection.outgoing
    mine = select(BankTransaction.document_id).join(BankImport, BankImport.id == BankTransaction.import_id).where(
        BankImport.bank_account_id == bank.id, BankTransaction.document_id.is_not(None))
    for doc, order in db.execute(
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.organization_id == organization_id, PaymentOrder.bank_account_id == other.id,
               PaymentOrder.direction == opposite, Document.doc_date == row.tx_date, Document.id.not_in(mine))
    ):  # fmt: skip
        if normalize_iban(order.beneficiary_iban or "") != normalize_iban(bank.iban):
            continue
        if doc.total_amount == row.amount and (doc.currency or BASE_CURRENCY) == (bank.currency or BASE_CURRENCY):
            return doc
        if (doc.currency or BASE_CURRENCY) != (bank.currency or BASE_CURRENCY) and _fx_pair(order.purpose, row.purpose, doc.total_amount, row.amount):
            return doc  # schimb valutar: aceeași tranzacție, sume în valute diferite
    return None


FX_TEXT = re.compile(r"([A-Z]{3})\s*(\d+(?:[.,]\d+)?)\s*/\s*MDL\s*(\d+(?:[.,]\d+)?)")


def fx_amounts(purpose: str | None, currency: str) -> tuple[Decimal, Decimal] | None:
    """Sumele schimbului valutar din destinație („Tranzactie EUR1000.00/MDL19910.00”): (valuta, lei)."""
    for cur, foreign, mdl in FX_TEXT.findall((purpose or "").replace(" ", "")):
        if cur == currency and Decimal(foreign.replace(",", ".")) > 0:
            return Decimal(foreign.replace(",", ".")), Decimal(mdl.replace(",", "."))
    return None


def conversion_rate(db: Session, bank_account_id: uuid.UUID, currency: str, on_date, amount: Decimal | None = None) -> Decimal | None:
    """Cursul real al conversiei valutei primite (lei primiți / valuta vândută), din rândul extrasului care o vinde
    în aceeași lună, la data încasării sau după ea (întâi vânzarea exact a sumei primite): așa valuta primită de la
    finanțator stă la cursul conversiei, fără diferență de curs."""
    from app.bank.models import BankImport, BankTransaction

    end = date(on_date.year + on_date.month // 12, on_date.month % 12 + 1, 1)
    rows = db.scalars(select(BankTransaction).join(BankImport, BankImport.id == BankTransaction.import_id).where(
        BankImport.bank_account_id == bank_account_id, BankTransaction.tx_date >= on_date, BankTransaction.tx_date < end,
        BankTransaction.direction == PaymentDirection.outgoing).order_by(BankTransaction.tx_date))  # fmt: skip
    found = [(pair, tx) for tx in rows if (pair := fx_amounts(tx.purpose, currency)) is not None]
    exact = [pair for pair, tx in found if amount is not None and pair[0] == Decimal(amount)]
    pair = (exact or [p for p, _ in found] or [None])[0]
    return (pair[1] / pair[0]).quantize(Decimal("0.0001"), ROUND_HALF_UP) if pair else None


def _fx_pair(purpose_a: str | None, purpose_b: str | None, amount_a, amount_b) -> bool:
    """Ambele sume apar în destinația schimbului valutar („Tranzactie EUR1000.00/MDL19910.00”)."""
    text = ((purpose_a or "") + " " + (purpose_b or "")).replace(" ", "").replace(",", ".")
    return f"{Decimal(amount_a):.2f}" in text and f"{Decimal(amount_b):.2f}" in text


def _own_transfer(db: Session, organization_id: uuid.UUID, bank: BankAccount, other: BankAccount, row: StatementRow,
                  user_id, cp):  # fmt: skip
    """Transfer între conturile proprii: contul corespondent e contul contabil al celuilalt cont bancar, fără grant."""
    doc = _draft(db, organization_id, bank, row, user_id, cp, None)
    order = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc.id))
    order.operation, order.account_id = "other", other.account_id
    db.flush()
    return doc


def _draft(db: Session, organization_id: uuid.UUID, bank: BankAccount, row: StatementRow, user_id, cp, grant_id):
    doc = Document(
        organization_id=organization_id,
        type=DocumentType.payment_order,
        doc_number=row.doc_number or f"EXT-{row.tx_date:%Y%m%d}-{row.line_no}",
        doc_date=row.tx_date,
        total_amount=row.amount,
        currency=bank.currency,
        counterparty_id=cp.id if cp else None,
        uploaded_by=user_id,
    )
    db.add(doc)
    db.flush()
    rate = None
    if bank.currency != BASE_CURRENCY:
        try:
            rate = fresh_rate(db, organization_id, bank.currency, row.tx_date).rate
        except RateError:
            rate = None  # la înregistrare contabilul vede motivul (curs lipsă / depășit) și îl poate introduce
    name = row.counterparty_name or (cp.name if cp else None)
    operation = guess_operation(row.direction, row.purpose, name, has_grant=bool(grant_id))
    if operation in ("service_income", "membership") and grant_id and grant_id != bank.grant_id:
        # plata pentru servicii (cursuri, QR / card) și cotizația sunt venitul organizației, nu al proiectului
        # găsit după istoricul partenerului (banca acceptantă); doar contul dedicat proiectului îl păstrează
        grant_id = None
        operation = guess_operation(row.direction, row.purpose, name, has_grant=False)
    order = PaymentOrder(
        document_id=doc.id,
        direction=row.direction,
        exchange_rate=rate,
        purpose=row.purpose,
        bank_account_id=bank.id,
        beneficiary_iban=row.counterparty_iban,
        beneficiary_name=name,
        beneficiary_idno=row.counterparty_idno or (cp.idno if cp else None),
        bank_status="executed",
        operation=_receipt_kind(db, organization_id, cp.id if cp else None, operation),
        lines=[PaymentOrderLine(grant_id=grant_id, amount=row.amount)] if grant_id else [],
    )
    db.add(order)
    db.flush()
    return doc


@dataclass
class ImportOutcome:
    bank_import: BankImport
    transactions: list[BankTransaction] = field(default_factory=list)
    control: dict | None = None  # antetul extrasului (solduri, rulaje), când formatul îl are
    date_from: date | None = None
    date_to: date | None = None


def import_statement(
    db: Session,
    *,
    organization_id: uuid.UUID,
    bank_account_id: uuid.UUID,
    format_id: uuid.UUID,
    file_name: str | None,
    data: bytes,
    user_id: uuid.UUID | None,
) -> ImportOutcome:
    bank = bank_account_for(db, organization_id, bank_account_id)
    fmt = format_for(db, organization_id, format_id, IMPORT)
    our_iban = bank.iban
    try:
        parsed = parse_statement(data, fmt.file_type, fmt.encoding, fmt.layout, our_iban)
    except ParseError as exc:
        raise BankError(f"Fișierul nu se poate citi cu profilul {fmt.bank_name} ({fmt.file_type}): {exc}") from None

    record = BankImport(
        organization_id=organization_id,
        bank_account_id=bank.id,
        format_id=fmt.id,
        file_name=file_name,
        file_sha256=hashlib.sha256(data).hexdigest(),
        imported_by=user_id,
    )
    db.add(record)
    db.flush()
    errors = list(parsed.errors)
    outcome = ImportOutcome(record, control=parsed.control)
    if parsed.rows:
        outcome.date_from = min(r.tx_date for r in parsed.rows)
        outcome.date_to = max(r.tx_date for r in parsed.rows)
    seen: dict[str, int] = defaultdict(int)
    skipped = 0
    closed_years = onec_closed_years(db, organization_id)
    org = db.get(Organization, organization_id)
    own_banks = {normalize_iban(b.iban): b for b in db.scalars(select(BankAccount).where(BankAccount.organization_id == organization_id))}
    own_ibans = set(own_banks)
    _adopt_currency(db, organization_id, bank, parsed.rows)
    for row in parsed.rows:
        if row.counterparty_iban and row.counterparty_iban not in own_ibans and (full := _own_by_number(own_ibans, row.counterparty_iban)):
            row.counterparty_iban = full  # banca scrie uneori contul propriu fără prefixul IBAN (ex. la schimbul valutar)
        if row.counterparty_idno and org and row.counterparty_idno == org.idno and row.counterparty_iban not in own_ibans:
            # banca pune codul nostru fiscal la plătitorii persoane fizice (plăți pentru servicii prin cont/card):
            # partenerul e cel cu contul plătitor, nu organizația însăși
            row.counterparty_idno = None
        if row.account and normalize_iban(our_iban) and row.account != normalize_iban(our_iban):
            errors.append({"line": row.line_no, "error": f"rândul este al contului {row.account}, nu al celui ales"})
            continue
        if row.currency and row.currency.isalpha() and row.currency != bank.currency:
            errors.append({"line": row.line_no, "error": f"valuta {row.currency} diferă de valuta contului"})
            continue
        base = dedup_key(bank, row, 0)
        seen[base] += 1
        key = dedup_key(bank, row, seen[base])
        if db.scalar(select(BankTransaction.id).where(BankTransaction.dedup_key == key)):
            skipped += 1
            continue
        cp = find_counterparty(db, organization_id, row.counterparty_idno, row.counterparty_iban)
        tx = BankTransaction(
            import_id=record.id,
            dedup_key=key,
            tx_date=row.tx_date,
            direction=row.direction,
            amount=row.amount,
            counterparty_iban=row.counterparty_iban,
            counterparty_idno=row.counterparty_idno,
            counterparty_name=row.counterparty_name or (cp.name if cp else None),
            purpose=row.purpose,
            doc_number=row.doc_number,
            currency=bank.currency,
        )
        existing = _exported_order(db, organization_id, bank, row)
        recorded = None if existing else _recorded_payment(db, organization_id, bank, row)
        if existing:
            doc, order = existing
            order.bank_status = "executed"
            tx.document_id, tx.match = doc.id, "exported_order"
        elif recorded is not None:
            tx.document_id, tx.match = recorded.id, "existing_order"
        elif row.tx_date.year not in closed_years and (typo := _mistyped_payment(db, organization_id, bank, row, cp.id if cp else None)):
            _fix_amount(db, organization_id, typo, row.amount, user_id)
            tx.document_id, tx.match = typo.id, "corrected_order"
            order = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == typo.id))
            if row.direction == PaymentDirection.incoming and order is not None and not order.lines:
                # tranșa de la finanțator dusă în 1C ca plată de la cumpărător: grantul după contract / destinație
                if grant_id := suggest_grant(db, organization_id, bank, typo.counterparty_id, row, cp.name if cp else None):
                    order.lines = [PaymentOrderLine(grant_id=grant_id, amount=row.amount)]
                    if order.operation in ("customer", "other"):
                        order.operation = "tranche"  # în 1C: „ОплатаПокупателя” (Dt 242 — Kt 221)
                    db.flush()
        elif row.tx_date.year in closed_years:
            tx.match = "onec_year"  # anul e ținut în 1C: rândul rămâne doar în extras, fără ciornă
        else:
            other = own_banks.get(row.counterparty_iban) if row.counterparty_iban else None
            twin = _twin_transfer(db, organization_id, bank, other, row) if other is not None and other.id != bank.id else None
            if twin is not None:  # același transfer, deja venit din extrasul celuilalt cont
                tx.document_id, tx.match = twin.id, "existing_order"
            elif other is not None and other.id != bank.id:
                tx.document_id = _own_transfer(db, organization_id, bank, other, row, user_id, cp).id
                tx.match = "new_draft"
            else:
                grant_id = suggest_grant(db, organization_id, bank, cp.id if cp else None, row, cp.name if cp else None)
                tx.document_id = _draft(db, organization_id, bank, row, user_id, cp, grant_id).id
                tx.match = "new_draft"
        db.add(tx)
        db.flush()
        outcome.transactions.append(tx)
    record.rows_total = len(parsed.rows) + len(parsed.errors)
    record.rows_created = len(outcome.transactions)
    record.rows_skipped = skipped
    record.rows_failed = len(errors)
    record.errors = errors
    db.flush()
    register_bank_import(db, record, data)  # originalul extrasului pleacă în stocarea externă (dacă e configurată)
    return outcome


def import_transactions(db: Session, organization_id: uuid.UUID, import_id: uuid.UUID) -> tuple[BankImport, list]:
    record = db.get(BankImport, import_id)
    if record is None or record.organization_id != organization_id:
        raise BankError("Importul nu a fost găsit")
    rows = db.scalars(
        select(BankTransaction).where(BankTransaction.import_id == record.id).order_by(BankTransaction.tx_date)
    ).all()
    return record, list(rows)


@dataclass
class PostItem:
    transaction_id: uuid.UUID
    grant_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None
    exchange_rate: Decimal | None = None  # cursul introdus de contabil (plăți în valută fără curs proaspăt)
    operation: str | None = None  # tipul operațiunii schimbat de contabil
    account_id: uuid.UUID | None = None  # contul corespondent ales de contabil


def post_transactions(
    db: Session, organization_id: uuid.UUID, import_id: uuid.UUID, items: list[PostItem], user_id: uuid.UUID | None
) -> dict[uuid.UUID, str | None]:
    """Confirmă rândurile: grantul / contrapartida aleasă de contabil, apoi înregistrarea ordinului.
    Fiecare rând în savepoint propriu: o eroare nu oprește celelalte. Rezultat: id → eroare (None = reușit)."""
    record, rows = import_transactions(db, organization_id, import_id)
    by_id = {tx.id: tx for tx in rows}
    results: dict[uuid.UUID, str | None] = {}
    closed_years = onec_closed_years(db, organization_id)
    own_banks = {normalize_iban(b.iban): b for b in db.scalars(select(BankAccount).where(BankAccount.organization_id == organization_id))}
    for item in items:
        tx = by_id.get(item.transaction_id)
        if tx is None:
            results[item.transaction_id] = "Rândul nu aparține importului"
            continue
        if tx.document_id is None:
            results[tx.id] = None if tx.match == "onec_year" else "Rândul nu are document"
            continue
        savepoint = db.begin_nested()
        try:
            doc = db.get(Document, tx.document_id)
            order = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc.id))
            misfiled = (order is not None and order.operation in ("supplier", "customer", "pos_card", "other") and not item.operation
                        and not item.account_id and doc.doc_date.year not in closed_years
                        and not order.invoice_id and not order.lines
                        and _kind_from_purpose(db, organization_id, order, doc.counterparty_id) is not None
                        and not (order.account_id and (db.scalar(select(Account.code).where(Account.id == order.account_id)) or "")
                                 .startswith(("53", "61", "71"))))  # fmt: skip
            donor = None
            if (order is not None and tx.direction == PaymentDirection.incoming and order.operation in ("customer", "other")
                    and not order.lines and not (item.operation or item.account_id or item.grant_id)
                    and doc.doc_date.year not in closed_years):  # fmt: skip
                # tranșa de la un finanțator care a mai dat tranșe pe proiect, dusă în 1C ca plată de la cumpărător (221)
                donor = _donor_grant(db, organization_id, tx, doc)
            if (doc.is_posted and doc.doc_date.year not in closed_years and order is not None
                    and (misfiled or donor or _bank_side_elsewhere(db, organization_id, doc, record.bank_account_id, tx.direction))):  # fmt: skip
                # plata adusă din 1C pe alt cont contabil decât al contului bancar din extras (în 1C contul bancar
                # era legat de 244, iar banii au ieșit din 242): în anul încă deschis se refac rândurile după extras
                from app.posting.engine import unpost_document

                unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
            if doc.is_posted or (tx.match != "new_draft" and doc.doc_date.year in closed_years):
                # anul ținut în 1C rămâne exact cum e acolo, chiar și documentele neînregistrate
                results[tx.id] = None
                savepoint.commit()
                continue
            if item.counterparty_id:
                cp = db.get(Counterparty, item.counterparty_id)
                if cp is None or cp.organization_id != organization_id:
                    raise BankError("Contrapartida nu aparține organizației")
                doc.counterparty_id = cp.id
            if item.operation:
                kind = order_kind(order)
                if item.operation not in OPS[kind]:
                    raise BankError("Tipul operațiunii nu se potrivește cu plata / încasarea")
                order.operation = item.operation
            if item.account_id:
                acc = db.get(Account, item.account_id)
                if acc is None or acc.organization_id != organization_id:
                    raise BankError("Contul contabil nu aparține organizației")
                order.account_id = acc.id
            if item.grant_id:
                if db.scalar(select(Grant.id).where(Grant.id == item.grant_id, Grant.organization_id == organization_id)) is None:
                    raise BankError("Grantul nu aparține organizației")
                order.lines = [PaymentOrderLine(grant_id=item.grant_id, amount=doc.total_amount)]
            if doc.currency and doc.currency != BASE_CURRENCY:
                if item.exchange_rate is not None:
                    if item.exchange_rate <= 0:
                        raise BankError("Cursul trebuie să fie pozitiv")
                    order.exchange_rate = item.exchange_rate
                elif (conv := conversion_rate(db, record.bank_account_id, doc.currency, doc.doc_date, doc.total_amount)) is not None:
                    order.exchange_rate = conv  # cursul finanțatorului / băncii la care s-a convertit valuta în aceeași zi
                else:  # cursul curent din tabel, verificat pe limita de vechime
                    try:
                        order.exchange_rate = fresh_rate(db, organization_id, doc.currency, doc.doc_date).rate
                    except RateError as exc:
                        raise BankError(str(exc)) from None
            if donor:
                order.lines = [PaymentOrderLine(grant_id=donor, amount=doc.total_amount)]
                order.operation, order.account_id = "tranche", None
            if misfiled and not donor:
                # plata la trezorerie / comisionul băncii dus în 1C ca plată către furnizor (Dt 521), încasarea pentru
                # servicii / donația fără factură dusă ca plată de la cumpărător (Kt 221): felul după destinație
                order.operation, order.account_id = _kind_from_purpose(db, organization_id, order, doc.counterparty_id), None
            if order.operation == "other" and order.account_id is None and not item.operation:
                # plată adusă din 1C fără contul corespondent: transfer între conturile proprii (contul celuilalt
                # cont bancar) sau felul recunoscut după destinație
                other = own_banks.get(normalize_iban(order.beneficiary_iban or "")) if order.beneficiary_iban else None
                if other is not None:
                    order.account_id = other.account_id  # contul bancar fără cont contabil: rămâne de ales
                elif (guess := guess_operation(order.direction, order.purpose, order.beneficiary_name,
                                               has_grant=any(ln.grant_id for ln in order.lines or []))) != "other":  # fmt: skip
                    order.operation = guess
            db.flush()
            from app.bank.learn import post_like, post_own_transfer

            overridden = item.operation or item.account_id or item.grant_id or item.counterparty_id
            from app.onec_import.models import OnecIdMap

            from_1c = db.scalar(select(OnecIdMap.id).where(OnecIdMap.organization_id == organization_id,
                                                          OnecIdMap.local_id == doc.id).limit(1)) is not None  # fmt: skip
            learn = not overridden and (tx.match in ("new_draft", "existing_order", "corrected_order") or from_1c)
            if order.direction == PaymentDirection.incoming and any(ln.grant_id for ln in order.lines or []):
                # tranșa de la finanțator: după politica granturilor (Dt 242 — Kt 234 / 537), nu după o încasare
                # veche a aceluiași partener, care în 1C putea fi pusă greșit (ex. ca plată de la cumpărător, 221)
                learn = False
            other = own_banks.get(normalize_iban(order.beneficiary_iban or "")) if order.beneficiary_iban else None
            if other is not None and other.id != order.bank_account_id and not overridden:
                post_own_transfer(db, organization_id, doc, order, other, user_id)
            elif not learn or post_like(db, organization_id, doc, order, user_id) is None:
                post_payment(db, organization_id, doc.id, user_id)
            from app.grants.tranche_link import auto_receive

            auto_receive(db, organization_id, doc.id, user_id)  # încasarea de la finanțator = tranșa primită
            savepoint.commit()
            results[tx.id] = None
        except (PostingError, BankError) as exc:
            savepoint.rollback()
            results[tx.id] = str(exc)
        except Exception:  # noqa: BLE001 - o eroare neprevăzută nu strică celelalte rânduri
            savepoint.rollback()
            results[tx.id] = "Rândul nu a putut fi înregistrat"
    return results


def unpost_transactions(
    db: Session, organization_id: uuid.UUID, import_id: uuid.UUID, transaction_ids: list[uuid.UUID], user_id
) -> dict[uuid.UUID, str | None]:
    """Anulează înregistrarea rândurilor (documentul revine la ciornă); id → eroare (None = reușit)."""
    from app.posting.engine import unpost_document

    _, rows = import_transactions(db, organization_id, import_id)
    by_id = {tx.id: tx for tx in rows}
    results: dict[uuid.UUID, str | None] = {}
    for tid in transaction_ids:
        tx = by_id.get(tid)
        if tx is None:
            results[tid] = "Rândul nu aparține importului"
            continue
        if tx.document_id is None:
            results[tid] = "Rândul nu are document"
            continue
        savepoint = db.begin_nested()
        try:
            doc = db.get(Document, tx.document_id)
            if doc is not None and doc.is_posted:
                unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
            savepoint.commit()
            results[tid] = None
        except PostingError as exc:
            savepoint.rollback()
            results[tid] = str(exc)
        except Exception:  # noqa: BLE001 - o eroare neprevăzută nu strică celelalte rânduri
            savepoint.rollback()
            results[tid] = "Anularea rândului nu a reușit"
    return results


# ───────────────────────── export ─────────────────────────


def create_batches(
    db: Session,
    *,
    organization_id: uuid.UUID,
    document_ids: list[uuid.UUID],
    format_id: uuid.UUID | None,
    force: bool,
    user_id: uuid.UUID | None,
) -> list[PaymentBatch]:
    """Ordinele selectate → câte un lot (fișier) pe cont plătitor; ordinele se marchează „exportat”.

    Fără `format_id` formatul se alege după banca fiecărui cont plătitor (MAIB, OTP, FinComBank, BS-Client).
    Înainte de export toate ordinele se verifică; dacă vreunul are greșeli, nu se creează nimic.
    """
    if not document_ids:
        raise BankError("Alegeți ordinele de plată")
    fmt = format_for(db, organization_id, format_id, EXPORT) if format_id else None
    org = db.get(Organization, organization_id)
    rows = db.execute(
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.organization_id == organization_id, Document.id.in_(set(document_ids)))
        .order_by(Document.doc_date, Document.doc_number)
        .with_for_update(of=PaymentOrder)
    ).all()
    if len(rows) != len(set(document_ids)):
        raise BankError("Unele ordine nu aparțin organizației")
    checks = check_orders(db, organization_id, rows, fmt, force)
    problems = [f"Ordinul nr. {c.doc_number}: {e}" for c in checks for e in c.errors]
    if problems:
        more = f" (și încă {len(problems) - 8})" if len(problems) > 8 else ""
        raise BankError("; ".join(problems[:8]) + more)
    groups: dict[tuple, list] = defaultdict(list)
    for (doc, order), c in zip(rows, checks, strict=True):
        groups[(order.bank_account_id, c.format_id)].append((doc, order))

    stamp = datetime.now()
    batches = []
    for (bank_id, fmt_id), items in groups.items():
        bank = db.get(BankAccount, bank_id)
        chosen = db.get(BankFormat, fmt_id)
        iban = bank.iban
        payer = ib.info(iban)
        orders = []
        for doc, order in items:
            ben = ib.info(order.beneficiary_iban)
            orders.append(ExportOrder(
                date=doc.doc_date,
                doc_number=doc.doc_number or "",
                amount=doc.total_amount or Decimal(0),
                currency=doc.currency or bank.currency,
                purpose=order.purpose or "",
                payer_iban=iban,
                payer_idno=org.idno,
                payer_name=org.name,
                beneficiary_iban=ben.iban,
                beneficiary_name=(order.beneficiary_name or "").strip(),
                beneficiary_idno=(order.beneficiary_idno or "").strip(),
                is_urgent=bool(order.is_urgent),
                bank_code=ben.bic or "",
                # 101 — plată la buget (trezorerie, impozite din salariu); salariile pe card — plată obișnuită
                transaction_code="101" if ben.is_treasury or (order.kind == "grouped_tax" and order.tax_kind != "net_salary") else "001",
                payer_bic=payer.bic or bank.bank_code or "",
                beneficiary_bic=ben.bic or "",
                payer_bank=bank.bank_name or payer.bank_name or "",
                beneficiary_bank=ben.bank_name or "",
                resident=is_resident(db, doc, order),
            ))  # fmt: skip
        try:
            content = export_orders(orders, chosen.layout, chosen.encoding)
        except (ExportError, KeyError, ValueError) as exc:
            raise BankError(f"Exportul în formatul {chosen.bank_name} a eșuat: {exc}") from None
        bank_label = (bank.bank_name or chosen.bank_name).replace("/", "-")
        batch = PaymentBatch(
            organization_id=organization_id,
            bank_format_id=chosen.id,
            bank_account_id=bank.id,
            folder_path=f"Bancă/Export/{bank_label}/{stamp:%Y-%m-%d_%H%M}/",
            file_id=f"plati_{iban}.{FILE_EXTENSIONS.get(chosen.file_type, 'txt')}",
            orders_count=len(orders),
            total_amount=sum((o.amount for o in orders), Decimal(0)),
            created_by=user_id,
            content=content,
        )
        db.add(batch)
        db.flush()
        for _, order in items:
            order.batch_id = batch.id
            if order.bank_status != "executed":
                order.bank_status = "exported"
        batches.append(batch)
    db.flush()
    return batches


# ───────────────────────── import în lot (mai multe fișiere / luni) ─────────────────────────


@dataclass
class BatchFile:
    file_name: str | None
    data: bytes


def _balance(control: dict | None, key: str) -> Decimal | None:
    try:
        return parse_amount(control[key]) if control and control.get(key) not in (None, "") else None
    except Exception:  # noqa: BLE001 - antet fără sold numeric: nu se controlează
        return None


def import_batch(
    db: Session,
    *,
    organization_id: uuid.UUID,
    bank_account_id: uuid.UUID,
    format_id: uuid.UUID,
    files: list[BatchFile],
    user_id: uuid.UUID | None,
) -> list[dict]:
    """Importă un lot de fișiere (mai multe luni) pe același cont, fiecare în savepoint propriu: un fișier greșit nu
    oprește celelalte. Raport per fișier: importate, duplicate, erori, solduri; continuitatea soldului final al unui
    extras cu soldul inițial al următorului (în ordinea datelor) se controlează când fișierele au antet cu solduri."""
    bank = bank_account_for(db, organization_id, bank_account_id)
    format_for(db, organization_id, format_id, IMPORT)
    known = set(db.scalars(select(BankImport.file_sha256).where(BankImport.bank_account_id == bank.id)))
    seen_in_batch: set[str] = set()
    reports: list[dict] = []
    for index, f in enumerate(files, start=1):
        report: dict = {
            "index": index, "file_name": f.file_name, "status": "error", "import_id": None, "rows_total": 0,
            "rows_created": 0, "rows_duplicate": 0, "rows_failed": 0, "errors": [], "date_from": None, "date_to": None,
            "opening_balance": None, "closing_balance": None, "balance_checked": False, "warnings": [], "message": None,
        }  # fmt: skip
        reports.append(report)
        sha = hashlib.sha256(f.data).hexdigest()
        if not f.data:
            report["message"] = "Fișierul este gol"
            continue
        if sha in known or sha in seen_in_batch:
            report.update(status="duplicate_file", message="Fișier deja importat (același conținut) — nimic de făcut")
            continue
        savepoint = db.begin_nested()
        try:
            outcome = import_statement(
                db, organization_id=organization_id, bank_account_id=bank.id, format_id=format_id,
                file_name=f.file_name, data=f.data, user_id=user_id,
            )  # fmt: skip
        except BankError as exc:
            savepoint.rollback()
            report["message"] = str(exc)
            continue
        savepoint.commit()
        seen_in_batch.add(sha)
        rec = outcome.bank_import
        report.update(
            import_id=rec.id, rows_total=rec.rows_total or 0, rows_created=rec.rows_created or 0,
            rows_duplicate=rec.rows_skipped or 0, rows_failed=rec.rows_failed or 0, errors=rec.errors or [],
            date_from=outcome.date_from, date_to=outcome.date_to,
            opening_balance=_balance(outcome.control, "sold_start"), closing_balance=_balance(outcome.control, "sold_end"),
        )  # fmt: skip
        report["balance_checked"] = report["opening_balance"] is not None and report["closing_balance"] is not None
        if report["rows_created"] == 0 and report["rows_duplicate"] > 0 and not report["rows_failed"]:
            report["status"] = "duplicate_rows"
            report["message"] = "Toate rândurile existau deja — fără dubluri"
        else:
            report["status"] = "partial" if report["rows_failed"] else "imported"
    # continuitatea soldurilor între extrase, în ordinea datelor
    dated = sorted((r for r in reports if r["balance_checked"] and r["date_from"]), key=lambda r: (r["date_from"], r["index"]))
    for prev, nxt in zip(dated, dated[1:]):
        if prev["closing_balance"] != nxt["opening_balance"]:
            nxt["warnings"].append(
                f"Soldul inițial {nxt['opening_balance']} nu coincide cu soldul final {prev['closing_balance']} "
                f"al extrasului {prev['file_name'] or prev['index']} — lipsește o perioadă sau un extras?"
            )
    return reports
