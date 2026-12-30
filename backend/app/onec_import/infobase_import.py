"""Importul bazei 1C citite direct din fișier (vezi `infobase.py`): conturile lipsă, contrapartidele, nomenclatorul,
persoanele, mijloacele fixe și TOATĂ istoria înregistrărilor — câte un document ContaHub pe fiecare document 1C, cu
rândurile 1C exact cum sunt (fără regulile de înregistrare ale ContaHub), deci balanța iese ca în 1C.
Repetarea nu dublează nimic: obiectele și documentele se regăsesc după GUID-ul 1C (`onec_id_map`). Fără commit."""

import uuid
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.bank.models import BankAccount
from app.catalogs.models import Account
from app.core import crypto
from app.core.enums import AccountKind, DocumentType, ImportStatus, SubcontoType
from app.documents.models import Document
from app.fixed_assets.models import FixedAsset
from app.grants.models import BudgetLine
from app.onec_import.infobase import Infobase, InfobaseError, turnovers
from app.onec_import.infobase_docs import import_documents
from app.onec_import.infobase_hr import import_hr
from app.onec_import.infobase_projects import import_projects
from app.onec_import.models import OnecIdMap, OnecImportRun
from app.onec_import.service import (
    CATALOG_COUNTERPARTY,
    OFFSET_ACCOUNT_CODE,
    CounterpartyRow,
    _import_counterparties,
    _offset_account,
)
from app.payroll.models import Person
from app.posting.engine import AnalyticsInput, LineInput, post_document
from app.posting.models import EntryLine
from app.stocks.models import StockItem

SOURCE = "onec-infobase"  # marca documentelor create de acest import (în `file_name`)
TYPES = {"item": ("Catalog.Номенклатура", "stock_items"), "fixed_asset": ("Catalog.ОсновныеСредства", "fixed_assets"),
         "person": ("Catalog.ФизическиеЛица", "persons")}  # fmt: skip
SUBCONTO = {"counterparty": SubcontoType.counterparty, "item": SubcontoType.item, "fixed_asset": SubcontoType.fixed_asset,
            "person": SubcontoType.person, "grant": SubcontoType.grant, "budget_line": SubcontoType.budget_line}  # fmt: skip
RO_TYPES = {"ПоступлениеТоваровУслуг": "intrări mărfuri și servicii", "СписаниеСРасчетногоСчета": "plăți din cont",
            "ПоступлениеНаРасчетныйСчет": "încasări în cont", "РасходныйКассовыйОрдер": "dispoziții de plată (casă)",
            "ПриходныйКассовыйОрдер": "dispoziții de încasare (casă)", "НачислениеЗарплаты": "calculul salariului",
            "НаправлениеНаВыплату": "plata salariului", "ПринятиеКУчетуОС": "punerea în funcțiune MF",
            "ПередачаМатериаловВЭксплуатацию": "darea în folosință", "ОперацияБух": "operațiuni manuale",
            "ОтчетОРозничныхПродажах": "rapoarte vânzări cu amănuntul", "РеализацияТоваровУслуг": "vânzări",
            "АвансовыйОтчет": "deconturi de avans", "ТребованиеНакладная": "consum de materiale",
            "ЗакрытиеМесяца": "închiderea lunii", "АмортизацияОС": "amortizare", "ВводНачальныхОстатков": "solduri inițiale"}  # fmt: skip
KINDS = {"active": AccountKind.active, "passive": AccountKind.passive, "active_passive": AccountKind.active_passive}




