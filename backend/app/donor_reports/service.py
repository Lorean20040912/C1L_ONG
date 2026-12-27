"""Raportul către finanțator: plățile din perioadă repartizate pe liniile de buget (metoda de casă).

Sursele unui rând, în ordine:
1. ordinul de plată cu rânduri de salariu / impozite (`payroll_entry_id`) → linia din finanțarea contractului;
2. ordinul cu linia de buget aleasă (`nko_budget_line_id`);
3. ordinul care stinge facturi (`invoice_settlements` sau `invoice_id`) → liniile facturii, proporțional;
4. înregistrările ordinului care poartă linia de buget;
5. ordinul legat de grant fără linie → rând fără linie (roșu, se alege linia);
6. alte documente plătite direct din bancă/casă (Kt 24x) cu linia de buget — comisioane, plăți fără ordin.

Cursul: tranșele primite se consumă în ordine (FIFO); plata de la granița a două tranșe se împarte.
Regenerarea păstrează ce a schimbat contabilul (`edited`, `excluded`, rândurile adăugate de mână).
"""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.bank.models import BankAccount
from app.catalogs.models import Account, Counterparty
from app.core.enums import PaymentDirection
from app.documents.models import Document, Invoice, InvoiceLine, PaymentOrder
from app.donor_reports.models import DonorReport, DonorReportFile, DonorReportRow
from app.fix6.models import ScannedFile
from app.grants.models import BudgetLine, Grant, GrantTranche
from app.payroll.models import Contract, PayrollEntry, PayrollPeriod, Person
from app.posting.models import EntryLine
from app.storage.models import StoredFile
from app.treasury.models import InvoiceSettlement

ZERO = Decimal(0)
CENT = Decimal("0.01")
MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie",
          "noiembrie", "decembrie"]  # fmt: skip
TAX_KEY = {"income_tax": "income_tax", "cnas": "cnas", "cnam": "cnam"}
TAX_TEXT = {"income_tax": "Impozit pe venit", "cnas": "Contribuții de asigurări sociale de stat (CNAS)",
            "cnam": "Prima de asigurare obligatorie de asistență medicală (CNAM)"}  # fmt: skip
# seria și numărul unei facturi (ex. „ABC 1234567”): după ele se văd documentele puse la două plăți
INVOICE_NO = re.compile(r"\b[A-Z]{2,4} ?\d{5,}\b")
EDITABLE = ("budget_line_id", "pay_date", "pay_doc", "docs_text", "payee", "description", "amount_mdl", "rate")


def q2(v) -> Decimal:
    return Decimal(v or 0).quantize(CENT, ROUND_HALF_UP)


@dataclass
class Alloc:
    key: str
    budget_line_id: uuid.UUID | None
    amount: Decimal
    pay_date: date | None
    pay_doc: str | None
    payee: str | None
    description: str | None
    docs_text: str | None
    kind: str
    source_document_id: uuid.UUID | None
    doc_ids: list[str] = field(default_factory=list)
    flags: list[dict] = field(default_factory=list)


def _d(d: date | None) -> str:
    return f"{d:%d.%m.%Y}" if d else ""


def grant_lines(db: Session, grant_id: uuid.UUID) -> dict[uuid.UUID, BudgetLine]:
    return {ln.id: ln for ln in db.scalars(select(BudgetLine).where(BudgetLine.grant_id == grant_id))}


def _has_original(db: Session, doc_id: uuid.UUID) -> bool:
    doc = db.get(Document, doc_id)
    if doc is None:
        return False
    if doc.file_name or db.get(ScannedFile, doc_id) is not None:
        return True
    return db.scalar(select(StoredFile.id).where(StoredFile.document_id == doc_id)) is not None


