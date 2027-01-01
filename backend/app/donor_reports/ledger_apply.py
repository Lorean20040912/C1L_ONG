"""Repartizarea cheltuielilor după raportul depus la finanțator. În raport e scris ce plată a acoperit proiectul și
pe ce linie de buget; în contabilitate (ex. adusă din 1C) aceeași cheltuială poate sta pe alt proiect, pe altă linie
sau deloc (plata stă ca avans pe 521 / 224). Fiecare rând al raportului se leagă de plata lui din extras (numărul
ordinului, contul bancar al proiectului, data ±5 zile; altfel suma exactă a grupului), apoi:

- plata a stins o datorie (531, 533, 534…) calculată pe alt proiect / altă linie → cheltuiala se mută prin contul
  datoriei (soldul lui nu se schimbă): Dt 531 — Kt 716 pe proiectul găsit și Dt 716 — Kt 531 pe proiectul din raport
  (linia lui), iar venitul la fel: Dt 616 — Kt 537 pe primul, Dt 537 — Kt 616 pe al doilea;
- plata a fost direct cheltuială (71x) pe alt proiect / altă linie → aceeași mutare;
- plata stă ca avans (sold debitor pe 521 / 224 al partenerului, fără factură) → cheltuiala se recunoaște după
  raport: Dt 716 — Kt 521 / 224 (partenerul) și venitul Dt 537 — Kt 616;
- ce nu se leagă sigur (plată negăsită, mai multe plăți posibile, mijloace fixe / stocuri, suma peste plată)
  rămâne pe listă, neînregistrat.

Documentele din 1C nu se ating: mutările sunt un document separat, „Repartizare după raportul finanțatorului”,
refăcut la fiecare aplicare. Perioadele închise nu se ating."""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, aliased

from app.bank.models import BankImport, BankTransaction
from app.catalogs.models import Account
from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document
from app.donor_reports.models import DonorReport, DonorReportRow
from app.grants.models import BudgetLine, Grant
from app.posting.models import AccountingPeriod, EntryLine, EntryLineAnalytics

CENT = Decimal("0.01")
NEAR = 5  # zile între data din raport și data din extras
LIABILITIES = ("531", "532", "533", "534", "538", "544")
ADVANCES = ("521", "224", "522")
EXPENSES = ("71", "72")
ASSETS = ("12", "21")
PREFIX = "REP-"


@dataclass
class Move:
    row_id: uuid.UUID
    kind: str  # move / advance
    amount: Decimal
    entry_date: date
    target_line_id: uuid.UUID | None
    source_grant_id: uuid.UUID | None = None
    source_line_id: uuid.UUID | None = None
    expense_account_id: uuid.UUID | None = None
    credit_account_id: uuid.UUID | None = None  # la avans: 521 / 224; la mutare: contul pereche al cheltuielii găsite
    credit_analytics: list = field(default_factory=list)
    payment_id: uuid.UUID | None = None
    target_grant_id: uuid.UUID | None = None  # la „după sfârșitul proiectului”


def _doc_number(rep: DonorReport, grant: Grant) -> str:
    return f"{PREFIX}{grant.code}-{rep.number}"


def _closed(db: Session, organization_id: uuid.UUID) -> set[tuple[int, int]]:
    return {(y, m) for y, m in db.execute(select(AccountingPeriod.year, AccountingPeriod.month).where(
        AccountingPeriod.organization_id == organization_id, AccountingPeriod.is_closed.is_(True)))}  # fmt: skip


def _tokens(text: str | None) -> set[str]:
    return set(re.split(r"[\s,;/]+", text or "")) - {""}


def _payments(db: Session, organization_id: uuid.UUID, grant: Grant, start: date, end: date) -> list[BankTransaction]:
    q = (select(BankTransaction).join(BankImport, BankImport.id == BankTransaction.import_id)
         .where(BankImport.organization_id == organization_id, BankTransaction.direction == PaymentDirection.outgoing,
                BankTransaction.document_id.is_not(None), BankTransaction.tx_date.between(start, end)))  # fmt: skip
    if grant.bank_account_id:
        q = q.where(BankImport.bank_account_id == grant.bank_account_id)
    return list(db.scalars(q))