def _grant_policy(db: Session, org_id: uuid.UUID, ib: Infobase) -> str | None:
    """Politica granturilor după cum le ținea 1C, doar dacă organizația nu are încă politică: creanța pe 234 la
    semnare (НКО_НачислениеЦелевыхСредств: Dt 234 — Kt 537) și încasarea Dt 242 — Kt 234 = „la semnare”; încasarea
    direct pe 537 = „la încasare”. Fără politică tranșele din extras nu se pot înregistra."""
    from app.posting.models import AccountingPolicy

    if db.scalar(select(AccountingPolicy.id).where(AccountingPolicy.organization_id == org_id).limit(1)):
        return None
    receivable: dict[str, int] = defaultdict(int)
    on_receipt = 0
    first = None
    for e in ib.entries:
        if e.recorder_type == "НКО_НачислениеЦелевыхСредств" and (e.debit or "").startswith("234") and (e.credit or "").startswith(("537", "425")):
            receivable[e.debit] += 1
        elif e.recorder_type == "ПоступлениеНаРасчетныйСчет" and (e.debit or "").startswith("24") and (e.credit or "").startswith("537"):
            on_receipt += 1
        if e.period and (first is None or e.period < first):
            first = e.period
    if not receivable and not on_receipt:
        return None
    code = max(receivable, key=receivable.get) if receivable else None
    acc = db.scalar(select(Account).where(Account.organization_id == org_id, Account.code == code)) if code else None
    rule = "on_signing" if acc is not None and sum(receivable.values()) >= on_receipt else "on_receipt"
    when = first.date() if isinstance(first, datetime) else (first or datetime(2015, 1, 1).date())
    db.add(AccountingPolicy(organization_id=org_id, valid_from=when.replace(day=1), grant_recognition=rule,
                            grant_receivable_account_id=acc.id if rule == "on_signing" else None))  # fmt: skip
    db.flush()
    return rule

def _bank_sides(db: Session, ib: Infobase, own: dict[str, uuid.UUID]) -> dict[str, dict[tuple[str, str], uuid.UUID]]:
    """Contul bancar al rândurilor 1C pe 24x (în 1C fără subconto): documentul plății → (latura, cont) → contul bancar.
    Plata iese din contul organizației (Kt), încasarea intră în el (Dt), doar dacă contul rândului e contul contabil al
    acelui cont bancar; altfel rândul e al altui cont propriu cu acel cont contabil (cardul atașat, 244). La transferul
    între conturile proprii cealaltă latură e contul destinatar (СчетКонтрагента)."""
    ledger = {b.id: db.get(Account, b.account_id).code for b in db.scalars(select(BankAccount).where(BankAccount.id.in_(list(own.values()))))
              if b.account_id}  # fmt: skip
    by_code: dict[str, list[uuid.UUID]] = defaultdict(list)
    for bid, code in ledger.items():
        by_code[code].append(bid)

    def pick(guid: str | None, code: str) -> uuid.UUID | None:
        bid = own.get(guid or "")
        if bid and ledger.get(bid) == code:
            return bid
        return by_code[code][0] if len(by_code[code]) == 1 else None

    acc_code = {a["guid"]: a["code"] for a in ib.accounts if a.get("guid")}
    out: dict[str, dict[tuple[str, str], uuid.UUID]] = {}
    for kind, side in (("СписаниеСРасчетногоСчета", "K"), ("ПоступлениеНаРасчетныйСчет", "D")):
        for d in ib.objects.get(f"Document.{kind}", []):
            sides: dict[tuple[str, str], uuid.UUID] = {}
            code = acc_code.get(d.get("СчетБанк") or "")
            if code and (bid := pick(d.get("СчетОрганизации"), code)):
                sides[(side, code)] = bid
            other_code = acc_code.get(d.get("СчетУчетаРасчетовСКонтрагентом") or "")
            if d.get("СчетКонтрагента") in own and other_code and (bid := pick(d["СчетКонтрагента"], other_code)):
                sides[("D" if side == "K" else "K", other_code)] = bid
            if sides:
                out[d["_guid"]] = sides
    return out

def _foreign_entries(db: Session, org_id: uuid.UUID) -> int:
    """Înregistrările organizației care nu vin din acest import (atunci istoria 1C s-ar adăuga peste ele)."""
    return db.scalar(select(func.count()).select_from(EntryLine).join(Document, Document.id == EntryLine.document_id)
                     .where(EntryLine.organization_id == org_id, func.coalesce(Document.file_name, "") != SOURCE)) or 0  # fmt: skip


