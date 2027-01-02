"""Documentele 1C devin documente ContaHub adevărate (nu doar înregistrări): conturile bancare, plățile și încasările
din cont (ordine de plată), facturile de cumpărare cu rândurile lor. Documentele contabilizate în 1C au deja
înregistrările aduse din 1C (aceleași sume): aici primesc felul, antetul și rândurile. Cele necontabilizate în 1C
intră ca documente necontabilizate, fără înregistrări; cele marcate pentru ștergere rămân marcate.
Legătura cu 1C stă în `onec_id_map`, deci repetarea importului nu dublează nimic."""

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bank.models import BankAccount
from app.catalogs.models import Account
from app.core import crypto
from app.core.crypto_bank import normalize_iban
from app.core.enums import DocumentType, LineKind, PaymentDirection
from app.documents.models import Document, Invoice, InvoiceLine, PaymentOrder
from app.l2.models import CounterpartyBankAccount
from app.onec_import.infobase import Infobase
from app.onec_import.models import OnecIdMap, OnecImportRun

SOURCE = "onec-infobase"
CENT = Decimal("0.01")
# felul operației 1C → operațiunea ContaHub (treasury.service.OPS)
OUT_OPS = {"ОплатаПоставщику": "supplier", "ПеречислениеЗаработнойПлатыРаботнику": "salary", "ПеречислениеНалога": "budget",
           "ПереводНаДругойСчет": "other", "ВозвратПокупателю": "customer_refund", "ПрочиеРасчетыСКонтрагентами": "other",
           "ПрочееСписание": "other", "СнятиеНаличных": "cash_withdrawal", "ВыдачаПодотчетномуЛицу": "advance_issue"}  # fmt: skip
IN_OPS = {"ОплатаПокупателя": "customer", "ВозвратОтПоставщика": "supplier_refund", "ПереводСДругогоСчета": "other",
          "ПрочееПоступление": "other", "НКО_ЦелевоеПоступление": "tranche", "ВзносНаличными": "cash_deposit"}  # fmt: skip
TAX_WORDS = (("подоход", "income_tax"), ("venit", "income_tax"), ("медицин", "cnam"), ("medical", "cnam"),
             ("социал", "cnas"), ("пенсион", "cnas"), ("social", "cnas"))  # fmt: skip


def _link(db: Session, org_id: uuid.UUID, onec_type: str, g: str) -> OnecIdMap | None:
    return db.scalar(select(OnecIdMap).where(OnecIdMap.organization_id == org_id, OnecIdMap.onec_type == onec_type,
                                             OnecIdMap.onec_guid == uuid.UUID(g)))  # fmt: skip


def _remember(db: Session, org_id: uuid.UUID, run: OnecImportRun, onec_type: str, g: str, table: str, local_id) -> None:
    db.add(OnecIdMap(organization_id=org_id, onec_type=onec_type, onec_guid=uuid.UUID(g), local_table=table,
                     local_id=local_id, import_run_id=run.id))  # fmt: skip


def _money(v) -> Decimal:
    return Decimal(v or 0).quantize(CENT)