def _po_allocs(db: Session, grant: Grant, lines: dict, po: PaymentOrder, doc: Document) -> list[Alloc]:
    base = dict(pay_date=doc.doc_date, pay_doc=doc.doc_number, source_document_id=doc.id)
    payee = po.beneficiary_name or (db.get(Counterparty, doc.counterparty_id).name if doc.counterparty_id else None)
    out: list[Alloc] = []
    pol = list(po.lines)
    payroll = [ln for ln in pol if ln.payroll_entry_id]
    if payroll:
        kind = po.tax_kind if po.tax_kind in TAX_KEY else "salary"
        for i, ln in enumerate(payroll):
            entry = db.get(PayrollEntry, ln.payroll_entry_id)
            if entry is None:
                continue
            period = db.get(PayrollPeriod, entry.period_id)
            contract = db.get(Contract, entry.contract_id)
            person = db.get(Person, contract.person_id) if contract else None
            month = f"{MONTHS[period.month - 1]} {period.year}" if period else ""
            mm = f"{period.month:02d}.{period.year}" if period else ""
            key_amount = TAX_KEY.get(kind, "net")
            parts = (entry.calc_details or {}).get("funding") or []
            total_key = sum((Decimal(p.get(key_amount) or 0) for p in parts), ZERO)
            mine = [p for p in parts if p.get("grant_id") == str(grant.id)]
            shares: list[tuple[uuid.UUID | None, Decimal, bool]] = []
            if mine and total_key > 0:
                for p in mine:
                    lid = uuid.UUID(p["budget_line_id"]) if p.get("budget_line_id") else None
                    shares.append((lid, q2(ln.amount * Decimal(p.get(key_amount) or 0) / total_key), len(parts) > 1))
            elif entry.budget_line_id in lines:
                shares.append((entry.budget_line_id, q2(ln.amount), False))
            elif ln.grant_id == grant.id:
                shares.append((None, q2(ln.amount), False))
            cim = f"Contract individual de muncă nr. {contract.number or '—'} din {_d(contract.start_date)}" if contract else ""
            border = f"Borderou de calcul {mm}"
            for j, (lid, amount, partial) in enumerate(shares):
                if amount == 0:
                    continue
                flags = [{"field": "amount_mdl", "msg": "Doar partea finanțată din proiect (implicare parțială) — verificați"}] if partial else []
                if kind == "salary":
                    desc = f"Salariu {person.full_name if person else ''}, {month}".strip()
                    docs = f"{cim}; {border}" if cim else border
                    who = person.full_name if person else payee
                else:
                    desc = f"{TAX_TEXT[kind]} luna {mm} — {person.full_name if person else ''}".strip(" —")
                    docs, who = border, payee
                out.append(Alloc(key=f"po:{doc.id}:{ln.id}:{j}", budget_line_id=lid, amount=amount, payee=who,
                                 description=desc, docs_text=docs, kind=kind, doc_ids=[str(doc.id)], flags=flags, **base))  # fmt: skip
        return out
    if po.nko_budget_line_id in lines:
        return [Alloc(key=f"po:{doc.id}", budget_line_id=po.nko_budget_line_id, amount=q2(doc.total_amount), payee=payee,
                      description=po.purpose, docs_text=None, kind="payment", doc_ids=[str(doc.id)], **base)]  # fmt: skip
    sett = [(s.invoice_document_id, s.amount) for s in db.scalars(select(InvoiceSettlement).where(InvoiceSettlement.payment_document_id == doc.id))]
    if not sett and po.invoice_id:
        inv = db.get(Invoice, po.invoice_id)
        if inv:
            sett = [(inv.document_id, doc.total_amount)]
    for inv_doc_id, paid in sett:
        inv = db.scalar(select(Invoice).where(Invoice.document_id == inv_doc_id))
        idoc = db.get(Document, inv_doc_id)
        if inv is None or idoc is None:
            continue
        ilines = list(db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == inv.id)))
        tot = sum((x.amount for x in ilines), ZERO)
        by_line: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
        names: dict[uuid.UUID, list[str]] = defaultdict(list)
        for x in ilines:
            if x.budget_line_id in lines:
                by_line[x.budget_line_id] += x.amount
                names[x.budget_line_id].append(x.description)
        if not by_line or tot <= 0:
            continue
        number = " ".join(x for x in (inv.series, idoc.doc_number) if x) if inv.series and not (idoc.doc_number or "").startswith(inv.series) else idoc.doc_number
        for lid, amt in by_line.items():
            share = q2(Decimal(paid) * amt / tot)
            desc = "; ".join(dict.fromkeys(names[lid]))[:300]
            out.append(Alloc(key=f"po:{doc.id}:inv:{inv_doc_id}:{lid}", budget_line_id=lid, amount=share, payee=payee,
                             description=desc or po.purpose, docs_text=f"Factura nr. {number} din {_d(idoc.doc_date)}",
                             kind="invoice", doc_ids=[str(inv_doc_id), str(doc.id)], **base))  # fmt: skip
    if out:
        return out
    ent = db.execute(
        select(EntryLine.budget_line_id, EntryLine.amount).where(EntryLine.document_id == doc.id, EntryLine.budget_line_id.in_(list(lines)))
    ).all()
    if ent:
        agg: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
        for lid, amt in ent:
            agg[lid] += amt
        return [Alloc(key=f"po:{doc.id}:e:{lid}", budget_line_id=lid, amount=q2(a), payee=payee, description=po.purpose,
                      docs_text=None, kind="payment", doc_ids=[str(doc.id)], **base) for lid, a in agg.items()]  # fmt: skip
    linked = po.nko_grant_id == grant.id or any(ln.grant_id == grant.id for ln in pol)
    if not linked and po.bank_account_id:
        linked = db.scalar(select(BankAccount.grant_id).where(BankAccount.id == po.bank_account_id)) == grant.id
    if linked:
        return [Alloc(key=f"po:{doc.id}", budget_line_id=None, amount=q2(doc.total_amount), payee=payee, description=po.purpose,
                      docs_text=None, kind="payment", doc_ids=[str(doc.id)],
                      flags=[{"field": "budget_line_id", "msg": "Plata e din grant, dar nu știu pe ce linie — alegeți linia"}], **base)]  # fmt: skip
    return []