def _enable_features(db: Session, org_id: uuid.UUID, ib: Infobase) -> list[str]:
    """Ce s-a adus din 1C trebuie să se vadă: se pornesc „Salarii”, „Granturi”, „Mijloace fixe” de la prima lor dată."""
    from app.features.models import OrganizationFeature
    from app.payroll.models import Contract, Person

    first = min((e.period for e in ib.entries), default=None)
    starts = {
        "payroll": db.scalar(select(func.min(Contract.start_date)).join(Person, Person.id == Contract.person_id)
                             .where(Person.organization_id == org_id)),
        "ngo_grants": first if ib.objects.get("Reference.НКО_Проекты") else None,
        "fixed_assets": first if ib.catalogs.get("fixed_asset") else None,
    }  # fmt: skip
    out = []
    for code, start in starts.items():
        rows = db.scalars(select(OrganizationFeature).where(OrganizationFeature.organization_id == org_id,
                                                            OrganizationFeature.feature_code == code)).all()  # fmt: skip
        if start is None or any(r.enabled_to is None for r in rows):
            continue
        last_end = max((r.enabled_to for r in rows), default=None)
        if last_end and last_end >= start:
            continue  # oprită de utilizator după o perioadă: nu se repornește singură
        db.add(OrganizationFeature(organization_id=org_id, feature_code=code, enabled_from=start.replace(day=1)))
        out.append(code)
    db.flush()
    return out


def _imported_before(db: Session, org_id: uuid.UUID) -> bool:
    """Istoria din 1C e deja adusă: repetarea importului o completează (nu dublează), chiar dacă între timp s-a lucrat."""
    return bool(db.scalar(select(OnecIdMap.id).where(OnecIdMap.organization_id == org_id,
                                                     OnecIdMap.onec_type.like("Document.%")).limit(1)))  # fmt: skip


def preview(db: Session, org_id: uuid.UUID, ib: Infobase) -> dict:
    existing = {a.code for a in db.scalars(select(Account).where(Account.organization_id == org_id))}
    periods = [e.period for e in ib.entries]
    t = turnovers(ib)
    no_idnp = [p["name"] for p in ib.catalogs.get("person", []) if len(p.get("idno", "")) != 13]
    foreign = 0 if _imported_before(db, org_id) else _foreign_entries(db, org_id)
    one_dt = sum((e.amount for e in ib.entries if e.debit and not e.credit), Decimal(0))
    one_kt = sum((e.amount for e in ib.entries if e.credit and not e.debit), Decimal(0))
    return {
        "organizations": [o["name"] for o in ib.organizations],
        "accounts": {"total": len(ib.accounts), "new": sum(a["code"] not in existing for a in ib.accounts)},
        "counterparties": len(ib.catalogs.get("counterparty", [])), "items": len(ib.catalogs.get("item", [])),
        "fixed_assets": len(ib.catalogs.get("fixed_asset", [])), "persons": len(ib.catalogs.get("person", [])),
        "persons_without_idnp": len(no_idnp),
        "documents": len(ib.documents), "entries": len(ib.entries),
        "period": [min(periods).isoformat(), max(periods).isoformat()] if periods else None,
        "debit": str(sum((v[0] for v in t.values()), Decimal(0)) - one_dt), "credit": str(sum((v[1] for v in t.values()), Decimal(0)) - one_kt),
        # conturile extrabilanțiere (МЦ.02, X01…) au înregistrări pe o singură parte: separat, ca Dt = Kt să se vadă
        "off_balance": str(one_dt + one_kt),
        "by_type": sorted(((RO_TYPES.get(k, k), v) for k, v in _count(d["type"] for d in ib.documents.values()).items()), key=lambda x: -x[1])[:20],
        "foreign_entries": foreign,
        "employees": len([e for e in ib.objects.get("Reference.Сотрудники", []) if not e["_folder"]]),
        "payroll_months": len({d["МесяцНачисления"] for d in ib.objects.get("Document.НаправлениеНаВыплату", [])
                               if d["_posted"] and not d["_marked"] and d.get("МесяцНачисления")}),
        "projects": len(ib.objects.get("Reference.НКО_Проекты", [])),
        "ok": foreign == 0 and len(ib.organizations) <= 1 and bool(ib.entries),
    }  # fmt: skip


