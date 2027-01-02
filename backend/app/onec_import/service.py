"""Importul din exportul XML al 1C: plan de conturi, contrapartide, solduri inițiale, reconcilierea balanței.

Format (prelucrarea de export XML, docs/01 F7.1) — vezi `parse_export`. Importul se poate repeta
fără dubluri: obiectele se regăsesc după GUID (`onec_id_map`), conturile după cod, contrapartidele
după GUID sau IDNO. Funcțiile nu fac commit (DEZVOLTARE.md, principiul 5)."""

import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.catalogs.models import Account, Counterparty
from app.core.enums import AccountKind, DocumentType, ImportStatus, LineKind, SubcontoType
from app.documents.duplicates import duplicate_invoice
from app.documents.models import Invoice, InvoiceLine
from app.grants.models import CostItem
from app.documents.models import Document
from app.onec_import.models import OnecIdMap, OnecImportRun, OpeningBalance
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document, unpost_document
from app.posting.models import EntryLine

OFFSET_ACCOUNT_CODE = "000"  # cont tehnic de contrapartidă pentru soldurile inițiale (partidă simplă → dublă)
OPENING_DOC_NUMBER = "SOLD-INITIAL"
OPENING_DOC_SOURCE = "onec-import"  # marca documentului creat de import (în `file_name`)
CATALOG_COUNTERPARTY = "Catalog.Контрагенты"
CENT = Decimal("0.01")


class ImportFormatError(ValueError):
    """Fișierul de export nu poate fi citit; mesajul e pentru utilizator."""


@dataclass
class AccountRow:
    code: str
    name: str
    kind: AccountKind
    is_currency: bool


@dataclass
class CounterpartyRow:
    guid: uuid.UUID
    name: str
    idno: str | None
    vat_code: str | None
    address: str | None


@dataclass
class BalanceRow:
    account_code: str
    debit: Decimal
    credit: Decimal
    counterparty_guid: uuid.UUID | None = None


@dataclass
class ArticleRow:
    name: str
    con5_article: str | None = None


@dataclass
class ItemRow:
    """Bun din nomenclator (materiale / mărfuri), cu stocul la data soldurilor (cantitate și valoare), dacă e dat."""

    code: str | None
    name: str
    unit: str
    account_code: str | None
    kind: str | None
    quantity: Decimal | None = None
    amount: Decimal | None = None
    id: uuid.UUID | None = None


@dataclass
class PersonRow:
    """Angajat / persoană fizică (fără contract: contractele se trec la Salarii)."""

    full_name: str
    idnp: str
    tab_number: str | None
    birth_date: date | None
    gender: str | None


@dataclass
class AssetRow:
    """Mijloc fix cu valoarea de intrare și amortizarea acumulată la data soldurilor."""

    inventory_no: str
    name: str
    initial_cost: Decimal
    accumulated: Decimal
    commissioning_date: date | None
    useful_life_months: int | None
    account_code: str | None
    depreciation_account_code: str | None
    id: uuid.UUID | None = None


@dataclass
class DocumentRow:
    """Factură primită din 1C (fără rânduri de detaliu: o singură linie cu suma totală)."""

    number: str
    series: str | None
    doc_date: date
    counterparty_guid: uuid.UUID
    counterparty_name: str
    counterparty_idno: str | None
    amount: Decimal
    description: str | None = None
    guid: str | None = None