def collect(db: Session, org: uuid.UUID, grant: Grant, start: date, end: date) -> list[Alloc]:
    lines = grant_lines(db, grant.id)
    out: list[Alloc] = []
    seen_docs: set[uuid.UUID] = set()
    q = (select(PaymentOrder, Document).join(Document, Document.id == PaymentOrder.document_id)
         .where(Document.organization_id == org, Document.doc_date >= start, Document.doc_date <= end,
                PaymentOrder.direction == PaymentDirection.outgoing, Document.deletion_mark.is_not(True))
         .order_by(Document.doc_date, Document.doc_number))  # fmt: skip
    for po, doc in db.execute(q).all():
        got = _po_allocs(db, grant, lines, po, doc)
        if got:
            seen_docs.add(doc.id)
            out += got
    cash = select(Account.id).where(Account.organization_id == org, or_(Account.code.like("24%"), Account.code.like("23%")))
    q2_ = (select(EntryLine, Document).join(Document, Document.id == EntryLine.document_id)
           .where(EntryLine.organization_id == org, EntryLine.budget_line_id.in_(list(lines)),
                  EntryLine.entry_date >= start, EntryLine.entry_date <= end, EntryLine.credit_account_id.in_(cash),
                  Document.deletion_mark.is_not(True))
           .order_by(EntryLine.entry_date))  # fmt: skip
    for el, doc in db.execute(q2_).all():
        if doc.id in seen_docs:
            continue
        cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
        out.append(Alloc(key=f"el:{el.id}", budget_line_id=el.budget_line_id, amount=q2(el.amount), pay_date=el.entry_date,
                         pay_doc=doc.doc_number, payee=cp.name if cp else None, description=el.description,
                         docs_text=None, kind="payment", source_document_id=doc.id, doc_ids=[str(doc.id)]))  # fmt: skip
    for a in out:
        if a.pay_date and not (start <= a.pay_date <= end):
            a.flags.append({"field": "pay_date", "msg": "Data plății e în afara perioadei raportului"})
        if a.doc_ids and not all(_has_original(db, uuid.UUID(x)) for x in a.doc_ids):
            a.flags.append({"field": "docs_text", "msg": "Lipsește scanul unui document confirmativ"})
        ln = lines.get(a.budget_line_id) if a.budget_line_id else None
        if ln is not None and db.scalar(select(BudgetLine.id).where(BudgetLine.parent_id == ln.id).limit(1)):
            a.flags.append({"field": "budget_line_id", "msg": "E pe o categorie, nu pe o linie concretă"})
    return out


# ───────────── cursul tranșelor (FIFO) ─────────────

def tranches(db: Session, grant: Grant) -> list[dict]:
    """Tranșele primite (sau planificate) cu cursul și suma în lei."""
    out = []
    used = dict(db.execute(
        select(DonorReportRow.tranche_no, func.sum(DonorReportRow.amount_mdl))
        .join(DonorReport, DonorReport.id == DonorReportRow.report_id)
        .where(DonorReport.grant_id == grant.id, DonorReportRow.excluded.is_not(True), DonorReportRow.tranche_no.is_not(None))
        .group_by(DonorReportRow.tranche_no)).all())  # fmt: skip — cât s-a raportat din fiecare tranșă (toate rapoartele)
    for t in db.scalars(select(GrantTranche).where(GrantTranche.grant_id == grant.id).order_by(GrantTranche.number)):
        rate = t.exchange_rate
        mdl = t.amount_mdl
        if (grant.currency or "MDL").upper() == "MDL":
            rate, mdl = Decimal(1), mdl or t.amount
        if rate is None and mdl and t.amount:
            rate = (Decimal(mdl) / Decimal(t.amount)).quantize(Decimal("0.0001"))
        if mdl is None and rate and t.amount:
            mdl = q2(Decimal(t.amount) * rate)
        if mdl is None and t.received_document_id:
            d = db.get(Document, t.received_document_id)
            if d and d.total_amount and (d.currency or "MDL") == "MDL":
                mdl = q2(d.total_amount)
                rate = (mdl / Decimal(t.amount)).quantize(Decimal("0.0001")) if t.amount else None
        # de unde e cursul: lei (proiect în lei) · extras (din încasarea legată) · scris (de contabil) · None (lipsește)
        source = ("lei" if (grant.currency or "MDL").upper() == "MDL" else "extras" if t.received_document_id
                  else "scris" if rate is not None else None)  # fmt: skip
        u = used.get(t.number, ZERO)
        out.append({"id": str(t.id), "number": t.number, "amount": str(t.amount), "currency": t.currency, "status": t.status,
                    "date": t.planned_date.isoformat() if t.planned_date else None,
                    "rate": str(rate) if rate is not None else None, "amount_mdl": str(mdl) if mdl is not None else None,
                    "source": source, "document_id": str(t.received_document_id) if t.received_document_id else None,
                    "used_mdl": str(q2(u)), "left_mdl": str(q2(Decimal(mdl) - u)) if mdl is not None else None})  # fmt: skip
    return out