def _count(values) -> dict:
    out: dict = defaultdict(int)
    for v in values:
        out[v] += 1
    return dict(out)


def _link(db: Session, org_id: uuid.UUID, onec_type: str, g: str) -> OnecIdMap | None:
    return db.scalar(select(OnecIdMap).where(OnecIdMap.organization_id == org_id, OnecIdMap.onec_type == onec_type,
                                             OnecIdMap.onec_guid == uuid.UUID(g)))  # fmt: skip


def _remember(db: Session, org_id: uuid.UUID, run: OnecImportRun, onec_type: str, g: str, table: str, local_id: uuid.UUID) -> None:
    db.add(OnecIdMap(organization_id=org_id, onec_type=onec_type, onec_guid=uuid.UUID(g), local_table=table, local_id=local_id,
                     import_run_id=run.id))  # fmt: skip


def _from_statement(db: Session, doc_id: uuid.UUID) -> bool:
    """Documentul a fost legat de un rând din extras și înregistrat de acolo (după importul 1C)."""
    from app.bank.models import BankTransaction

    return db.scalar(select(BankTransaction.id).where(BankTransaction.document_id == doc_id).limit(1)) is not None and bool(
        db.scalar(select(EntryLine.id).where(EntryLine.document_id == doc_id).limit(1)))