@dataclass
class ParsedExport:
    source: str = "xml"
    articles: list[ArticleRow] = field(default_factory=list)
    documents: list[DocumentRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # raportul de erori al rândurilor invalide
    accounts: list[AccountRow] = field(default_factory=list)
    counterparties: list[CounterpartyRow] = field(default_factory=list)
    balance_date: date | None = None
    balances: list[BalanceRow] = field(default_factory=list)
    control_date: date | None = None
    control: list[BalanceRow] = field(default_factory=list)
    items: list[ItemRow] = field(default_factory=list)
    persons: list[PersonRow] = field(default_factory=list)
    assets: list[AssetRow] = field(default_factory=list)


def _money(value: str | None, where: str) -> Decimal:
    """Suma cu semn („-50.00”, „1 234,50”); cel mult 2 zecimale, nu se rotunjește în tăcere."""
    clean = re.sub(r"[\s\u00a0]", "", value or "").replace(",", ".") or "0"
    try:
        amount = Decimal(clean)
    except InvalidOperation:
        raise ImportFormatError(f"{where}: sumă invalidă „{value}”") from None
    if not amount.is_finite() or amount != amount.quantize(CENT):
        raise ImportFormatError(f"{where}: suma trebuie să aibă cel mult 2 zecimale („{value}”)")
    return amount


def _date(value: str | None, where: str) -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        raise ImportFormatError(f"{where}: data trebuie să fie AAAA-LL-ZZ") from None


def _guid(value: str | None, where: str) -> uuid.UUID:
    try:
        return uuid.UUID((value or "").strip())
    except ValueError:
        raise ImportFormatError(f"{where}: GUID invalid „{value}”") from None


def parse_xml(text: str) -> ET.Element:
    """Parsare sigură: DOCTYPE / entități sunt refuzate (XXE, „billion laughs”)."""
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ImportFormatError("DOCTYPE și entitățile XML nu sunt permise")
    try:
        return ET.fromstring(text)  # str: declarația `encoding=` din prolog e ignorată
    except ET.ParseError as exc:
        raise ImportFormatError(f"XML invalid: {exc}") from None


def _balances(node: ET.Element, label: str) -> list[BalanceRow]:
    rows = []
    for i, b in enumerate(node.findall("Balance"), start=1):
        where = f"{label}, rândul {i}"
        code = (b.get("account") or "").strip()
        if not code:
            raise ImportFormatError(f"{where}: lipsește contul")
        cp = b.get("counterparty_guid")
        debit, credit = _money(b.get("debit"), where), _money(b.get("credit"), where)
        net = debit - credit  # storno (sume negative) → se reduce la o singură parte, cu semnul corect
        rows.append(BalanceRow(code, max(net, Decimal(0)), max(-net, Decimal(0)), _guid(cp, where) if cp else None))
    return rows


def parse_export(text: str) -> ParsedExport:
    """Structura exportului::

        <Export>
          <Accounts><Account code="221" name="Creanțe" kind="active" currency="false"/></Accounts>
          <Counterparties><Counterparty guid="…" name="…" idno="…" vat_code="…" address="…"/></Counterparties>
          <Balances date="2026-01-01"><Balance account="221" debit="100.00" credit="0" counterparty_guid="…"/></Balances>
          <ControlBalances date="2026-01-01"><Balance account="221" debit="100.00" credit="0"/></ControlBalances>
        </Export>

    `ControlBalances` = balanța din 1C la o dată, pentru reconciliere (F7.4)."""
    root = parse_xml(text)
    if root.tag != "Export":
        raise ImportFormatError("Rădăcina documentului trebuie să fie <Export>")
    out = ParsedExport()
    seen: set[str] = set()
    for a in root.findall("Accounts/Account"):
        code = (a.get("code") or "").strip()
        if not code or len(code) > 10:
            raise ImportFormatError(f"Cont cu cod invalid „{code}” (1–10 caractere)")
        if code in seen:
            raise ImportFormatError(f"Contul {code} apare de două ori")
        seen.add(code)
        try:
            kind = AccountKind(a.get("kind") or "active_passive")
        except ValueError:
            raise ImportFormatError(f"Contul {code}: tip necunoscut „{a.get('kind')}”") from None
        out.accounts.append(AccountRow(code, a.get("name") or code, kind, (a.get("currency") or "").strip().lower() in ("true", "1")))
    for i, c in enumerate(root.findall("Counterparties/Counterparty"), start=1):
        where = f"Contrapartida {i}"
        name = (c.get("name") or "").strip()
        if not name:
            raise ImportFormatError(f"{where}: lipsește denumirea")
        idno = (c.get("idno") or "").strip() or None
        if idno and len(idno) > 13:
            raise ImportFormatError(f"{where}: IDNO mai lung de 13 caractere")
        out.counterparties.append(
            CounterpartyRow(_guid(c.get("guid"), where), name, idno, c.get("vat_code") or None, c.get("address") or None)
        )
    if (node := root.find("Balances")) is not None:
        out.balance_date = _date(node.get("date"), "Balances")
        out.balances = _balances(node, "Balances")
    if (node := root.find("ControlBalances")) is not None:
        out.control_date = _date(node.get("date"), "ControlBalances")
        out.control = _balances(node, "ControlBalances")
    return out


def _mapped(db: Session, organization_id: uuid.UUID, onec_type: str, guid: uuid.UUID) -> OnecIdMap | None:
    return db.scalar(
        select(OnecIdMap).where(
            OnecIdMap.organization_id == organization_id, OnecIdMap.onec_type == onec_type, OnecIdMap.onec_guid == guid
        )
    )


def _import_accounts(db: Session, org_id: uuid.UUID, rows: list[AccountRow]) -> dict:
    existing = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org_id))}
    created = 0
    for r in rows:
        if r.code in existing:
            existing[r.code].name = r.name
        else:
            acc = Account(organization_id=org_id, code=r.code, name=r.name, account_kind=r.kind, is_currency=r.is_currency)
            db.add(acc)
            existing[r.code] = acc
            created += 1
    db.flush()
    return {"created": created, "existing": len(rows) - created}