def assign_rates(rows: list[DonorReportRow], tr: list[dict], spent_before: Decimal, currency: str) -> list[DonorReportRow]:
    """Rândurile (în ordinea plăților) primesc tranșa și cursul; rândul de la granița a două tranșe se împarte în două."""
    if (currency or "MDL").upper() == "MDL":
        for r in rows:
            r.rate, r.tranche_no = Decimal(1), r.tranche_no or (tr[0]["number"] if tr else None)
        return rows
    caps = [(t["number"], Decimal(t["amount_mdl"]), Decimal(t["rate"])) for t in tr if t["amount_mdl"] and t["rate"]]
    rate_of_t = {t["number"]: Decimal(t["rate"]) for t in tr if t["rate"]}
    used = spent_before
    out: list[DonorReportRow] = []
    for r in rows:
        mode = getattr(r, "rate_mode", None)
        if r.excluded:
            out.append(r)
            continue
        if mode == "tranche" and r.tranche_no:  # tranșa aleasă de contabil: cursul urmează tranșa (și când i se schimbă cursul)
            r.rate = rate_of_t.get(r.tranche_no)
            r.flags = [f for f in (r.flags or []) if f.get("field") != "rate"] + (
                [] if r.rate else [{"field": "rate", "msg": f"Tranșa {r.tranche_no} nu are curs — completați-l la „Tranșele și cursul”"}])
            out.append(r)
            used += r.amount_mdl
            continue
        if mode == "rate" and r.rate is not None:  # cursul scris de mână rămâne
            t_rate = rate_of_t.get(r.tranche_no)
            r.flags = [f for f in (r.flags or []) if f.get("field") != "rate"] + (
                [{"field": "rate", "msg": f"Curs scris de mână; tranșa {r.tranche_no} are {t_rate}"}] if t_rate and t_rate != r.rate else [])
            out.append(r)
            used += r.amount_mdl
            continue
        remaining = Decimal(r.amount_mdl)
        piece = r
        while True:
            acc = ZERO
            slot = None
            for no, cap, rate in caps:
                if used < acc + cap:
                    slot = (no, acc + cap - used, rate)
                    break
                acc += cap
            if slot is None:
                piece.rate = caps[-1][2] if caps else None
                piece.tranche_no = caps[-1][0] if caps else None
                piece.flags = (piece.flags or []) + [{"field": "rate", "msg": "Tranșele primite nu acoperă plata — cursul nu e sigur"}]
                out.append(piece)
                used += remaining
                break
            no, left, rate = slot
            if remaining <= left or piece.edited:
                piece.rate, piece.tranche_no = rate, no
                if piece.edited and remaining > left > 0:
                    piece.flags = [f for f in (piece.flags or []) if f.get("field") != "rate"] + [
                        {"field": "rate", "msg": f"Din tranșa {no} au rămas {q2(left)} lei — restul plății e din tranșa următoare (alt curs)"}]
                out.append(piece)
                used += remaining
                break
            first = remaining if left <= 0 else q2(left)
            rest = remaining - first
            piece.amount_mdl, piece.rate, piece.tranche_no = first, rate, no
            piece.flags = (piece.flags or []) + [{"field": "amount_mdl", "msg": "Plata s-a împărțit între două tranșe"}]
            out.append(piece)
            used += first
            nxt = DonorReportRow(**{c: getattr(piece, c) for c in ("report_id", "budget_line_id", "pay_date", "pay_doc", "docs_text",
                                                                    "payee", "description", "kind", "source_document_id", "doc_ids")})  # fmt: skip
            nxt.source_key = (piece.source_key or "") + ":rest"
            nxt.amount_mdl, nxt.flags, nxt.edited, nxt.excluded = rest, list(piece.flags), False, False
            remaining, piece = rest, nxt
    return out


# ───────────── generarea / regenerarea ─────────────

def spent_before(db: Session, report: DonorReport) -> Decimal:
    prev = select(DonorReport.id).where(DonorReport.grant_id == report.grant_id, DonorReport.period_end < report.period_start)
    rows = db.scalars(select(DonorReportRow.amount_mdl).where(DonorReportRow.report_id.in_(prev), DonorReportRow.excluded.is_(False))).all()
    if rows or not db.scalar(select(Grant.start_date).where(Grant.id == report.grant_id)):
        return sum(rows, ZERO)
    grant = db.get(Grant, report.grant_id)
    if report.period_start <= grant.start_date:
        return ZERO
    return sum((a.amount for a in collect(db, report.organization_id, grant, grant.start_date, report.period_start - timedelta(days=1))), ZERO)