def run_import(db: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID, ib: Infobase) -> OnecImportRun:
    org_id = organization_id
    if len(ib.organizations) > 1:
        raise InfobaseError("Baza 1C are mai multe organizații: importul pe organizații separate nu e încă disponibil")
    if not _imported_before(db, org_id) and _foreign_entries(db, org_id):  # repetarea importului completează, nu dublează
        raise InfobaseError("Organizația are deja înregistrări făcute în ContaHub: istoria din 1C se importă într-o "
                            "organizație nouă, fără înregistrări (altfel soldurile s-ar dubla)")  # fmt: skip
    run = OnecImportRun(organization_id=org_id, source="1cd", status=ImportStatus.running, started_by=user_id,
                        started_at=datetime.now())  # fmt: skip
    db.add(run)
    db.flush()
    stats: dict = {}

    # conturile: doar cele lipsă (denumirile ContaHub rămân)
    accounts = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org_id))}
    created = 0
    for a in ib.accounts:
        if a["code"] and a["code"] not in accounts and a["code"] != OFFSET_ACCOUNT_CODE:
            accounts[a["code"]] = Account(organization_id=org_id, code=a["code"], name=a["name"][:250], account_kind=KINDS[a["kind"]],
                                          is_currency=a["currency"])  # fmt: skip
            db.add(accounts[a["code"]])
            created += 1
    db.flush()
    offset = _offset_account(db, org_id, accounts)
    stats["accounts"] = {"created": created}

    # cataloagele folosite ca subconto
    refs: dict[tuple[str, str], uuid.UUID] = {}
    cps = [CounterpartyRow(uuid.UUID(c["guid"]), c["name"] or c["code"] or "?", c.get("idno") if len(c.get("idno", "")) == 13 else None, None, None)
           for c in ib.catalogs.get("counterparty", [])]  # fmt: skip
    stats["counterparties"] = _import_counterparties(db, org_id, run, cps)
    for c in cps:
        link = _link(db, org_id, CATALOG_COUNTERPARTY, str(c.guid))
        if link:
            refs[("counterparty", str(c.guid))] = link.local_id
    stats.update(_catalogs(db, org_id, run, ib, refs, accounts))
    stats.update(import_projects(db, org_id, run, ib, refs))  # proiectele ONG → granturi și linii de buget

    # conturile bancare proprii înaintea înregistrărilor: în 1C rândurile pe 242/244 n-au subconto „cont bancar”,
    # contul e în documentul de bancă (СчетОрганизации); fără el extrasul nu se poate compara pe fiecare cont
    from app.onec_import.infobase_docs import _bank_accounts, _Ctx

    bank_ctx = _Ctx(db, org_id, run, ib, refs, user_id)
    _bank_accounts(bank_ctx)
    bank_lines = _bank_sides(db, ib, bank_ctx.own_accounts)
    stats["policy"] = _grant_policy(db, org_id, ib)
    # istoria: câte un document pe fiecare document 1C, cu rândurile lui exact
    by_doc: dict[str, list] = defaultdict(list)
    for e in ib.entries:
        by_doc[e.recorder].append(e)
    done = skipped = kept = lines_total = zero_lines = lost_subconto = currency_lines = 0
    for g, entries in by_doc.items():
        info = ib.documents.get(g, {"type": entries[0].recorder_type, "number": "", "date": entries[0].period})
        onec_type = f"Document.{info['type']}"
        existing = _link(db, org_id, onec_type, g)
        lines = []
        for e in sorted(entries, key=lambda x: x.line):
            dt_acc = accounts.get(e.debit) if e.debit else offset
            ct_acc = accounts.get(e.credit) if e.credit else offset
            if dt_acc is None or ct_acc is None:
                raise InfobaseError(f"Contul {e.debit if dt_acc is None else e.credit} din înregistrări lipsește din planul de conturi 1C")
            analytics = [AnalyticsInput(side, SUBCONTO[kind], refs[(kind, ref)])
                         for side, subs in (("D", e.sub_dt), ("K", e.sub_ct)) for kind, ref in subs if (kind, ref) in refs]  # fmt: skip
            lost_subconto += sum((k, ref) not in refs for subs in (e.sub_dt, e.sub_ct) for k, ref in subs)
            if g in bank_lines:
                for side, code in (("D", e.debit), ("K", e.credit)):
                    bank = bank_lines[g].get((side, code))
                    if bank and not any(a.side == side and a.subconto_type == SubcontoType.bank_account for a in analytics):
                        analytics.append(AnalyticsInput(side, SubcontoType.bank_account, bank))
            currency_lines += bool(e.currency_dt or e.currency_ct)
            if e.amount == 0:  # rândurile doar cu cantitate (sumă 0) nu au efect în balanță; negativ = storno în roșu
                zero_lines += 1
                continue
            text_ = e.content or info.get("purpose") or info.get("comment") or RO_TYPES.get(info["type"], info["type"])
            if info.get("incoming_number") and info["incoming_number"] not in text_:
                text_ = f"{text_} (doc. {info['incoming_number']})"
            proj = [a for a in analytics if a.subconto_type in (SubcontoType.grant, SubcontoType.budget_line)]
            line_ref = next((a.ref_id for a in proj if a.subconto_type == SubcontoType.budget_line), None)
            grant_ref = next((a.ref_id for a in proj if a.subconto_type == SubcontoType.grant), None)
            if line_ref and not grant_ref:
                grant_ref = db.scalar(select(BudgetLine.grant_id).where(BudgetLine.id == line_ref))
            lines.append(LineInput(debit_account_id=dt_acc.id, credit_account_id=ct_acc.id, amount=e.amount, entry_date=e.period,
                                   quantity=e.quantity_dt or e.quantity_ct, description=text_[:500], grant_id=grant_ref,
                                   budget_line_id=line_ref, analytics=analytics))  # fmt: skip
        if not lines:
            continue
        if existing:  # importat deja: se reînregistrează cu analitica completă (proiect, linie de buget), aceleași sume
            doc = db.get(Document, existing.local_id)
            if doc is not None and _from_statement(db, doc.id):
                kept += 1  # înregistrat din extrasul bancar (sumă corectată, grant, cont): extrasul rămâne sursa
            elif doc is not None and not doc.deletion_mark:
                post_document(db, organization_id=org_id, document_id=doc.id, lines=lines, user_id=user_id,
                              rule_refs=[f"import 1C: {info['type']}"], allow_storno=True)  # fmt: skip
            skipped += 1
            continue
        doc = Document(organization_id=org_id, type=DocumentType.other, doc_number=(info["number"] or "1C")[:60],
                       doc_date=info["date"] or entries[0].period, file_name=SOURCE, uploaded_by=user_id,
                       counterparty_id=refs.get(("counterparty", info.get("counterparty", ""))),
                       total_amount=info.get("amount") or sum((ln.amount for ln in lines), Decimal(0)))  # fmt: skip
        db.add(doc)
        db.flush()
        post_document(db, organization_id=org_id, document_id=doc.id, lines=lines, user_id=user_id,
                      rule_refs=[f"import 1C: {info['type']}"], allow_storno=True)  # fmt: skip
        _remember(db, org_id, run, onec_type, g, "documents", doc.id)
        done += 1
        lines_total += len(lines)
    stats["documents"] = {"created": done, "skipped": skipped, "lines": lines_total, "zero_amount_lines": zero_lines,
                          "kept_from_statement": kept}  # fmt: skip
    stats["subconto_not_linked"] = lost_subconto  # obiecte negăsite în cataloage (ex. persoana fără IDNP)
    stats["currency_lines"] = currency_lines  # suma în valută din 1C nu se păstrează, doar suma în lei
    stats["persons_without_idnp"] = [p["name"] for p in ib.catalogs.get("person", []) if len(p.get("idno", "")) != 13]
    # personalul și salariile ca obiecte ContaHub (contracte, scutiri, lunile de salarii cu cifrele din 1C)
    stats["hr"] = import_hr(db, org_id, run, ib, refs)
    stats["features"] = _enable_features(db, org_id, ib)
    # documentele: conturi bancare, facturi de cumpărare cu rânduri, plăți și încasări (ordine de plată)
    stats["docs"] = import_documents(db, org_id, run, ib, refs, user_id)
    run.stats = stats
    run.status = ImportStatus.done
    run.finished_at = datetime.now()
    write_audit(db, action="import_1c_infobase", entity="onec_import_runs", entity_id=run.id, organization_id=org_id,
                user_id=user_id, new_values={k: v for k, v in stats.items() if k not in ("persons_without_idnp", "hr", "docs")})  # fmt: skip
    db.flush()
    return run


