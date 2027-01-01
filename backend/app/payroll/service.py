"""Rezultatele calculului (payroll_entries) și plata cumulată a impozitelor (docs/09 §3).

Funcțiile nu fac commit (DEZVOLTARE.md, principiul 5).
"""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.bank.models import BankAccount
from app.catalogs.models import Counterparty
from app.core import iban as ib
from app.core.enums import ContractType, DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder, PaymentOrderLine
from app.grants.models import Grant
from app.l2.banks import BeneficiaryError
from app.l2.banks import choose as choose_account
from app.payroll.calc import PayrollPlan
from app.payroll.models import Contract, PayrollEntry, PayrollPeriod, Person
from app.posting.engine import PostingError

TAX_KINDS = {
    "income_tax": ("IV", "income_tax"),
    "cnas": ("CAS", "cnas"),
    "cnam": ("CAM", "cnam"),
    "net_salary": ("Salariu", "net"),
}


def get_period(db: Session, organization_id: uuid.UUID, year: int, month: int, lock: bool = False):
    query = select(PayrollPeriod).where(
        PayrollPeriod.organization_id == organization_id, PayrollPeriod.year == year, PayrollPeriod.month == month
    )
    return db.scalar(query.with_for_update() if lock else query)


def _entries_in_payments(db: Session, period: PayrollPeriod) -> int:
    return len(
        db.scalars(
            select(PaymentOrderLine.id)
            .join(PayrollEntry, PayrollEntry.id == PaymentOrderLine.payroll_entry_id)
            .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
            .join(Document, Document.id == PaymentOrder.document_id)
            .where(PayrollEntry.period_id == period.id, Document.deletion_mark.is_not(True))
            .limit(1)
        ).all()
    )


def clear_entries(db: Session, organization_id: uuid.UUID, year: int, month: int) -> None:
    """Șterge rezultatele lunii (înainte de recalcul sau la anularea pasului)."""
    period = get_period(db, organization_id, year, month, lock=True)
    if period is None:
        return
    if period.is_closed:
        raise PostingError(f"Salariile pe {month:02d}.{year} sunt închise")
    if _entries_in_payments(db, period):
        raise PostingError("Pe calculul lunii există plăți cumulate; ștergeți-le întâi, apoi refaceți calculul")
    db.execute(delete(PayrollEntry).where(PayrollEntry.period_id == period.id))
    db.flush()


def store_entries(db: Session, organization_id: uuid.UUID, result: PayrollPlan, user_id: uuid.UUID | None) -> int:
    """Îngheață rezultatul calculului: un rând pe contract, cu cotele și repartizarea în calc_details."""
    clear_entries(db, organization_id, result.year, result.month)
    period = get_period(db, organization_id, result.year, result.month, lock=True)
    if period is None:
        period = PayrollPeriod(organization_id=organization_id, year=result.year, month=result.month)
        db.add(period)
        db.flush()
    for calc in result.calcs:
        single = calc.parts[0].budget_line_id if len(calc.parts) == 1 else None
        db.add(
            PayrollEntry(
                period_id=period.id,
                contract_id=calc.contract.id,
                income_code=calc.income_code,
                period_start=calc.period_start,
                period_end=calc.period_end,
                insured_category="angajat" if calc.income_code == "SAL" else "prestator",
                cnas_tariff=calc.cnas_tariff,
                cnas_base=calc.gross,
                sick_benefit=calc.sick_benefit,
                gross=calc.gross,
                personal_exemption=calc.personal_exemption,
                dependents_exemption=calc.dependents_exemption,
                taxable_income=calc.taxable,
                income_tax=calc.income_tax,
                cnam_employee=calc.cnam,
                cnas_employer=calc.cnas,
                net=calc.net,
                budget_line_id=single,
                calc_details=calc.details,
            )
        )
    db.flush()
    write_audit(
        db,
        action="payroll_calculated",
        entity="payroll_periods",
        entity_id=period.id,
        organization_id=organization_id,
        user_id=user_id,
        new_values={"entries": len(result.calcs), "gross": str(sum((c.gross for c in result.calcs), Decimal(0)))},
    )
    return len(result.calcs)