class _Ctx:
    def __init__(self, db: Session, org_id: uuid.UUID, run: OnecImportRun, ib: Infobase, refs: dict, user_id):
        self.db, self.org_id, self.run, self.ib, self.refs, self.user_id = db, org_id, run, ib, refs, user_id
        self.accounts = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org_id))}
        self.acc_code = {a["guid"]: a["code"] for a in ib.accounts if a.get("guid")}
        self.bank_refs = {b["_guid"]: b for b in ib.objects.get("Reference.БанковскиеСчета", [])}
        self.own_accounts: dict[str, uuid.UUID] = {}
        self.invoice_of: dict[str, uuid.UUID] = {}

    def account(self, g: str | None) -> uuid.UUID | None:
        acc = self.accounts.get(self.acc_code.get(g or "", ""))
        return acc.id if acc else None

    def counterparty(self, g: str | None) -> uuid.UUID | None:
        return self.refs.get(("counterparty", g or ""))

    def existing(self, kind: str, d: dict, model) -> bool:
        """Documentul a fost deja completat (de importul anterior): rămâne cum l-a lăsat contabilul."""
        link = _link(self.db, self.org_id, f"Document.{kind}", d["_guid"])
        return bool(link and self.db.scalar(select(model.id).where(model.document_id == link.local_id)))

    def document(self, kind: str, d: dict, doc_type: DocumentType, number: str | None = None, when=None,
                 counterparty: str | None = None, amount=None) -> Document:  # fmt: skip
        """Documentul ContaHub al documentului 1C: cel adus deja cu înregistrările, altfel unul nou necontabilizat."""
        link = _link(self.db, self.org_id, f"Document.{kind}", d["_guid"])
        doc = self.db.get(Document, link.local_id) if link else None
        if doc is None:
            doc = Document(organization_id=self.org_id, is_posted=False, file_name=SOURCE, uploaded_by=self.user_id)
            self.db.add(doc)
        doc.type = doc_type
        doc.doc_number = (number or d["_number"] or "1C")[:60]
        doc.doc_date = when or d["_date"]
        doc.deletion_mark = bool(d["_marked"])
        doc.counterparty_id = self.counterparty(counterparty) or doc.counterparty_id
        if amount is not None:
            doc.total_amount = _money(amount)
        doc.currency = (self.ib.names.get(d.get("ВалютаДокумента") or "", "MDL") or "MDL")[:3]
        self.db.flush()
        if link is None:
            _remember(self.db, self.org_id, self.run, f"Document.{kind}", d["_guid"], "documents", doc.id)
        return doc


def import_documents(db: Session, org_id: uuid.UUID, run: OnecImportRun, ib: Infobase, refs: dict, user_id) -> dict:
    ctx = _Ctx(db, org_id, run, ib, refs, user_id)
    stats = {"bank_accounts": _bank_accounts(ctx)}
    stats["invoices"] = _invoices(ctx)
    stats["payments"] = _payments(ctx)
    db.flush()
    from app.treasury.settlements import settle_fifo

    # 1C n-a legat plățile de facturi: plățile către furnizor sting facturile partenerului, cele mai vechi întâi
    _p, n_inv, amount = settle_fifo(db, org_id, user_id)
    stats["settled"] = {"invoices": n_inv, "amount": str(amount)}
    return stats