def _catalogs(db: Session, org_id: uuid.UUID, run: OnecImportRun, ib: Infobase, refs: dict, accounts: dict) -> dict:
    stats = {}
    # valoarea de intrare a mijloacelor fixe: rulajul Dt − Kt pe 123 cu subconto pe obiect
    cost: dict[str, Decimal] = defaultdict(Decimal)
    for e in ib.entries:
        for side, acc, subs in ((1, e.debit, e.sub_dt), (-1, e.credit, e.sub_ct)):
            if acc and acc.startswith("123"):
                for kind, ref in subs:
                    if kind == "fixed_asset":
                        cost[ref] += side * e.amount
    for kind, (onec_type, table) in TYPES.items():
        created = 0
        for c in ib.catalogs.get(kind, []):
            link = _link(db, org_id, onec_type, c["guid"])
            if link and kind == "person":
                # importurile vechi au dublat persoanele care în 1C apar de două ori: se unesc la reimport
                mine = db.get(Person, link.local_id)
                same = _same_person(db, org_id, c["name"] or c["code"] or "?",
                                    c.get("idno", "") if len(c.get("idno", "")) == 13 else "", exclude=link.local_id)  # fmt: skip
                if mine is not None and same is not None:
                    # se păstrează fișa cu IDNP (cea completată), cealaltă se unește în ea
                    keep, drop = (mine, same) if crypto.decrypt(mine.idnp_enc) and not crypto.decrypt(same.idnp_enc) else (same, mine)
                    keep_id, drop_id = keep.id, drop.id
                    if _merge_person(db, drop=drop_id, keep=keep_id):
                        link.local_id = keep_id
            if link:
                refs[(kind, c["guid"])] = link.local_id
                if kind == "person" and c.get("cpas"):  # CPAS adus din 1C doar unde fișa nu-l are
                    p = db.get(Person, link.local_id)
                    if p is not None and not p.cpas:
                        p.cpas = c["cpas"][:20]
                continue
            name = c["name"] or c["code"] or "?"
            if kind == "item":
                obj = StockItem(organization_id=org_id, code=(c["code"] or name)[:40], name=name, unit="buc", item_kind="material")
            elif kind == "fixed_asset":
                obj = FixedAsset(organization_id=org_id, inventory_no=(c["code"] or name)[:40], name=name,
                                 initial_cost=max(cost.get(c["guid"], Decimal(0)), Decimal(0)), status="in_use",
                                 account_id=accounts["123"].id if "123" in accounts else None,
                                 depreciation_account_id=accounts["124"].id if "124" in accounts else None)  # fmt: skip
            else:
                idnp = c.get("idno", "") if len(c.get("idno", "")) == 13 else ""  # fără IDNP valabil: se completează în fișa persoanei
                # în 1C aceeași persoană apare uneori de două ori (același IDNP sau același nume, una fără IDNP):
                # se leagă de persoana existentă, nu se dublează
                same = _same_person(db, org_id, name, idnp)
                if same is not None:
                    if idnp and not crypto.decrypt(same.idnp_enc):  # fișa cu IDNP e cea bună: îi ia și numele
                        same.idnp_enc, same.full_name = crypto.encrypt(idnp), name
                    if c.get("cpas") and not same.cpas:
                        same.cpas = c["cpas"][:20]
                    _remember(db, org_id, run, onec_type, c["guid"], table, same.id)
                    refs[(kind, c["guid"])] = same.id
                    continue
                obj = Person(organization_id=org_id, full_name=name, idnp_enc=crypto.encrypt(idnp), birth_date=c.get("birth_date"),
                             cpas=(c.get("cpas") or "")[:20] or None)
            db.add(obj)
            db.flush()
            _remember(db, org_id, run, onec_type, c["guid"], table, obj.id)
            refs[(kind, c["guid"])] = obj.id
            created += 1
        stats[{"item": "items", "fixed_asset": "fixed_assets", "person": "persons"}[kind]] = {"created": created}
    db.flush()
    return stats