def _import_counterparties(db: Session, org_id: uuid.UUID, run: OnecImportRun, rows: list[CounterpartyRow]) -> dict:
    created = updated = 0
    for r in rows:
        link = _mapped(db, org_id, CATALOG_COUNTERPARTY, r.guid)
        cp = db.get(Counterparty, link.local_id) if link else None
        if cp is not None and cp.organization_id != org_id:
            cp = None
        if cp is None and r.idno:
            cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == org_id, Counterparty.idno == r.idno))
        if cp is None:
            cp = Counterparty(organization_id=org_id, name=r.name, idno=r.idno, vat_code=r.vat_code, address=r.address)
            db.add(cp)
            created += 1
        else:
            cp.name, cp.vat_code, cp.address = r.name, r.vat_code or cp.vat_code, r.address or cp.address
            updated += 1
        db.flush()
        if cp.onec_guid is None:
            cp.onec_guid = r.guid
        if link is None:
            db.add(OnecIdMap(organization_id=org_id, onec_type=CATALOG_COUNTERPARTY, onec_guid=r.guid,
                             local_table="counterparties", local_id=cp.id, import_run_id=run.id))  # fmt: skip
        else:
            link.local_id, link.import_run_id = cp.id, run.id
    db.flush()
    return {"created": created, "updated": updated}


def _accounts_by_code(db: Session, org_id: uuid.UUID) -> dict[str, Account]:
    return {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org_id))}


def _offset_account(db: Session, org_id: uuid.UUID, accounts: dict[str, Account]) -> Account:
    acc = accounts.get(OFFSET_ACCOUNT_CODE)
    if acc is None:
        acc = Account(organization_id=org_id, code=OFFSET_ACCOUNT_CODE, name="Solduri inițiale (cont tehnic)",
                      account_kind=AccountKind.active_passive)  # fmt: skip
        db.add(acc)
        db.flush()
        accounts[OFFSET_ACCOUNT_CODE] = acc
    return acc