@dataclass
class EntryRow:
    entry: PayrollEntry
    contract: Contract
    person: Person


def period_entries(db: Session, organization_id: uuid.UUID, year: int, month: int) -> list[EntryRow]:
    rows = db.execute(
        select(PayrollEntry, Contract, Person)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .join(Person, Person.id == Contract.person_id)
        .where(
            PayrollPeriod.organization_id == organization_id,
            PayrollPeriod.year == year,
            PayrollPeriod.month == month,
            Person.organization_id == organization_id,
        )
        .order_by(Person.full_name, Contract.start_date)
    ).all()
    return [EntryRow(*r) for r in rows]


def _recent_rows(db: Session, organization_id: uuid.UUID, year: int, month: int) -> list:
    return db.execute(
        select(PayrollEntry, Contract, Person, PayrollPeriod.year, PayrollPeriod.month, PayrollPeriod.paid_on)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .join(Person, Person.id == Contract.person_id)
        .where(
            PayrollPeriod.organization_id == organization_id,
            Person.organization_id == organization_id,
            # un salariu se plătește cel mult peste câteva luni: căutăm în anul dinainte și în luna însăși
            (PayrollPeriod.year * 12 + PayrollPeriod.month).between(year * 12 + month - 13, year * 12 + month),
        )
        .order_by(Person.full_name, Contract.start_date, PayrollPeriod.year, PayrollPeriod.month)
    ).all()


def _paid_month(entry: PayrollEntry, y: int, m: int, period_paid: date | None) -> tuple[int, int]:
    when = entry.paid_on or period_paid
    return (when.year, when.month) if when else ((y + 1, 1) if m == 12 else (y, m + 1))


def paid_in_month(db: Session, organization_id: uuid.UUID, year: int, month: int) -> list[EntryRow]:
    """Rândurile de calcul îndreptate către plată în luna dată (ca documentul „Îndreptare către plată” din 1C):
    data plății rândului (ordinul salariului net / importul din 1C); altfel data plății lunii; altfel luna următoare
    celei calculate. Termenul impozitelor se ia după această lună; IPC21 folosește `directed_in_month`."""
    return [
        EntryRow(entry, contract, person)
        for entry, contract, person, y, m, period_paid in _recent_rows(db, organization_id, year, month)
        if _paid_month(entry, y, m, period_paid) == (year, month)
    ]


@dataclass
class DirectedRow:
    """O parte din rândul de calcul îndreptată către plată într-o lună, cu impozitul și CNAM reținute atunci."""

    row: EntryRow
    paid_on: date | None
    gross: Decimal
    income_tax: Decimal
    cnam_employee: Decimal


def directed_in_month(db: Session, organization_id: uuid.UUID, year: int, month: int) -> list[DirectedRow]:
    """Ce s-a îndreptat către plată în lună (IPC21, Tabelul 1): salariul unei luni poate fi plătit în mai multe
    documente, în luni diferite (avans, rest), cu impozitul reținut la fiecare plată. Rândurile aduse din 1C țin
    plățile în `calc_details["payouts"]` (din „НаправлениеНаВыплату”); celelalte se plătesc întregi, în luna
    dată de `paid_in_month`."""
    out = []
    for entry, contract, person, y, m, period_paid in _recent_rows(db, organization_id, year, month):
        row = EntryRow(entry, contract, person)
        payouts = (entry.calc_details or {}).get("payouts")
        if payouts:
            for p in payouts:
                when = date.fromisoformat(p["date"])
                if (when.year, when.month) == (year, month):
                    out.append(DirectedRow(row, when, Decimal(p["gross"]), Decimal(p.get("income_tax") or 0),
                                           Decimal(p.get("cnam_employee") or 0)))  # fmt: skip
        elif _paid_month(entry, y, m, period_paid) == (year, month):
            out.append(DirectedRow(row, entry.paid_on or period_paid, entry.gross, entry.income_tax or Decimal(0),
                                   entry.cnam_employee or Decimal(0)))  # fmt: skip
    return out


# ───────────────────────── plata cumulată ─────────────────────────