def _match(rows: list[DonorReportRow], txs: list[BankTransaction]) -> tuple[dict, list[tuple[DonorReportRow, str]]]:
    """Rândurile grupate după numărul ordinului (un ordin de impozit acoperă mai multe rânduri / linii) → plata."""
    groups: dict[str, list[DonorReportRow]] = defaultdict(list)
    for r in rows:
        groups[(r.pay_doc or "").strip() or f"#{r.id}"].append(r)
    found: dict[uuid.UUID, BankTransaction] = {}
    missing = []
    for doc, items in groups.items():
        days = [r.pay_date for r in items]
        total = sum((Decimal(r.amount_mdl) for r in items), Decimal(0))

        def near(t, days=days):
            return min(abs((t.tx_date - d).days) for d in days) <= NEAR

        cands = [t for t in txs if not doc.startswith("#") and (t.doc_number == doc or (len(doc) >= 3 and doc in _tokens(t.purpose))) and near(t)]
        if len(cands) != 1:
            exact = [t for t in txs if Decimal(t.amount) == total and near(t)]
            cands = exact if len(exact) == 1 else cands
        if len(cands) != 1:
            why = "plata nu s-a găsit în extras" if not cands else "mai multe plăți posibile"
            missing += [(r, why) for r in items]
            continue
        if total > Decimal(cands[0].amount):  # același număr la altă plată: suma exactă a grupului, dacă e una singură
            exact = [t for t in txs if Decimal(t.amount) == total and near(t)]
            cands = exact if len(exact) == 1 else cands
        if total > Decimal(cands[0].amount):
            missing += [(r, f"rândurile cu ordinul {doc} dau {total}, plata e {cands[0].amount}") for r in items]
            continue
        for r in items:
            found[r.id] = cands[0]
    return found, missing