def _import_balances(
    db: Session, org_id: uuid.UUID, run: OnecImportRun, user_id: uuid.UUID, parsed: ParsedExport
) -> dict:
    """Soldurile inițiale: păstrate în `opening_balances` și înregistrate prin motor ca un document
    „SOLD-INITIAL” (Dt cont / Kt 000 pentru sold debitor, invers pentru creditor). Repetarea înlocuiește."""
    on = parsed.balance_date
    assert on is not None
    accounts = _accounts_by_code(db, org_id)
    detail = detail_lines(db, org_id, parsed, accounts, on)
    unknown = sorted({b.account_code for b in parsed.balances} - set(accounts))
    if unknown:
        raise ImportFormatError(f"Conturi necunoscute în solduri: {', '.join(unknown)} (adăugați-le în <Accounts>)")
    if OFFSET_ACCOUNT_CODE in {b.account_code for b in parsed.balances}:
        raise ImportFormatError(f"Contul {OFFSET_ACCOUNT_CODE} este rezervat soldurilor inițiale")
    offset = _offset_account(db, org_id, accounts)

    cp_ids: dict[uuid.UUID, uuid.UUID] = {}
    for b in parsed.balances:
        if b.counterparty_guid and b.counterparty_guid not in cp_ids:
            link = _mapped(db, org_id, CATALOG_COUNTERPARTY, b.counterparty_guid)
            if link is None:
                raise ImportFormatError(f"Contrapartida {b.counterparty_guid} din solduri nu e în <Counterparties>")
            cp_ids[b.counterparty_guid] = link.local_id

    db.execute(
        delete(OpeningBalance).where(
            OpeningBalance.organization_id == org_id, OpeningBalance.balance_date == on, OpeningBalance.imported_from_1c
        )
    )
    lines: list[LineInput] = []
    # soldul pe cont dat și pe detalii (stocuri pe bunuri, mijloace fixe pe obiecte): trebuie să fie egale;
    # se înregistrează detaliile (cu cantitatea și analitica), nu suma pe cont
    by_code: dict[str, Decimal] = {}
    for b in parsed.balances:
        by_code[b.account_code] = by_code.get(b.account_code, Decimal(0)) + b.debit - b.credit
    for code, (net_detail, _) in detail.items():
        if code in by_code and by_code[code] != net_detail:
            raise ImportFormatError(f"Contul {code}: soldul din balanță ({by_code[code]}) diferă de suma pe "
                                    f"{'bunuri' if code[:1] == '2' else 'obiecte'} ({net_detail}) — corectați fișierul")  # fmt: skip
        if code not in by_code:
            db.add(OpeningBalance(organization_id=org_id, account_id=accounts[code].id, balance_date=on,
                                  debit=max(net_detail, Decimal(0)), credit=max(-net_detail, Decimal(0)), imported_from_1c=True))  # fmt: skip
    for _, extra in detail.values():
        lines.extend(extra)
    for b in parsed.balances:
        subconto = {"counterparty_id": str(cp_ids[b.counterparty_guid])} if b.counterparty_guid else None
        db.add(OpeningBalance(organization_id=org_id, account_id=accounts[b.account_code].id, balance_date=on,
                              debit=b.debit, credit=b.credit, subconto=subconto, imported_from_1c=True))  # fmt: skip
        net = b.debit - b.credit
        if net == 0 or b.account_code in detail:
            continue
        analytics = [AnalyticsInput("D" if net > 0 else "K", SubcontoType.counterparty, cp_ids[b.counterparty_guid])] \
            if b.counterparty_guid else []  # fmt: skip
        acc = accounts[b.account_code].id
        lines.append(
            LineInput(debit_account_id=acc if net > 0 else offset.id, credit_account_id=offset.id if net > 0 else acc,
                      amount=abs(net), entry_date=on, description="Sold inițial din 1C", analytics=analytics)  # fmt: skip
        )
    db.flush()

    doc = db.scalar(
        select(Document).where(
            Document.organization_id == org_id,
            Document.type == DocumentType.other,
            Document.doc_number == OPENING_DOC_NUMBER,
            Document.doc_date == on,
            Document.file_name == OPENING_DOC_SOURCE,
        )
    )
    if doc is None:
        doc = Document(organization_id=org_id, type=DocumentType.other, doc_number=OPENING_DOC_NUMBER, doc_date=on,
                       file_name=OPENING_DOC_SOURCE, uploaded_by=user_id)  # fmt: skip
        db.add(doc)
        db.flush()
    doc.total_amount = sum((x.amount for x in lines), Decimal(0))
    if lines:
        post_document(db, organization_id=org_id, document_id=doc.id, lines=lines, user_id=user_id,
                      rule_refs=["import 1C: solduri inițiale"])  # fmt: skip
    elif doc.is_posted:
        unpost_document(db, organization_id=org_id, document_id=doc.id, user_id=user_id)  # corecție: nu mai sunt solduri
    return {"rows": len(parsed.balances), "posted_lines": len(lines), "document_id": str(doc.id),
            "detail_accounts": sorted(detail)}  # fmt: skip