def _norm_name(s: str) -> str:
    import unicodedata

    return " ".join("".join(ch for ch in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(ch) != "Mn").split())


def _same_person(db: Session, org_id: uuid.UUID, name: str, idnp: str, exclude: uuid.UUID | None = None) -> Person | None:
    """Persoana deja existentă în firmă: după IDNP; altfel după nume, când una dintre ele nu are IDNP."""
    key = _norm_name(name)
    by_name = None
    for p in db.scalars(select(Person).where(Person.organization_id == org_id, Person.id != exclude) if exclude
                        else select(Person).where(Person.organization_id == org_id)):  # fmt: skip
        try:
            other = crypto.decrypt(p.idnp_enc) or ""
        except Exception:  # noqa: BLE001
            other = ""
        if idnp and other == idnp:
            return p
        if by_name is None and _norm_name(p.full_name) == key and (not idnp or not other):
            by_name = p
    return by_name


def _merge_person(db: Session, drop: uuid.UUID, keep: uuid.UUID) -> bool:
    """Mută tot ce ține de persoana dublată pe cea păstrată (toate coloanele cu cheie spre persons.id) și o șterge.
    Dacă vreo mutare se lovește de o regulă de unicitate, nu se schimbă nimic."""
    from sqlalchemy import text as sql

    from app.core.db import Base

    if drop == keep:
        return False
    refs = [(t.name, col.name) for t in Base.metadata.sorted_tables for col in t.columns
            for fk in col.foreign_keys if fk.column.table.name == "persons" and fk.column.name == "id"]  # fmt: skip
    sp = db.begin_nested()
    try:
        for table, col in refs:
            db.execute(sql(f'UPDATE "{table}" SET "{col}" = :keep WHERE "{col}" = :drop'), {"keep": keep, "drop": drop})
        db.execute(sql("UPDATE onec_id_map SET local_id = :keep WHERE local_table = 'persons' AND local_id = :drop"),
                   {"keep": keep, "drop": drop})  # fmt: skip
        db.execute(sql("DELETE FROM persons WHERE id = :drop"), {"drop": drop})
        sp.commit()
        db.expire_all()
        return True
    except Exception:  # noqa: BLE001 — conflict de unicitate: persoanele rămân cum erau
        sp.rollback()
        return False