def regenerate(db: Session, report: DonorReport) -> dict:
    if (report.settings or {}).get("imported"):  # preluat din formularul depus: nu se reface din contabilitate
        return {"added": 0, "removed": 0, "rows": 0, "imported": True}
    grant = db.get(Grant, report.grant_id)
    fresh = collect(db, report.organization_id, grant, report.period_start, report.period_end)
    old = list(db.scalars(select(DonorReportRow).where(DonorReportRow.report_id == report.id)))
    by_key = {r.source_key: r for r in old if r.source_key}
    keep: list[DonorReportRow] = []
    added = 0
    fresh_keys = set()
    for a in fresh:
        fresh_keys.add(a.key)
        r = by_key.get(a.key)
        if r is None:
            r = DonorReportRow(report_id=report.id, source_key=a.key, edited=False, excluded=False)
            db.add(r)
            added += 1
        if not r.edited:
            r.budget_line_id, r.pay_date, r.pay_doc, r.docs_text = a.budget_line_id, a.pay_date, a.pay_doc, a.docs_text
            r.payee, r.description, r.amount_mdl, r.rate = a.payee, a.description, a.amount, None
        r.kind, r.source_document_id, r.doc_ids, r.flags = a.kind, a.source_document_id, a.doc_ids, list(a.flags)
        keep.append(r)
    removed = 0
    for r in old:
        if r.source_key and r.source_key not in fresh_keys:
            if r.source_key.endswith(":rest"):
                db.delete(r)
                continue
            if r.edited:
                r.flags = (r.flags or []) + [{"field": "pay_doc", "msg": "Plata nu mai există în contabilitate"}]
                keep.append(r)
            else:
                db.delete(r)
                removed += 1
        elif not r.source_key:
            keep.append(r)  # adăugat de mână
    keep = [r for r in keep if not (r.source_key or "").endswith(":rest")]
    final = _place(db, report, grant, keep)
    return {"added": added, "removed": removed, "rows": len(final)}


SPLIT_MSG = "Plata s-a împărțit între două tranșe"


def rerate(db: Session, report: DonorReport) -> int:
    """Doar tranșele și cursul, din nou (după ce s-a schimbat cursul sau suma unei tranșe): plățile împărțite între tranșe se
    unesc la loc și se împart iar după tranșele noi; nimic altceva nu se schimbă. Întoarce câte plăți au alt curs."""
    grant = db.get(Grant, report.grant_id)
    rows = list(db.scalars(select(DonorReportRow).where(DonorReportRow.report_id == report.id)))
    before = {}
    for r in rows:
        k = (r.source_key or str(r.id)).split(":rest")[0]
        before.setdefault(k, set()).add((r.tranche_no, str(r.rate)))
    by_key = {r.source_key: r for r in rows if r.source_key}
    keep = []
    for r in sorted(rows, key=lambda x: -len(x.source_key or "")):
        if (r.source_key or "").endswith(":rest") and r.source_key[:-5] in by_key and not r.edited:
            parent = by_key[r.source_key[:-5]]
            parent.amount_mdl = Decimal(parent.amount_mdl) + Decimal(r.amount_mdl)
            db.delete(r)
            continue
        keep.append(r)
    for r in keep:
        r.flags = [f for f in (r.flags or []) if f.get("field") != "rate" and f.get("msg") != SPLIT_MSG]
    db.flush()
    final = _place(db, report, grant, keep)
    after = {}
    for r in final:
        after.setdefault((r.source_key or str(r.id)).split(":rest")[0], set()).add((r.tranche_no, str(r.rate)))
    return sum(1 for k, v in after.items() if before.get(k) != v)


def _public_settings(st: dict | None) -> dict:
    """Setările raportului de trimis paginii: fără instantaneul foii Google (mare, intern)."""
    st = dict(st or {})
    if isinstance(st.get("gsheet"), dict):
        st["gsheet"] = {k: v for k, v in st["gsheet"].items() if k != "base"}
    st["cells_count"] = len(st.get("cells") or [])
    return st


def locked(report: DonorReport) -> bool:
    """Raportul trimis finanțatorului (sau preluat din formularul depus) nu se mai schimbă singur."""
    return report.status in ("sent", "approved") or bool((report.settings or {}).get("imported"))


def rerate_grant(db: Session, grant: Grant, tranche_numbers: set[int] | None = None) -> list[dict]:
    """După schimbarea unei tranșe: rapoartele în lucru se recalculează (în ordine, fiecare pornește de unde a rămas cel
    dinainte); cele trimise rămân cum sunt și se spune dacă folosesc tranșa schimbată."""
    out = []
    for rep in db.scalars(select(DonorReport).where(DonorReport.grant_id == grant.id).order_by(DonorReport.number)):
        if locked(rep):
            used = db.scalar(select(func.count()).select_from(DonorReportRow).where(
                DonorReportRow.report_id == rep.id, DonorReportRow.excluded.is_not(True),
                DonorReportRow.tranche_no.in_(tranche_numbers or {-1})))  # fmt: skip
            if used:
                out.append({"number": rep.number, "locked": True, "rows": used, "status": rep.status})
            continue
        n = rerate(db, rep)
        db.flush()
        out.append({"number": rep.number, "locked": False, "rows": n, "status": rep.status})
    return out


def _place(db: Session, report: DonorReport, grant: Grant, keep: list[DonorReportRow]) -> list[DonorReportRow]:
    keep.sort(key=lambda r: (r.pay_date or date.max, r.pay_doc or "", r.source_key or ""))
    db.flush()
    final = assign_rates(keep, tranches(db, grant), spent_before(db, report), grant.currency)
    for r in final:
        if r.id is None:
            db.add(r)
    order = _line_order(db, grant.id)
    final.sort(key=lambda r: (order.get(r.budget_line_id, 10**6), r.pay_date or date.max, r.pay_doc or ""))
    for i, r in enumerate(final):
        r.position = i
    db.flush()
    return final


def _code_key(code: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in str(code).strip(".").split("."))