def _bank_lines(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> list[EntryLine]:
    credit = aliased(Account)
    return list(db.scalars(select(EntryLine).join(credit, credit.id == EntryLine.credit_account_id).where(
        EntryLine.organization_id == organization_id, EntryLine.document_id == document_id, credit.code.like("24%"))))  # fmt: skip


def _analytics(db: Session, line: EntryLine, side: str) -> list[tuple]:
    return [(a.subconto_type, a.ref_id) for a in db.scalars(select(EntryLineAnalytics).where(
        EntryLineAnalytics.entry_line_id == line.id, EntryLineAnalytics.side == side))]  # fmt: skip


def _accruals(db: Session, organization_id: uuid.UUID, account_id: uuid.UUID, refs: list[tuple], until: date,
              skip_doc: uuid.UUID | None = None) -> list[EntryLine]:
    """Cheltuielile (71x / 72x) care au creat datoria plătită: Kt contul datoriei, aceeași persoană / partener,
    în cele 75 de zile dinaintea plății."""
    debit = aliased(Account)
    q = (select(EntryLine).join(debit, debit.id == EntryLine.debit_account_id)
         .where(EntryLine.organization_id == organization_id, EntryLine.credit_account_id == account_id,
                or_(*(debit.code.like(f"{p}%") for p in EXPENSES)), EntryLine.entry_date.between(until - timedelta(days=75), until)))  # fmt: skip
    q = q.where(~select(Document.id).where(Document.id == EntryLine.document_id, Document.doc_number.like(f"{PREFIX}%")).exists())
    for kind, ref in refs:
        a = aliased(EntryLineAnalytics)
        q = q.where(select(a.entry_line_id).where(and_(a.entry_line_id == EntryLine.id, a.side == "K", a.subconto_type == kind,
                                                        a.ref_id == ref)).exists())  # fmt: skip
    return list(db.scalars(q.order_by(EntryLine.entry_date.desc())))


def _withheld(db: Session, organization_id: uuid.UUID, account_id: uuid.UUID, until: date, skip_doc: uuid.UUID | None) -> list[EntryLine]:
    """Reținerea (Dt 531 / 521 — Kt contul plătit) → cheltuielile care au creat datoria din care s-a reținut."""
    debit = aliased(Account)
    window = EntryLine.entry_date.between(until - timedelta(days=75), until)
    held = set(db.scalars(select(EntryLine.debit_account_id).join(debit, debit.id == EntryLine.debit_account_id).where(
        EntryLine.organization_id == organization_id, EntryLine.credit_account_id == account_id, window,
        or_(*(debit.code.like(f"{p}%") for p in LIABILITIES + ADVANCES)))))  # fmt: skip
    out: list[EntryLine] = []
    for acc in held:
        out += _accruals(db, organization_id, acc, [], until, skip_doc)
    return sorted(out, key=lambda x: x.entry_date, reverse=True)


def _balance(db: Session, organization_id: uuid.UUID, account_id: uuid.UUID, refs: list[tuple], skip_doc: uuid.UUID | None) -> Decimal:
    """Soldul debitor al partenerului pe contul de avans / datorie comercială (toate perioadele)."""
    total = Decimal(0)
    for side, col in (("D", EntryLine.debit_account_id), ("K", EntryLine.credit_account_id)):
        q = select(EntryLine.amount).where(EntryLine.organization_id == organization_id, col == account_id)
        if skip_doc:
            q = q.where(EntryLine.document_id != skip_doc)
        for kind, ref in refs:
            a = aliased(EntryLineAnalytics)
            q = q.where(select(a.entry_line_id).where(and_(a.entry_line_id == EntryLine.id, a.side == side, a.subconto_type == kind,
                                                            a.ref_id == ref)).exists())  # fmt: skip
        s = sum((Decimal(x) for x in db.scalars(q)), Decimal(0))
        total += s if side == "D" else -s
    return total


def plan(db: Session, organization_id: uuid.UUID, rep: DonorReport, since: date | None = None) -> dict:
    grant = db.get(Grant, rep.grant_id)
    existing = db.scalar(select(Document.id).where(Document.organization_id == organization_id,
                                                   Document.doc_number == _doc_number(rep, grant)))  # fmt: skip
    closed = _closed(db, organization_id)
    lines = {b.id: b for b in db.scalars(select(BudgetLine).where(BudgetLine.grant_id == grant.id))}
    rows, skipped = [], []
    for r in db.scalars(select(DonorReportRow).where(DonorReportRow.report_id == rep.id).order_by(DonorReportRow.position)):
        if r.excluded or not r.amount_mdl or Decimal(r.amount_mdl) <= 0:
            continue
        if r.pay_date is None:
            skipped.append((r, "rândul nu are data plății"))
        elif (since and r.pay_date < since) or (r.pay_date.year, r.pay_date.month) in closed:
            continue  # perioadă închisă / anterioară: contabilitatea ei rămâne cum e
        else:
            rows.append(r)
    if not rows:
        return {"moves": [], "exceptions": [_exc(r, why) for r, why in skipped], "document_id": existing}
    txs = _payments(db, organization_id, grant, min(r.pay_date for r in rows) - timedelta(days=NEAR),
                    max(r.pay_date for r in rows) + timedelta(days=NEAR))  # fmt: skip
    found, missing = _match(rows, txs)
    skipped += missing
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == organization_id))}
    moves: list[Move] = []
    used_source: dict[int, Decimal] = defaultdict(Decimal)
    # ce au luat deja repartizările celorlalte rapoarte: (proiectul, contul pereche, contul cheltuielii, data) → suma
    # (mutarea poartă data cheltuielii din care a luat)
    consumed: dict[tuple, Decimal] = defaultdict(Decimal)
    expense = aliased(Account)
    taken = (select(EntryLine.grant_id, EntryLine.debit_account_id, EntryLine.credit_account_id, EntryLine.entry_date, EntryLine.amount)
             .join(Document, Document.id == EntryLine.document_id).join(expense, expense.id == EntryLine.credit_account_id)
             .where(EntryLine.organization_id == organization_id, Document.doc_number.like(f"{PREFIX}%"),
                    EntryLine.debit_account_id != EntryLine.credit_account_id, or_(*(expense.code.like(f"{p}%") for p in EXPENSES))))  # fmt: skip
    if existing:
        taken = taken.where(EntryLine.document_id != existing)
    for gid, pair, exp, on, amt in db.execute(taken):
        consumed[(gid, pair, exp, on)] += Decimal(amt)
    used_adv: dict[tuple, Decimal] = defaultdict(Decimal)
    for r in rows:
        t = found.get(r.id)
        if t is None:
            continue
        amount = Decimal(r.amount_mdl)
        bank = _bank_lines(db, organization_id, t.document_id)
        if not bank:
            skipped.append((r, "plata din extras nu e înregistrată"))
            continue
        bl = max(bank, key=lambda x: x.amount)
        dcode = codes.get(bl.debit_account_id, "")
        refs = [x for x in _analytics(db, bl, "D") if x[0].value in ("counterparty", "person")]
        if dcode.startswith(EXPENSES):
            sources = [x for x in bank if codes.get(x.debit_account_id, "").startswith(EXPENSES)]
        elif dcode.startswith(LIABILITIES):
            sources = _accruals(db, organization_id, bl.debit_account_id, [x for x in refs if x[0].value == "person"], t.tx_date, existing)
            if not sources:  # impozitul / CNAM reținute: datoria vine din salariu (Dt 531 — Kt 534), cheltuiala e brutul
                sources = _withheld(db, organization_id, bl.debit_account_id, t.tx_date, existing)
        elif dcode.startswith(ADVANCES):
            key = (bl.debit_account_id, tuple(refs))
            if _balance(db, organization_id, bl.debit_account_id, refs, existing) - used_adv[key] < amount:
                skipped.append((r, f"pe {dcode} partenerul nu mai are avans neacoperit (factura e înregistrată?)"))
                continue
            used_adv[key] += amount
            moves.append(Move(row_id=r.id, kind="advance", amount=amount, entry_date=t.tx_date, target_line_id=r.budget_line_id,
                              credit_account_id=bl.debit_account_id, credit_analytics=refs, payment_id=t.document_id))  # fmt: skip
            continue
        elif dcode.startswith(ASSETS):
            skipped.append((r, f"plata e pe {dcode} (mijloc fix / stoc) — se repartizează la dare în exploatare / consum"))
            continue
        else:
            skipped.append((r, f"plata e pe contul {dcode or '?'} — nu se mută automat"))
            continue
        left = amount
        old_year = Decimal(0)
        for s in sources:
            free = Decimal(s.amount) - used_source[s.id]
            key = (s.grant_id, s.credit_account_id, s.debit_account_id, s.entry_date)
            if consumed[key] > 0 and free > 0:
                d = min(consumed[key], free)
                consumed[key] -= d
                used_source[s.id] += d
                free -= d
            if free <= 0:
                continue
            if (since and s.entry_date < since) or (s.entry_date.year, s.entry_date.month) in closed:
                old_year += min(free, left)  # cheltuiala e dintr-o perioadă închisă / raportată: acolo rămâne
                left -= min(free, left)
                if left <= 0:
                    break
                continue
            take = min(free, left)
            used_source[s.id] += take
            left -= take
            if s.grant_id != grant.id or s.budget_line_id != r.budget_line_id:
                moves.append(Move(row_id=r.id, kind="move", amount=take, entry_date=s.entry_date, target_line_id=r.budget_line_id,
                                  source_grant_id=s.grant_id, source_line_id=s.budget_line_id, expense_account_id=s.debit_account_id,
                                  credit_account_id=s.credit_account_id, credit_analytics=_analytics(db, s, "K"),
                                  payment_id=t.document_id))  # fmt: skip
            if left <= 0:
                break
        if old_year > 0:
            skipped.append((r, f"{old_year} lei sunt cheltuiala unei perioade închise (ex. salariul lunii trecute, din anul anterior) — nu se mută"))
        if left > 0:
            skipped.append((r, f"cheltuiala care a creat datoria de pe {dcode} lipsește pentru {left} lei"))
    grants = {g.id: g.code for g in db.scalars(select(Grant).where(Grant.organization_id == organization_id))}
    return {
        "document_id": existing,
        "moves": [{"row_id": str(m.row_id), "kind": m.kind, "amount": str(m.amount), "date": m.entry_date.isoformat(),
                   "line": (lines[m.target_line_id].code if m.target_line_id in lines else None),
                   "from_grant": grants.get(m.source_grant_id), "from_line": m.source_line_id and str(m.source_line_id),
                   "account": codes.get(m.credit_account_id) if m.kind == "advance" else codes.get(m.expense_account_id)}
                  for m in moves],
        "exceptions": [_exc(r, why) for r, why in skipped],
        "_moves": moves,
        "_found": {k: v.document_id for k, v in found.items()},
    }