def detail_lines(db: Session, org_id: uuid.UUID, parsed: ParsedExport, accounts: dict[str, Account], on: date) -> dict:
    """Înregistrările soldurilor pe bunuri (Dt 21x / Kt 000, cu cantitatea) și pe mijloace fixe (Dt 123 / Kt 000 valoarea
    de intrare, Dt 000 / Kt 124 amortizarea), grupate pe cod de cont: {cod: (sold net, [linii])}."""
    from app.onec_import.registers import asset_accounts, item_account

    offset = _offset_account(db, org_id, accounts)
    out: dict[str, tuple[Decimal, list[LineInput]]] = {}

    def add(code: str, net: Decimal, line: LineInput) -> None:
        total, ls = out.get(code, (Decimal(0), []))
        out[code] = (total + net, [*ls, line])

    for it in parsed.items:
        if not it.amount or it.id is None:
            continue
        code = item_account(it)
        add(code, it.amount, LineInput(debit_account_id=accounts[code].id, credit_account_id=offset.id, amount=it.amount,
                                       quantity=it.quantity, entry_date=on, description=f"Sold inițial: {it.name}",
                                       analytics=[AnalyticsInput("D", SubcontoType.item, it.id)]))  # fmt: skip
    for a in parsed.assets:
        if a.id is None:
            continue
        acc, dep = asset_accounts(a)
        if a.initial_cost:
            add(acc, a.initial_cost, LineInput(debit_account_id=accounts[acc].id, credit_account_id=offset.id, amount=a.initial_cost,
                                               entry_date=on, description=f"Sold inițial MF {a.inventory_no}",
                                               analytics=[AnalyticsInput("D", SubcontoType.fixed_asset, a.id)]))  # fmt: skip
        if a.accumulated:
            add(dep, -a.accumulated, LineInput(debit_account_id=offset.id, credit_account_id=accounts[dep].id, amount=a.accumulated,
                                               entry_date=on, description=f"Amortizarea acumulată MF {a.inventory_no}",
                                               analytics=[AnalyticsInput("K", SubcontoType.fixed_asset, a.id)]))  # fmt: skip
    return out


def app_balances(db: Session, org_id: uuid.UUID, as_of: date) -> dict[str, Decimal]:
    """Soldul net (Dt − Kt) pe cod de cont din înregistrări, până la `as_of` inclusiv; fără contul tehnic."""
    sign = {}
    out: dict[str, Decimal] = {}
    for side, column in (("D", EntryLine.debit_account_id), ("K", EntryLine.credit_account_id)):
        sign[side] = 1 if side == "D" else -1
        rows = db.execute(
            select(Account.code, func.sum(EntryLine.amount))
            .join(Account, Account.id == column)
            .where(EntryLine.organization_id == org_id, EntryLine.entry_date <= as_of)
            .group_by(Account.code)
        ).all()
        for code, total in rows:
            out[code] = out.get(code, Decimal(0)) + sign[side] * total
    out.pop(OFFSET_ACCOUNT_CODE, None)
    return out


def reconcile(db: Session, org_id: uuid.UUID, as_of: date, rows: list[BalanceRow]) -> dict:
    """Balanța din 1C (rânduri Dt/Kt pe cont) vs. balanța din aplicație la aceeași dată, pe fiecare cont (F7.4)."""
    expected: dict[str, Decimal] = {}
    for r in rows:
        expected[r.account_code] = expected.get(r.account_code, Decimal(0)) + r.debit - r.credit
    actual = app_balances(db, org_id, as_of)
    diffs, matched = [], 0
    for code in sorted(set(expected) | {c for c, v in actual.items() if v != 0}):
        e, a = expected.get(code, Decimal(0)), actual.get(code, Decimal(0))
        if e == a:
            matched += 1
        else:
            diffs.append({"account_code": code, "onec": str(e), "app": str(a), "difference": str(a - e)})
    return {"date": as_of.isoformat(), "accounts": matched + len(diffs), "matched": matched,
            "differences": diffs, "ok": not diffs}  # fmt: skip