def _bank_accounts(ctx: _Ctx) -> dict:
    org_guid = ctx.ib.organizations[0]["guid"] if ctx.ib.organizations else None
    made = cp_made = 0
    paid_to: dict[str, int] = {}  # contul partenerului 1C → câte plăți au plecat pe el
    used: dict[str, dict[str, int]] = {}  # contul bancar 1C → contul contabil folosit pe plăți (când lipsește din fișă)
    for kind in ("СписаниеСРасчетногоСчета", "ПоступлениеНаРасчетныйСчет"):
        for d in ctx.ib.objects.get(f"Document.{kind}", []):
            if d.get("СчетКонтрагента") and d["_posted"]:
                paid_to[d["СчетКонтрагента"]] = paid_to.get(d["СчетКонтрагента"], 0) + 1
            if d.get("СчетОрганизации") and d.get("СчетБанк"):
                n = used.setdefault(d["СчетОрганизации"], {})
                n[d["СчетБанк"]] = n.get(d["СчетБанк"], 0) + 1
            other = ctx.bank_refs.get(d.get("СчетКонтрагента") or "")
            if other and other["_owner"] == org_guid and d.get("СчетУчетаРасчетовСКонтрагентом"):
                # transfer între conturile proprii: contul contabil al celuilalt cont (ex. cardul, fără plăți proprii)
                n = used.setdefault(other["_guid"], {})
                n[d["СчетУчетаРасчетовСКонтрагентом"]] = n.get(d["СчетУчетаРасчетовСКонтрагентом"], 0) + 1
    for b in ctx.bank_refs.values():
        iban = normalize_iban(b.get("НомерСчета") or "")
        if not iban:
            continue
        currency = (ctx.ib.names.get(b.get("ВалютаДенежныхСредств") or "", "MDL") or "MDL")[:3]
        bank = ctx.ib.names.get(b.get("Банк") or "")
        if b["_owner"] and b["_owner"] == org_guid:
            link = _link(ctx.db, ctx.org_id, "Catalog.БанковскиеСчета", b["_guid"])
            acc = ctx.db.get(BankAccount, link.local_id) if link else None
            if acc is None:
                acc = next((x for x in ctx.db.scalars(select(BankAccount).where(BankAccount.organization_id == ctx.org_id))
                            if crypto.decrypt(x.iban_enc) == iban), None)  # fmt: skip
            # contul contabil folosit cel mai des pe documentele de bancă ale contului; fișa contului (СчетУчета)
            # doar când documentele lipsesc: în 1C fișa poate arăta alt cont (ex. 244 al cardului atașat)
            most = max(used.get(b["_guid"], {"": 0}).items(), key=lambda x: x[1])[0]
            ledger = ctx.account(most or b.get("СчетУчета"))
            if acc is None:
                acc = BankAccount(organization_id=ctx.org_id, bank_name=bank, currency=currency, account_id=ledger)
                acc.iban = iban
                ctx.db.add(acc)
                ctx.db.flush()
                made += 1
            if most and ledger and acc.account_id in (None, ctx.account(b.get("СчетУчета"))):
                acc.account_id = ledger  # reimport: corectează contul luat din fișă, nu pe cel ales de contabil
            acc.account_id = acc.account_id or ledger
            if link is None:
                _remember(ctx.db, ctx.org_id, ctx.run, "Catalog.БанковскиеСчета", b["_guid"], "bank_accounts", acc.id)
            ctx.own_accounts[b["_guid"]] = acc.id
            continue
        cp = ctx.counterparty(b["_owner"])
        if cp and len(iban) <= 34 and not ctx.db.scalar(select(CounterpartyBankAccount.id).where(
                CounterpartyBankAccount.counterparty_id == cp, CounterpartyBankAccount.iban == iban)):  # fmt: skip
            ctx.db.add(CounterpartyBankAccount(organization_id=ctx.org_id, counterparty_id=cp, iban=iban, bank_name=bank, currency=currency))
            cp_made += 1
    ctx.db.flush()
    # contul pe care 1C a plătit cel mai des devine principal (Trezoreria: același cont pentru impozite și contribuții)
    best: dict[uuid.UUID, tuple[int, str]] = {}
    for g, n in paid_to.items():
        b = ctx.bank_refs.get(g)
        cp = ctx.counterparty(b["_owner"]) if b else None
        if cp and n > best.get(cp, (0, ""))[0]:
            best[cp] = (n, normalize_iban(b.get("НомерСчета") or ""))
    for cp, (_n, iban) in best.items():
        accounts = list(ctx.db.scalars(select(CounterpartyBankAccount).where(CounterpartyBankAccount.counterparty_id == cp)))
        if not any(a.is_main for a in accounts):
            for a in accounts:
                a.is_main = a.iban == iban
    ctx.db.flush()
    return {"created": made, "counterparty_accounts": cp_made}


def _kind_of(code: str, service: bool) -> LineKind:
    if service:
        return LineKind.service
    if code.startswith(("121", "122", "123", "124", "111", "112")):
        return LineKind.fixed_asset
    if code.startswith("213"):
        return LineKind.low_value_item
    if code.startswith("217"):
        return LineKind.goods
    if code.startswith(("211", "212", "214", "215", "216")):
        return LineKind.material
    return LineKind.service