def _exc(r: DonorReportRow, why: str) -> dict:
    return {"row_id": str(r.id), "pay_date": r.pay_date and r.pay_date.isoformat(), "pay_doc": r.pay_doc,
            "description": r.description, "amount": str(r.amount_mdl), "reason": why}  # fmt: skip


def apply(db: Session, organization_id: uuid.UUID, rep: DonorReport, user_id: uuid.UUID | None, since: date | None = None) -> dict:
    from app.posting.engine import (
        AnalyticsInput,
        LineInput,
        post_document,
        unpost_document,
    )
    from app.posting.rules import OperationInput, build_lines
    from app.treasury.service import org_is_ngo

    grant = db.get(Grant, rep.grant_id)
    result = plan(db, organization_id, rep, since)
    moves: list[Move] = result.pop("_moves")
    found = result.pop("_found")
    for r in db.scalars(select(DonorReportRow).where(DonorReportRow.report_id == rep.id)):
        if r.id in found:
            r.source_document_id = found[r.id]
    doc = db.get(Document, result["document_id"]) if result["document_id"] else None
    if doc is not None and doc.is_posted:
        unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    if not moves:
        db.flush()
        return {**result, "posted": 0}
    if doc is None:
        doc = Document(organization_id=organization_id, type=DocumentType.other, doc_number=_doc_number(rep, grant),
                       doc_date=rep.period_end, currency="MDL", uploaded_by=user_id)  # fmt: skip
        db.add(doc)
        db.flush()
    ngo = org_is_ngo(db, organization_id)
    default_expense = db.scalar(select(Account.id).where(Account.organization_id == organization_id, Account.code.in_(("716.1", "716")))
                                .order_by(Account.code.desc()).limit(1))  # fmt: skip

    def income(amount: Decimal, gid: uuid.UUID, on: date, reverse: bool) -> list:
        if not ngo or gid is None:
            return []
        gen = build_lines(db, organization_id=organization_id, document_type="month_close.income", doc_date=on,
                          operations=[OperationInput(operation="income_recognition", amount=amount, grant_id=gid)])  # fmt: skip
        out = []
        for g in gen:
            ln = g.line
            ln.entry_date = on
            if reverse:
                ln.debit_account_id, ln.credit_account_id = ln.credit_account_id, ln.debit_account_id
                ln.analytics = [AnalyticsInput(side="K" if a.side == "D" else "D", subconto_type=a.subconto_type, ref_id=a.ref_id)
                                for a in ln.analytics]  # fmt: skip
            out.append(ln)
        return out

    out: list = []
    for m in moves:
        text = f"Repartizare după raportul nr. {rep.number} ({grant.code})"
        if m.kind == "advance":
            out.append(LineInput(debit_account_id=default_expense, credit_account_id=m.credit_account_id, amount=m.amount,
                                 entry_date=m.entry_date, grant_id=grant.id, budget_line_id=m.target_line_id, description=text,
                                 analytics=[AnalyticsInput(side="K", subconto_type=k, ref_id=ref) for k, ref in m.credit_analytics]))  # fmt: skip
            out += income(m.amount, grant.id, m.entry_date, reverse=False)
        else:
            pair = [AnalyticsInput(side="D", subconto_type=k, ref_id=ref) for k, ref in m.credit_analytics]
            back = [AnalyticsInput(side="K", subconto_type=k, ref_id=ref) for k, ref in m.credit_analytics]
            out.append(LineInput(debit_account_id=m.credit_account_id, credit_account_id=m.expense_account_id, amount=m.amount,
                                 entry_date=m.entry_date, grant_id=m.source_grant_id, budget_line_id=m.source_line_id,
                                 description=text, analytics=pair))  # fmt: skip
            out.append(LineInput(debit_account_id=m.expense_account_id, credit_account_id=m.credit_account_id, amount=m.amount,
                                 entry_date=m.entry_date, grant_id=grant.id, budget_line_id=m.target_line_id,
                                 description=text, analytics=back))  # fmt: skip
            if m.source_grant_id != grant.id:
                out += income(m.amount, m.source_grant_id, m.entry_date, reverse=True)
                out += income(m.amount, grant.id, m.entry_date, reverse=False)
    doc.total_amount = sum((m.amount for m in moves), Decimal(0))
    post_document(db, organization_id=organization_id, document_id=doc.id, lines=out, user_id=user_id)
    result["document_id"] = doc.id
    return {**result, "posted": len(out)}