CATALOG_ARTICLE = "Catalog.StatiiCheltuieli"
DOCUMENT_INVOICE = "Document.FacturaPrimita"


def apply_account_map(parsed: ParsedExport, account_map: dict[str, str]) -> None:
    """Maparea codurilor de cont 1C pe conturile ContaHub (înainte de import / previzualizare)."""
    if not account_map:
        return
    for a in parsed.accounts:
        a.code = account_map.get(a.code, a.code)
    for b in (*parsed.balances, *parsed.control):
        b.account_code = account_map.get(b.account_code, b.account_code)


def _import_articles(db: Session, org_id: uuid.UUID, rows: list[ArticleRow]) -> dict:
    existing = {c.name.strip().lower(): c for c in db.scalars(select(CostItem).where(CostItem.organization_id == org_id))}
    created = updated = 0
    for r in rows:
        key = r.name.strip().lower()
        if key in existing:
            if r.con5_article and not existing[key].con5_article:
                existing[key].con5_article = r.con5_article
                updated += 1
        else:
            item = CostItem(organization_id=org_id, name=r.name.strip(), con5_article=r.con5_article)
            db.add(item)
            existing[key] = item
            created += 1
    db.flush()
    return {"created": created, "updated": updated, "existing": len(rows) - created - updated}


def _import_documents(db: Session, org_id: uuid.UUID, run: OnecImportRun, user_id: uuid.UUID, rows: list[DocumentRow]) -> dict:
    """Facturile primite devin ciorne (neînregistrate): contabilul le verifică și le înregistrează.
    Idempotent: același GUID din 1C — sau același furnizor + număr + serie + dată — nu se dublează."""
    created = skipped = 0
    for r in rows:
        guid = uuid.UUID(r.guid) if r.guid and _is_uuid(r.guid) else uuid.uuid5(
            uuid.UUID(int=0), f"{org_id}|{r.counterparty_guid}|{r.series or ''}|{r.number.lower()}|{r.doc_date}"
        )
        if _mapped(db, org_id, DOCUMENT_INVOICE, guid) is not None:
            skipped += 1
            continue
        link = _mapped(db, org_id, CATALOG_COUNTERPARTY, r.counterparty_guid)
        cp = db.get(Counterparty, link.local_id) if link else None
        if cp is None and r.counterparty_idno:
            cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == org_id, Counterparty.idno == r.counterparty_idno))
        if cp is None:
            cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == org_id, func.lower(Counterparty.name) == r.counterparty_name.lower()))
        if cp is None:
            cp = Counterparty(organization_id=org_id, name=r.counterparty_name, idno=r.counterparty_idno)
            db.add(cp)
            db.flush()
        if duplicate_invoice(db, organization_id=org_id, counterparty_id=cp.id, doc_number=r.number, doc_date=r.doc_date, series=r.series):
            skipped += 1
            continue
        doc = Document(organization_id=org_id, type=DocumentType.invoice, doc_number=r.number, doc_date=r.doc_date,
                       counterparty_id=cp.id, total_amount=r.amount, uploaded_by=user_id)  # fmt: skip
        db.add(doc)
        db.flush()
        inv = Invoice(document_id=doc.id, series=r.series)
        inv.lines = [InvoiceLine(position=0, description=r.description or f"Import 1C, factura {r.number}", amount=r.amount,
                                 line_kind=LineKind.service)]  # fmt: skip
        db.add(inv)
        db.add(OnecIdMap(organization_id=org_id, onec_type=DOCUMENT_INVOICE, onec_guid=guid, local_table="documents",
                         local_id=doc.id, import_run_id=run.id))  # fmt: skip
        db.flush()
        created += 1
    return {"created": created, "skipped": skipped}


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False