def _line_order(db: Session, grant_id: uuid.UUID) -> dict:
    lines = sorted(grant_lines(db, grant_id).values(), key=lambda ln: _code_key(ln.code))
    return {ln.id: i for i, ln in enumerate(lines)}


# ───────────── vederea raportului ─────────────

def eur(r: DonorReportRow) -> Decimal | None:
    return q2(Decimal(r.amount_mdl) / Decimal(r.rate)) if r.rate else None


def report_view(db: Session, report: DonorReport) -> dict:
    grant = db.get(Grant, report.grant_id)
    lines = grant_lines(db, grant.id)
    rows = list(db.scalars(select(DonorReportRow).where(DonorReportRow.report_id == report.id).order_by(DonorReportRow.position)))
    prev_ids = select(DonorReport.id).where(DonorReport.grant_id == grant.id, DonorReport.period_end < report.period_start)
    prev_rows = list(db.scalars(select(DonorReportRow).where(DonorReportRow.report_id.in_(prev_ids), DonorReportRow.excluded.is_(False))))
    prev_numbers = dict(db.execute(select(DonorReport.id, DonorReport.number).where(DonorReport.id.in_(prev_ids))).all())
    files = list(db.execute(select(DonorReportFile.id, DonorReportFile.row_id, DonorReportFile.budget_line_id, DonorReportFile.file_name)
                            .where(DonorReportFile.report_id == report.id)).all())  # fmt: skip
    cur = (grant.currency or "MDL").upper()

    def rate_of(r):  # proiect în lei: cursul e mereu 1
        return Decimal(1) if cur == "MDL" else r.rate

    def eur(r):
        rt = rate_of(r)
        return q2(Decimal(r.amount_mdl) / Decimal(rt)) if rt else None

    def eur_exact(r):  # ca în formular: totalurile adună sumele neîmpărțite, nu rotunjite pe rând
        rt = rate_of(r)
        return Decimal(r.amount_mdl) / Decimal(rt) if rt else ZERO

    def agg(rs):
        m: dict = defaultdict(lambda: [ZERO, ZERO])
        for r in rs:
            if r.excluded:
                continue
            m[r.budget_line_id][0] += Decimal(r.amount_mdl)
            m[r.budget_line_id][1] += eur_exact(r)
        return m

    now, before = agg(rows), agg(prev_rows)
    children: dict = defaultdict(list)
    for ln in lines.values():
        children[ln.parent_id].append(ln)

    def subtree(lid):
        out = [lid]
        for c in children.get(lid, []):
            out += subtree(c.id)
        return out

    summary = []
    for ln in sorted(lines.values(), key=lambda x: _code_key(x.code)):
        ids = subtree(ln.id)
        this_m = sum((now[i][0] for i in ids if i in now), ZERO)
        this_e = sum((now[i][1] for i in ids if i in now), ZERO)
        prev_e = sum((before[i][1] for i in ids if i in before), ZERO)
        planned = Decimal(ln.planned_amount or 0)
        if children.get(ln.id):  # categoria: suma liniilor de jos (dacă în buget a rămas fără sumă)
            leaves = sum((Decimal(lines[i].planned_amount or 0) for i in ids if i != ln.id and not children.get(i)), ZERO)
            planned = planned or leaves
        total_e = prev_e + this_e
        summary.append({
            "id": str(ln.id), "code": ln.code, "name": ln.name, "parent_id": str(ln.parent_id) if ln.parent_id else None,
            "is_group": bool(children.get(ln.id)), "planned": str(q2(planned)), "prev": str(q2(prev_e)),
            "this_mdl": str(q2(this_m)), "this": str(q2(this_e)), "total": str(q2(total_e)),
            "left": str(q2(planned - total_e)), "percent": int(total_e * 100 / planned) if planned else None,
            "over": bool(planned and total_e > planned + Decimal("0.5")),
        })  # fmt: skip
    over_ids = {s["id"] for s in summary if s["over"] and not s["is_group"]}

    # același document confirmativ la mai multe plăți (în raport sau în rapoartele anterioare ale proiectului)
    nums_of: dict = {}
    for r in [*rows, *prev_rows]:
        if r.excluded:
            continue
        keys = {f"doc:{d}" for d in (r.doc_ids or [])} | {f"nr:{m.replace(' ', '')}" for m in INVOICE_NO.findall((r.docs_text or "").upper())}
        nums_of[r.id] = keys
    seen: dict = defaultdict(list)
    for r in [*rows, *prev_rows]:
        for k in nums_of.get(r.id, ()):
            seen[k].append(r)
    rep_no = {r.id: report.number for r in rows} | {r.id: prev_numbers.get(r.report_id) for r in prev_rows}

    def _root(r):  # plata tăiată pe două tranșe („:rest”) e aceeași plată
        return (r.source_key or str(r.id)).split(":rest")[0]

    def dup_msg(r) -> str | None:
        if r.excluded:
            return None
        others = []
        for k in nums_of.get(r.id, ()):
            for o in seen[k]:
                if o.id != r.id and _root(o) != _root(r) and o not in others:
                    others.append(o)
        if not others:
            return None
        where = ", ".join(f"plata {o.pay_doc or '—'} din {o.pay_date:%d.%m.%Y}" + (f" (raportul {rep_no.get(o.id)})" if rep_no.get(o.id) != report.number else "")
                          if o.pay_date else f"plata {o.pay_doc or '—'}" for o in others[:3])  # fmt: skip
        return f"Același document apare și la {where} — verificați să nu fie raportat de două ori (avansul și restul aceleiași facturi sunt în regulă)"

    def flags_of(r):
        f = [x for x in (r.flags or []) if x.get("field") not in ("over", "dup")]
        if str(r.budget_line_id) in over_ids and not r.excluded:
            f.append({"field": "over", "msg": "Linia depășește bugetul"})
        if m := dup_msg(r):
            f.append({"field": "dup", "msg": m})
        return f

    tr = tranches(db, grant)
    spent_m = sum((Decimal(r.amount_mdl) for r in rows if not r.excluded), ZERO)
    received_m = sum((Decimal(t["amount_mdl"] or 0) for t in tr if t["status"] in ("received", "recognized")), ZERO)
    prev_m = sum((Decimal(r.amount_mdl) for r in prev_rows), ZERO)
    no_line = [r for r in rows if not r.excluded and r.budget_line_id is None]
    unsure = [r for r in rows if not r.excluded and flags_of(r)]
    return {
        "report": {"id": str(report.id), "number": report.number, "period_start": report.period_start.isoformat(),
                   "period_end": report.period_end.isoformat(), "report_date": report.report_date.isoformat() if report.report_date else None,
                   "status": report.status, "template_name": report.template_name, "settings": _public_settings(report.settings)},
        "grant": {"id": str(grant.id), "code": grant.code, "title": grant.title, "currency": cur,
                  "start": grant.start_date.isoformat() if grant.start_date else None, "end": grant.end_date.isoformat() if grant.end_date else None,
                  "total": str(grant.total_amount), "periods": grant.periods or []},
        "summary": summary,
        "rows": [{
            "id": str(r.id), "budget_line_id": str(r.budget_line_id) if r.budget_line_id else None,
            "code": lines[r.budget_line_id].code if r.budget_line_id in lines else None,
            "pay_date": r.pay_date.isoformat() if r.pay_date else None, "pay_doc": r.pay_doc, "docs_text": r.docs_text,
            "payee": r.payee, "description": r.description, "amount_mdl": str(q2(r.amount_mdl)),
            "rate": str(rate_of(r)) if rate_of(r) is not None else None, "amount_eur": str(eur(r)) if rate_of(r) else None,
            "tranche_no": r.tranche_no, "rate_mode": r.rate_mode, "kind": r.kind, "edited": r.edited, "excluded": r.excluded, "manual": not r.source_key,
            "doc_ids": r.doc_ids or [], "flags": flags_of(r),
            "files": [{"id": str(f.id), "name": f.file_name} for f in files if f.row_id == r.id],
        } for r in rows],  # fmt: skip
        "files": [{"id": str(f.id), "name": f.file_name, "row_id": str(f.row_id) if f.row_id else None,
                   "budget_line_id": str(f.budget_line_id) if f.budget_line_id else None} for f in files],  # fmt: skip
        "tranches": tr,
        "advances": advances(db, report),
        "imported": bool((report.settings or {}).get("imported")),
        "money": {"received_mdl": str(q2(received_m)), "spent_before_mdl": str(q2(prev_m)), "spent_mdl": str(q2(spent_m)),
                  "balance_mdl": str(q2(received_m - prev_m - spent_m)),
                  "spent_eur": str(q2(sum((eur_exact(r) for r in rows if not r.excluded), ZERO)))},  # fmt: skip
        "check": {"no_line": len(no_line), "unsure": len(unsure),
                  "no_rate": sum(1 for r in rows if not r.excluded and rate_of(r) is None),
                  "over": sum(1 for s in summary if s["over"] and not s["is_group"])},  # fmt: skip
    }