def format_amount(value: Decimal) -> str:
    whole, cents = f"{value:.2f}".split(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return " ".join(groups) + "," + cents


def short_name(full_name: str, surname_only: bool) -> str:
    """„Popescu Ion” → „Popescu I.” sau „Popescu”: numele de familie e primul cuvânt."""
    parts = full_name.split()
    if surname_only or len(parts) < 2:
        return parts[0] if parts else full_name
    return f"{parts[0]} {parts[1][0]}."


def build_purpose(prefix: str, people: list[tuple[str, Decimal]], limit: int) -> str:
    """Destinația cu nume și sume; dacă nu încape, doar numele de familie; altfel eroare (de împărțit)."""
    for surname_only in (False, True):
        body = "; ".join(f"{short_name(name, surname_only)} {format_amount(amount)}" for name, amount in people)
        text = f"{prefix}: {body}"
        if len(text) <= limit:
            return text
    raise PostingError(
        f"Destinația nu încape în {limit} caractere nici cu numele de familie ({len(text)}); "
        "împărțiți plata, de exemplu pe granturi"
    )


@dataclass
class GroupedPaymentInput:
    year: int
    month: int
    tax_kind: str
    bank_account_id: uuid.UUID
    doc_number: str
    doc_date: date
    grant_id: uuid.UUID | None = None
    own_activity: bool = False  # doar partea din activitatea proprie (fără grant), de ex. subdiviziunea economică
    purpose_limit: int = 210
    beneficiary_name: str | None = None
    beneficiary_iban: str | None = None
    beneficiary_idno: str | None = None
    counterparty_id: uuid.UUID | None = None
    counterparty_bank_account_id: uuid.UUID | None = None
    is_urgent: bool = False
    # salariul net: fără persoană = CIM-urile (pe contul de tranzit al proiectului salarial); cu persoană = contractele
    # civile ale ei (prestatorul, pe contul lui)
    person_id: uuid.UUID | None = None
    purpose_prefix: str | None = None


def last_salary_iban(db: Session, organization_id: uuid.UUID, bank_id: uuid.UUID) -> str | None:
    """Contul de tranzit al proiectului salarial (la MAIB, de ex.): cel din ultima plată a salariilor din acest cont
    bancar — ordinul cumulat de salarii, altfel plata adusă din 1C cu „salari” în destinație."""
    from sqlalchemy import or_

    rows = db.execute(
        select(PaymentOrder.beneficiary_iban, PaymentOrder.purpose)
        .join(Document, Document.id == PaymentOrder.document_id)
        .where(Document.organization_id == organization_id, PaymentOrder.bank_account_id == bank_id,
               PaymentOrder.direction == PaymentDirection.outgoing, PaymentOrder.beneficiary_iban.is_not(None),
               Document.deletion_mark.is_not(True),
               or_(PaymentOrder.tax_kind == "net_salary", PaymentOrder.purpose.ilike("%salari%")))
        .order_by(Document.doc_date.desc())
        .limit(20)
    ).all()  # fmt: skip
    for iban, purpose in rows:
        if "TRG" not in iban.upper():  # nu trezoreria (impozitul pe venit din salarii are „salarii” în destinație)
            return iban
    return None


TAX_PURPOSE = {  # pe destinația fără spații (băncile o rup în rânduri de 35 de caractere, chiar în mijlocul cuvintelor)
    "cnas": re.compile(r"asigurarisociale|contributiisociale|\bcas\b|cnas", re.I),
    "cnam": re.compile(r"asistentamedical|medicala|cnam|primadeasigurare", re.I),
    "income_tax": re.compile(r"impozit", re.I),
}


def learned_tax_iban(db: Session, organization_id: uuid.UUID, tax_kind: str) -> str | None:
    """IBAN-ul Trezoreriei pentru acest impozit din plățile de până acum (ordinele cumulate, apoi cele aduse din 1C
    după destinație): contrapartida „Trezoreria” are adesea un singur cont, iar CNAS / CNAM / impozitul merg pe conturi
    diferite."""
    rows = db.execute(
        select(PaymentOrder.beneficiary_iban, PaymentOrder.purpose, PaymentOrder.tax_kind)
        .join(Document, Document.id == PaymentOrder.document_id)
        .where(Document.organization_id == organization_id, PaymentOrder.direction == PaymentDirection.outgoing,
               PaymentOrder.beneficiary_iban.ilike("%TRG%"), Document.deletion_mark.is_not(True))
        .order_by(Document.doc_date.desc())
        .limit(300)
    ).all()  # fmt: skip
    pat = TAX_PURPOSE[tax_kind]
    others = [p for k, p in TAX_PURPOSE.items() if k != tax_kind]
    for iban, purpose, kind in rows:
        text = re.sub(r"\s+", "", purpose or "")
        if kind == tax_kind or (kind is None and pat.search(text) and not any(o.search(text) for o in others)):
            return iban
    return None


def create_grouped_payment(
    db: Session, organization_id: uuid.UUID, data: GroupedPaymentInput, user_id: uuid.UUID | None
) -> tuple[Document, PaymentOrder]:
    if data.tax_kind not in TAX_KINDS:
        raise PostingError("Alegeți tipul plății: impozit pe venit, CNAS, CNAM sau salariu net")
    label, component = TAX_KINDS[data.tax_kind]
    bank = db.get(BankAccount, data.bank_account_id)
    if bank is None or bank.organization_id != organization_id:
        raise PostingError("Contul bancar nu aparține organizației")
    if bank.currency != "MDL":
        raise PostingError("Impozitele și contribuțiile se plătesc din contul în MDL")
    grant = None
    if data.grant_id:
        grant = db.scalar(select(Grant).where(Grant.id == data.grant_id, Grant.organization_id == organization_id))
        if grant is None:
            raise PostingError("Grantul nu aparține organizației")

    counterparty, account, iban = None, None, ib.normalize(data.beneficiary_iban) or None
    if data.counterparty_id:
        counterparty = db.get(Counterparty, data.counterparty_id)
        if counterparty is None or counterparty.organization_id != organization_id:
            raise PostingError("Beneficiarul nu aparține organizației")
        try:
            account, iban = choose_account(db, counterparty, data.counterparty_bank_account_id, data.beneficiary_iban,
                                           data.tax_kind, "MDL")  # fmt: skip
        except BeneficiaryError as e:
            raise PostingError(str(e)) from None
        if (data.tax_kind in TAX_PURPOSE and not data.counterparty_bank_account_id and not data.beneficiary_iban
                and (account is None or account.tax_kind != data.tax_kind)):
            # contul Trezoreriei fără impozit precizat: se ia IBAN-ul pe care s-a plătit acest impozit până acum
            learned = learned_tax_iban(db, organization_id, data.tax_kind)
            if learned and learned != iban:
                account, iban = choose_account(db, counterparty, None, learned, None, "MDL")
                if account is not None and not account.tax_kind:
                    account.tax_kind = data.tax_kind
    elif iban and (err := ib.error(iban)):
        raise PostingError(f"IBAN-ul beneficiarului: {err}")

    # blocarea perioadei: două cereri simultane nu pot include aceleași sume în două ordine
    get_period(db, organization_id, data.year, data.month, lock=True)
    rows = period_entries(db, organization_id, data.year, data.month)
    if not rows:
        raise PostingError(f"Nu există calculul salariului pe {data.month:02d}.{data.year}")
    # ce e deja inclus în alte plăți cumulate de același tip (rând de calcul + grant)
    paid = set(
        db.execute(
            select(PaymentOrderLine.payroll_entry_id, PaymentOrderLine.grant_id)
            .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
            .join(Document, Document.id == PaymentOrder.document_id)
            .where(
                Document.organization_id == organization_id,
                Document.deletion_mark.is_not(True),
                PaymentOrder.kind == "grouped_tax",
                PaymentOrder.tax_kind == data.tax_kind,
                PaymentOrderLine.payroll_entry_id.in_([r.entry.id for r in rows]),
            )
        ).all()
    )
    lines: list[PaymentOrderLine] = []
    per_person: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    names: dict[uuid.UUID, str] = {}
    for row in rows:
        if data.tax_kind == "net_salary":
            civil = row.contract.type != ContractType.cim
            if (data.person_id is None and civil) or (data.person_id is not None and (row.person.id != data.person_id or not civil)):
                continue
        for part in (row.entry.calc_details or {}).get("funding", []):
            grant_id = uuid.UUID(part["grant_id"]) if part.get("grant_id") else None  # None = activitatea proprie
            amount = Decimal(part[component])
            if amount <= 0 or (grant and grant_id != grant.id) or (data.own_activity and grant_id is not None) \
                    or (row.entry.id, grant_id) in paid:
                continue
            lines.append(
                PaymentOrderLine(
                    person_id=row.person.id, payroll_entry_id=row.entry.id, grant_id=grant_id, amount=amount
                )
            )
            per_person[row.person.id] += amount
            names[row.person.id] = row.person.full_name
    if not lines:
        raise PostingError("Nu există sume de plătit (sau sunt deja incluse în alte plăți cumulate)")
    if data.tax_kind == "net_salary" and data.doc_date:
        # ordinul salariului net e îndreptarea către plată: data lui e data reală a plății rândului (IPC21, scutiri)
        included = {ln.payroll_entry_id for ln in lines}
        for row in rows:
            if row.entry.id in included and row.entry.paid_on is None:
                row.entry.paid_on = data.doc_date
    total = sum((ln.amount for ln in lines), Decimal(0))
    prefix = data.purpose_prefix or (f"{label} {data.month:02d}.{data.year}" + (f" proiect {grant.code}" if grant else ""))
    if data.tax_kind == "net_salary" and not iban:
        iban = last_salary_iban(db, organization_id, bank.id)
    people = sorted(((names[pid], amount) for pid, amount in per_person.items()), key=lambda x: x[0])
    purpose = build_purpose(prefix, people, data.purpose_limit)

    doc = Document(
        organization_id=organization_id,
        type=DocumentType.payment_order,
        doc_number=data.doc_number,
        doc_date=data.doc_date,
        total_amount=total,
        currency="MDL",
        uploaded_by=user_id,
        counterparty_id=counterparty.id if counterparty else None,
    )
    db.add(doc)
    db.flush()
    order = PaymentOrder(
        document_id=doc.id,
        direction=PaymentDirection.outgoing,
        purpose=purpose,
        bank_account_id=bank.id,
        beneficiary_name=data.beneficiary_name or (counterparty.name if counterparty else None),
        beneficiary_iban=iban,
        beneficiary_idno=data.beneficiary_idno or (counterparty.idno if counterparty else None),
        counterparty_bank_account_id=account.id if account else None,
        is_urgent=data.is_urgent,
        kind="grouped_tax",
        tax_kind=data.tax_kind,
        lines=lines,
    )
    db.add(order)
    db.flush()
    write_audit(
        db,
        action="create",
        entity="documents",
        entity_id=doc.id,
        organization_id=organization_id,
        user_id=user_id,
        new_values={"kind": "grouped_tax", "tax_kind": data.tax_kind, "lines": len(lines), "total": str(total)},
    )
    return doc, order


def delete_grouped_payment(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID, user_id) -> None:
    row = db.execute(
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(Document.id == document_id, Document.organization_id == organization_id)
        .with_for_update(of=Document)
    ).first()
    if row is None or row[1].kind != "grouped_tax":
        raise PostingError("Plata cumulată nu a fost găsită")
    doc, order = row
    if doc.is_posted:
        raise PostingError("Plata este înregistrată; anulați înregistrarea întâi")
    entry_ids = {ln.payroll_entry_id for ln in order.lines if ln.payroll_entry_id} if order.tax_kind == "net_salary" else set()
    db.delete(order)
    db.flush()
    db.delete(doc)
    db.flush()
    for entry in db.scalars(select(PayrollEntry).where(PayrollEntry.id.in_(entry_ids))) if entry_ids else []:
        # data plății rândului = cel mai vechi ordin de salariu net rămas care îl cuprinde
        entry.paid_on = db.scalar(
            select(func.min(Document.doc_date)).select_from(PaymentOrderLine)
            .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
            .join(Document, Document.id == PaymentOrder.document_id)
            .where(PaymentOrderLine.payroll_entry_id == entry.id, PaymentOrder.tax_kind == "net_salary",
                   Document.deletion_mark.is_not(True))
        )  # fmt: skip
    write_audit(
        db, action="delete", entity="documents", entity_id=document_id, organization_id=organization_id, user_id=user_id
    )
    db.flush()