def _grant_of_account(grants: list[Grant], bank_account_id: uuid.UUID | None, on: date, not_id: uuid.UUID) -> Grant | None:
    hit = [g for g in grants if g.id != not_id and g.bank_account_id == bank_account_id and bank_account_id
           and (g.start_date is None or g.start_date <= on) and (g.end_date is None or on <= g.end_date)]  # fmt: skip
    return hit[0] if len(hit) == 1 else None


def plan_after_end(db: Session, organization_id: uuid.UUID, grant: Grant, since: date | None = None) -> dict:
    """Cheltuielile ținute pe proiect după sfârșitul lui (ex. în 1C salariile au rămas pe proiectul vechi) trec pe
    proiectul contului din care s-au plătit: comisionul bancar după contul lui; salariul și contribuțiile lunii
    după plățile de salarii / contribuții din luna următoare care nu sunt în niciun raport, împărțite pe conturi.
    Linia de buget rămâne de ales (se vede în rapoarte ca „fără linie”)."""
    if grant.end_date is None:
        return {"moves": [], "exceptions": [], "_moves": []}
    start = max(grant.end_date + timedelta(days=1), since or date.min)
    closed = _closed(db, organization_id)
    grants = list(db.scalars(select(Grant).where(Grant.organization_id == organization_id)))
    number = f"{PREFIX}{grant.code}-dupa-sfarsit"
    own = db.scalar(select(Document.id).where(Document.organization_id == organization_id, Document.doc_number == number))
    debit, credit = aliased(Account), aliased(Account)
    pool = list(db.scalars(
        select(EntryLine).join(debit, debit.id == EntryLine.debit_account_id).join(credit, credit.id == EntryLine.credit_account_id)
        .where(EntryLine.organization_id == organization_id, EntryLine.grant_id == grant.id, EntryLine.entry_date >= start,
               or_(*(debit.code.like(f"{p}%") for p in EXPENSES)), EntryLine.debit_account_id != EntryLine.credit_account_id,
               ~select(Document.id).where(Document.id == EntryLine.document_id, Document.doc_number.like(f"{PREFIX}%")).exists())
        .order_by(EntryLine.entry_date)))  # fmt: skip
    # ce au mutat deja repartizările după rapoarte (aceeași cheie ca în `plan`)
    consumed: dict[tuple, Decimal] = defaultdict(Decimal)
    expense = aliased(Account)
    taken = (select(EntryLine.debit_account_id, EntryLine.credit_account_id, EntryLine.entry_date, EntryLine.amount)
             .join(Document, Document.id == EntryLine.document_id).join(expense, expense.id == EntryLine.credit_account_id)
             .where(EntryLine.organization_id == organization_id, EntryLine.grant_id == grant.id, Document.doc_number.like(f"{PREFIX}%"),
                    EntryLine.debit_account_id != EntryLine.credit_account_id, or_(*(expense.code.like(f"{p}%") for p in EXPENSES))))  # fmt: skip
    if own:
        taken = taken.where(EntryLine.document_id != own)
    for pair, exp, on, amt in db.execute(taken):
        consumed[(pair, exp, on)] += Decimal(amt)
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == organization_id))}
    reported = set(db.scalars(select(DonorReportRow.source_document_id).join(DonorReport, DonorReport.id == DonorReportRow.report_id)
                              .where(DonorReport.organization_id == organization_id, DonorReportRow.source_document_id.is_not(None))))  # fmt: skip
    weights_cache: dict[tuple, dict] = {}

    def weights(on: date) -> dict:
        """Plățile de salarii / contribuții din luna următoare, nelegate de rapoarte, pe proiectul contului bancar."""
        m = on.replace(day=1)
        if (m,) in weights_cache:
            return weights_cache[(m,)]
        nxt = (m + timedelta(days=32)).replace(day=1)
        end = (nxt + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        w: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
        d2, k2 = aliased(Account), aliased(Account)
        rows = db.execute(select(EntryLine.document_id, EntryLine.amount, BankImport.bank_account_id)
                          .join(d2, d2.id == EntryLine.debit_account_id).join(k2, k2.id == EntryLine.credit_account_id)
                          .join(BankTransaction, BankTransaction.document_id == EntryLine.document_id)
                          .join(BankImport, BankImport.id == BankTransaction.import_id)
                          .where(EntryLine.organization_id == organization_id, EntryLine.entry_date.between(nxt, end),
                                 or_(*(d2.code.like(f"{p}%") for p in LIABILITIES)), k2.code.like("24%")))  # fmt: skip
        rows = list(rows)
        if not rows and m > start:  # plățile lunii următoare nu sunt încă în extras: împărțirea lunii dinainte
            weights_cache[(m,)] = weights(m - timedelta(days=1))
            return weights_cache[(m,)]
        for doc_id, amt, bank_id in rows:
            if doc_id in reported:
                continue
            g = _grant_of_account(grants, bank_id, nxt, grant.id)
            if g is not None:
                w[g.id] += Decimal(amt)
        weights_cache[(m,)] = w
        return w

    moves: list[Move] = []
    exceptions = []
    for s in pool:
        if (s.entry_date.year, s.entry_date.month) in closed:
            continue
        free = Decimal(s.amount)
        key = (s.credit_account_id, s.debit_account_id, s.entry_date)
        d = min(consumed[key], free)
        consumed[key] -= d
        free -= d
        if free <= 0:
            continue
        bank_ref = [ref for kind, ref in _analytics(db, s, "K") if kind.value == "bank_account"]
        kcode = codes.get(s.credit_account_id, "")
        if kcode.startswith("24") and bank_ref:
            g = _grant_of_account(grants, bank_ref[0], s.entry_date, grant.id)
            split = {g.id: free} if g else {}
        elif kcode.startswith(LIABILITIES):
            w = weights(s.entry_date)
            total = sum(w.values(), Decimal(0))
            split = {}
            if total > 0:
                parts = sorted(w.items(), key=lambda kv: kv[1], reverse=True)
                for gid, v in parts:
                    split[gid] = (free * v / total).quantize(CENT)
                split[parts[0][0]] += free - sum(split.values(), Decimal(0))
        else:
            split = {}
        if not split:
            exceptions.append({"date": s.entry_date.isoformat(), "amount": str(free), "account": kcode,
                               "reason": "nu se știe din ce cont s-a plătit — alegeți proiectul"})  # fmt: skip
            continue
        for gid, amt in split.items():
            if amt > 0:
                moves.append(Move(row_id=uuid.UUID(int=0), kind="move", amount=amt, entry_date=s.entry_date, target_line_id=None,
                                  source_grant_id=grant.id, source_line_id=s.budget_line_id, expense_account_id=s.debit_account_id,
                                  credit_account_id=s.credit_account_id, credit_analytics=_analytics(db, s, "K"), target_grant_id=gid))  # fmt: skip
    names = {g.id: g.code for g in grants}
    return {"document_id": own, "moves": [{"date": m.entry_date.isoformat(), "amount": str(m.amount), "to_grant": names[m.target_grant_id],
                                           "account": codes.get(m.credit_account_id)} for m in moves],
            "exceptions": exceptions, "_moves": moves, "_number": number}  # fmt: skip


def apply_after_end(db: Session, organization_id: uuid.UUID, grant: Grant, user_id: uuid.UUID | None, since: date | None = None) -> dict:
    from app.posting.engine import (
        AnalyticsInput,
        LineInput,
        post_document,
        unpost_document,
    )
    from app.posting.rules import OperationInput, build_lines
    from app.treasury.service import org_is_ngo

    res = plan_after_end(db, organization_id, grant, since)
    moves: list[Move] = res.pop("_moves")
    number = res.pop("_number", None)
    doc = db.get(Document, res["document_id"]) if res.get("document_id") else None
    if doc is not None and doc.is_posted:
        unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    if not moves:
        return {**res, "posted": 0}
    if doc is None:
        doc = Document(organization_id=organization_id, type=DocumentType.other, doc_number=number,
                       doc_date=max(m.entry_date for m in moves), currency="MDL", uploaded_by=user_id)  # fmt: skip
        db.add(doc)
        db.flush()
    ngo = org_is_ngo(db, organization_id)

    def income(amount, gid, on, reverse):
        if not ngo:
            return []
        out = []
        for g in build_lines(db, organization_id=organization_id, document_type="month_close.income", doc_date=on,
                             operations=[OperationInput(operation="income_recognition", amount=amount, grant_id=gid)]):  # fmt: skip
            ln = g.line
            ln.entry_date = on
            if reverse:
                ln.debit_account_id, ln.credit_account_id = ln.credit_account_id, ln.debit_account_id
                ln.analytics = [AnalyticsInput(side="K" if a.side == "D" else "D", subconto_type=a.subconto_type, ref_id=a.ref_id)
                                for a in ln.analytics]  # fmt: skip
            out.append(ln)
        return out

    text = f"Cheltuieli după sfârșitul proiectului {grant.code}: pe proiectul contului bancar"
    out = []
    for m in moves:
        pair = [AnalyticsInput(side="D", subconto_type=k, ref_id=ref) for k, ref in m.credit_analytics]
        back = [AnalyticsInput(side="K", subconto_type=k, ref_id=ref) for k, ref in m.credit_analytics]
        out.append(LineInput(debit_account_id=m.credit_account_id, credit_account_id=m.expense_account_id, amount=m.amount,
                             entry_date=m.entry_date, grant_id=grant.id, budget_line_id=m.source_line_id, description=text, analytics=pair))  # fmt: skip
        out.append(LineInput(debit_account_id=m.expense_account_id, credit_account_id=m.credit_account_id, amount=m.amount,
                             entry_date=m.entry_date, grant_id=m.target_grant_id, description=text, analytics=back))  # fmt: skip
        out += income(m.amount, grant.id, m.entry_date, True) + income(m.amount, m.target_grant_id, m.entry_date, False)
    doc.total_amount = sum((m.amount for m in moves), Decimal(0))
    post_document(db, organization_id=organization_id, document_id=doc.id, lines=out, user_id=user_id)
    res["document_id"] = doc.id
    return {**res, "posted": len(out)}