def preview_parsed(db: Session, org_id: uuid.UUID, parsed: ParsedExport) -> dict:
    """Previzualizare fără scriere: ce se creează / există deja, conturile necunoscute, erorile."""
    from app.onec_import.registers import registers_preview

    accounts = _accounts_by_code(db, org_id)
    known_cp = {c.idno for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == org_id)) if c.idno}
    known_cp_names = {c.name.lower() for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == org_id))}
    cost = {c.name.strip().lower() for c in db.scalars(select(CostItem).where(CostItem.organization_id == org_id))}
    parsed_codes = {a.code for a in parsed.accounts}
    unknown = sorted({b.account_code for b in parsed.balances} - set(accounts) - parsed_codes)
    reg = registers_preview(db, org_id, parsed, set(accounts) | parsed_codes)
    return {
        "source": parsed.source,
        "accounts": {"total": len(parsed.accounts), "new": sum(a.code not in accounts for a in parsed.accounts),
                     "rows": [{"code": a.code, "name": a.name, "exists": a.code in accounts} for a in parsed.accounts[:200]]},  # fmt: skip
        "counterparties": {"total": len(parsed.counterparties),
                           "new": sum(not ((c.idno and c.idno in known_cp) or c.name.lower() in known_cp_names) for c in parsed.counterparties),
                           "rows": [{"name": c.name, "idno": c.idno} for c in parsed.counterparties[:200]]},  # fmt: skip
        "balances": {"total": len(parsed.balances), "date": parsed.balance_date.isoformat() if parsed.balance_date else None,
                     "unknown_accounts": unknown, "debit": str(sum((b.debit for b in parsed.balances), Decimal(0))),
                     "credit": str(sum((b.credit for b in parsed.balances), Decimal(0)))},  # fmt: skip
        "articles": {"total": len(parsed.articles), "new": sum(a.name.strip().lower() not in cost for a in parsed.articles)},
        "documents": {"total": len(parsed.documents), "amount": str(sum((d.amount for d in parsed.documents), Decimal(0))),
                      "rows": [{"number": d.number, "date": d.doc_date.isoformat(), "counterparty": d.counterparty_name,
                                "amount": str(d.amount)} for d in parsed.documents[:200]]},  # fmt: skip
        **reg,
        "errors": parsed.errors,
        "ok": not parsed.errors and not unknown and not reg["register_unknown_accounts"],
    }


def run_import(
    db: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID, text: str | None = None,
    parsed: ParsedExport | None = None, period_from: date | None = None, period_to: date | None = None,
) -> OnecImportRun:  # fmt: skip
    """O rulare de import: totul sau nimic (la eroare ruta face rollback și notează rularea eșuată)."""
    if parsed is None:
        parsed = parse_export(text or "")
    run = OnecImportRun(organization_id=organization_id, source=parsed.source, period_from=period_from, period_to=period_to,
                        status=ImportStatus.running, started_by=user_id, started_at=datetime.now())  # fmt: skip
    db.add(run)
    db.flush()
    stats: dict = {"accounts": _import_accounts(db, organization_id, parsed.accounts)}
    stats["counterparties"] = _import_counterparties(db, organization_id, run, parsed.counterparties)
    if parsed.articles:
        stats["articles"] = _import_articles(db, organization_id, parsed.articles)
    if parsed.items or parsed.persons or parsed.assets:
        from app.onec_import.registers import import_registers

        stats.update(import_registers(db, organization_id, parsed))
        if parsed.balance_date is None and (any(i.amount for i in parsed.items) or any(a.initial_cost for a in parsed.assets)):
            raise ImportFormatError("Stocurile / mijloacele fixe au valori, dar lipsește data soldurilor (coloana „data”)")
    if parsed.documents:
        stats["documents"] = _import_documents(db, organization_id, run, user_id, parsed.documents)
    if parsed.errors:
        stats["skipped_errors"] = parsed.errors[:200]
    if parsed.balance_date is not None:
        stats["opening_balances"] = _import_balances(db, organization_id, run, user_id, parsed)
    run.stats = stats
    if parsed.control_date is not None:
        run.reconciliation = reconcile(db, organization_id, parsed.control_date, parsed.control)
    run.status = ImportStatus.done
    run.finished_at = datetime.now()
    write_audit(db, action="import_1c", entity="onec_import_runs", entity_id=run.id, organization_id=organization_id,
                user_id=user_id, new_values=stats)  # fmt: skip
    db.flush()
    return run


__all__ = ["ImportFormatError", "PostingError", "parse_export", "reconcile", "run_import"]