def _invoices(ctx: _Ctx) -> dict:
    names = ctx.ib.names
    made = 0
    ctx.invoice_of = {}  # GUID-ul intrării 1C → factura ContaHub (pentru plăți)
    for d in ctx.ib.objects.get("Document.ПоступлениеТоваровУслуг", []):
        if ctx.existing("ПоступлениеТоваровУслуг", d, Invoice):
            continue
        doc = ctx.document("ПоступлениеТоваровУслуг", d, DocumentType.invoice, number=d.get("НомерВходящегоДокумента"),
                           counterparty=d.get("Контрагент"),
                           amount=d.get("СуммаДокумента"))  # fmt: skip
        inv = ctx.db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
        if inv is None:
            inv = Invoice(document_id=doc.id)
            ctx.db.add(inv)
            made += 1
        inv.lines.clear()
        ctx.db.flush()
        vat_included = d.get("СуммаВключаетНДС")
        pos = 0
        for part, service in (("Товары", False), ("Услуги", True), ("ОсновныеСредства", False)):
            for r in d["_parts"].get(part, []):
                acc_g = r.get("СчетЗатрат") if service else r.get("СчетУчета")
                code = ctx.acc_code.get(acc_g or "", "")
                amount = _money(r.get("Сумма")) + (Decimal(0) if vat_included else _money(r.get("СуммаНДС")))
                rate = names.get(r.get("СтавкаНДС") or "", r.get("СтавкаНДС") or "")
                item = r.get("Номенклатура")
                text = (r.get("Содержание") or names.get(item or "", "") or names.get(r.get("ОсновноеСредство") or "", "")
                        or part)  # fmt: skip
                line = next((ctx.refs.get(("budget_line", r.get(k))) for k in ("Субконто1", "Субконто2", "Субконто3")
                             if ctx.refs.get(("budget_line", r.get(k) or ""))), None)  # fmt: skip
                pos += 1
                inv.lines.append(InvoiceLine(
                    description=text[:500], quantity=r.get("Количество"), unit_price=r.get("Цена"),
                    vat_rate=Decimal(rate.replace("НДС", "").replace("%", "")) if rate and rate[-1:].isdigit() else None,
                    amount=amount, stock_item_id=ctx.refs.get(("item", item or "")) if not service else None,
                    fixed_asset_id=ctx.refs.get(("fixed_asset", r.get("ОсновноеСредство") or "")),
                    line_kind=LineKind.fixed_asset if part == "ОсновныеСредства" else _kind_of(code, service),
                    account_id=ctx.account(acc_g), budget_line_id=line, position=pos))  # fmt: skip
        ctx.db.flush()
        ctx.invoice_of[d["_guid"]] = inv.id
    return {"created": made, "total": len(ctx.ib.objects.get("Document.ПоступлениеТоваровУслуг", []))}


def _payments(ctx: _Ctx) -> dict:
    names = ctx.ib.names
    made = total = 0
    for kind, direction, ops in (("СписаниеСРасчетногоСчета", PaymentDirection.outgoing, OUT_OPS),
                                 ("ПоступлениеНаРасчетныйСчет", PaymentDirection.incoming, IN_OPS)):  # fmt: skip
        for d in ctx.ib.objects.get(f"Document.{kind}", []):
            total += 1
            if ctx.existing(kind, d, PaymentOrder):
                continue
            who = d.get("Контрагент")
            person = ctx.refs.get(("person", who or ""))
            doc = ctx.document(kind, d, DocumentType.payment_order, counterparty=who if not person else None,
                               amount=d.get("СуммаДокумента"))  # fmt: skip
            order = ctx.db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc.id))
            if order is None:
                order = PaymentOrder(document_id=doc.id, direction=direction)
                ctx.db.add(order)
                made += 1
            order.direction = direction
            if doc.currency != "MDL" and d.get("КурсНБМ"):
                order.exchange_rate = Decimal(d["КурсНБМ"])
            order.purpose = (d.get("НазначениеПлатежа") or d.get("Комментарий") or "")[:1000] or None
            order.bank_account_id = ctx.own_accounts.get(d.get("СчетОрганизации") or "") or order.bank_account_id
            other = ctx.bank_refs.get(d.get("СчетКонтрагента") or "")
            order.beneficiary_iban = normalize_iban(other.get("НомерСчета") or "") if other else order.beneficiary_iban
            order.beneficiary_name = names.get(who or "") or order.beneficiary_name
            order.operation = ops.get(d.get("ВидОперации") or "", "other")
            order.person_id = person
            order.bank_status = "executed" if d["_posted"] else "draft"
            order.account_id = ctx.account(d.get("СчетУчетаРасчетовСКонтрагентом"))
            if d.get("ВидОперации") == "ПеречислениеНалога":
                tax = (names.get(d.get("Налог") or "", "") or "").lower()
                order.tax_kind = next((k for w, k in TAX_WORDS if w in tax), None)
            line = ctx.refs.get(("budget_line", d.get("НКО_БюджетнаяЛиния") or ""))
            if line:
                from app.grants.models import BudgetLine

                order.nko_budget_line_id = line
                order.nko_grant_id = ctx.db.scalar(select(BudgetLine.grant_id).where(BudgetLine.id == line))
            deal = next((r.get("Сделка") for r in d["_parts"].get("РасшифровкаПлатежа", []) if r.get("Сделка")), None)
            order.invoice_id = ctx.invoice_of.get(deal or "") or order.invoice_id
            ctx.db.flush()
            if order.invoice_id and d["_posted"] and not d["_marked"]:
                from app.treasury.settlements import sync_order_settlement

                sync_order_settlement(ctx.db, ctx.org_id, doc, order, ctx.user_id)
    return {"created": made, "total": total}