# ───────────── tabelul de avansuri acordate și angajamente ─────────────

ADV_FIELDS = ("section", "code", "pay_date", "pay_doc", "description", "payee", "opening", "paid", "recognized", "tranche_no", "note")


def _closing(e: dict) -> Decimal:
    return q2(Decimal(e.get("opening") or 0) + Decimal(e.get("paid") or 0) - Decimal(e.get("recognized") or 0))


def advances(db: Session, report: DonorReport) -> list[dict]:
    """Rândurile tabelului (păstrate în raport) cu soldul final calculat: sold inițial + plăți − recunoaștere."""
    out = []
    for e in (report.settings or {}).get("advances") or []:
        x = {k: e.get(k) for k in ADV_FIELDS} | {"id": e.get("id") or str(uuid.uuid4()), "flags": e.get("flags") or []}
        x["closing"] = str(_closing(e))
        out.append(x)
    order = {"unrecognized": 0, "advance": 1, "commitment": 2}
    out.sort(key=lambda x: (order.get(x["section"], 3), x.get("tranche_no") or 0))
    return out


def previous_report(db: Session, report: DonorReport) -> DonorReport | None:
    return db.scalar(select(DonorReport).where(DonorReport.grant_id == report.grant_id, DonorReport.period_end < report.period_start)
                     .order_by(DonorReport.period_end.desc(), DonorReport.number.desc()).limit(1))  # fmt: skip


def carry_advances(db: Session, report: DonorReport) -> list[dict]:
    """Soldurile finale nenule ale raportului anterior devin soldurile inițiale ale acestuia."""
    prev = previous_report(db, report)
    if prev is None:
        return []
    # același avans poate apărea pe foile mai multor transferuri ale raportului (foaia următoare continuă soldul celei
    # dinainte) — rămâne rândul de pe ultima foaie, ca soldul să nu se numere de două ori
    last: dict = {}
    for e in (prev.settings or {}).get("advances") or []:
        key = (e.get("section"), (e.get("pay_doc") or "").strip(), e.get("pay_date") or "",
               "" if e.get("pay_doc") else (e.get("description") or "").strip().lower(), str(e.get("code") or "").strip("."))  # fmt: skip
        last[key] = e
    out = []
    for e in last.values():
        c = _closing(e)
        if c == 0:
            continue
        out.append({**{k: e.get(k) for k in ADV_FIELDS}, "id": str(uuid.uuid4()), "opening": str(c), "paid": "0", "recognized": "0",
                    "tranche_no": None, "flags": [], "carried": True})  # fmt: skip
    order = {"unrecognized": 0, "advance": 1, "commitment": 2}
    out.sort(key=lambda x: order.get(x["section"], 3))
    return out


def suggest_commitments(db: Session, report: DonorReport) -> list[dict]:
    """Angajamentele (datorii la sfârșitul perioadei) din salariile proiectului: ce s-a calculat pentru lunile perioadei
    și nu s-a plătit până la sfârșitul ei — salariul net, impozitul, CNAS, CNAM, pe linia de buget a finanțării."""
    grant = db.get(Grant, report.grant_id)
    lines = grant_lines(db, grant.id)
    out: list[dict] = []
    periods = list(db.scalars(select(PayrollPeriod).where(PayrollPeriod.organization_id == report.organization_id)))
    for period in periods:
        last = date(period.year, period.month, 28)
        if not (report.period_start <= last.replace(day=1) <= report.period_end):
            continue
        for entry in db.scalars(select(PayrollEntry).where(PayrollEntry.period_id == period.id)):
            parts = [p for p in ((entry.calc_details or {}).get("funding") or []) if p.get("grant_id") == str(grant.id)]
            if not parts and entry.budget_line_id not in lines:
                continue
            contract = db.get(Contract, entry.contract_id)
            person = db.get(Person, contract.person_id) if contract else None
            mm = f"{period.month:02d}.{period.year}"
            from app.documents.models import PaymentOrderLine

            paid_rows = db.execute(select(PaymentOrderLine.amount, PaymentOrder.tax_kind).join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
                                   .join(Document, Document.id == PaymentOrder.document_id)
                                   .where(PaymentOrderLine.payroll_entry_id == entry.id, Document.doc_date <= report.period_end,
                                          Document.deletion_mark.is_not(True))).all()  # fmt: skip
            paid: dict = defaultdict(lambda: ZERO)
            for amount, kind in paid_rows:
                paid[kind if kind in TAX_KEY else "net_salary"] += Decimal(amount or 0)
            details = entry.calc_details or {}
            for key, kind, text in (("net", "net_salary", "Salariu"), ("income_tax", "income_tax", "12% impozit pe venit"),
                                    ("cnam", "cnam", "9% prima de asigurare obligatorie de asistență medicală"),
                                    ("cnas", "cnas", "24% contribuții de asigurări sociale de stat")):  # fmt: skip
                total_key = sum((Decimal(p.get(key) or 0) for p in (details.get("funding") or [])), ZERO)
                if parts and total_key > 0:
                    shares = [(uuid.UUID(p["budget_line_id"]) if p.get("budget_line_id") else None, Decimal(p.get(key) or 0)) for p in parts]
                    paid_share = paid[kind] * sum((x for _, x in shares), ZERO) / total_key
                else:
                    amount = Decimal({"net": entry.net, "income_tax": entry.income_tax, "cnam": entry.cnam_employee,
                                      "cnas": entry.cnas_employer}[key] or 0)
                    shares, paid_share = [(entry.budget_line_id, amount)], paid[kind]
                due = sum((x for _, x in shares), ZERO) - paid_share
                if due <= Decimal("0.005"):
                    continue
                lid = shares[0][0]
                code = lines[lid].code if lid in lines else None
                who = person.full_name if person and kind == "net_salary" else "Min. Fin. — Trezoreria de Stat"
                out.append({"id": str(uuid.uuid4()), "section": "commitment", "code": code, "pay_date": None, "pay_doc": None,
                            "description": f"{text} luna {mm}" + (f" — {person.full_name}" if person and kind != "net_salary" else ""),
                            "payee": who, "opening": "0", "paid": "0", "recognized": str(q2(due)), "tranche_no": None,
                            "flags": [{"field": "recognized", "msg": "Propus din salarii — verificați"}], "suggested": True})  # fmt: skip
    return out
