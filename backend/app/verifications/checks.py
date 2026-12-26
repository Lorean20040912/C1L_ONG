"""Verificări contabile automate (Rapoarte → Verificare): reguli ale contabilului-șef, cu rânduri-problemă
legate de documente. Conturile și pragurile vin din `verification_settings` (Setări)."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account, Counterparty
from app.core.enums import SubcontoType
from app.documents.models import Document
from app.grants.models import Grant
from app.posting.models import EntryLine, EntryLineAnalytics
from app.stocks import service as stock_service
from app.stocks.models import StockDoc
from app.treasury.models import InvoiceSettlement
from app.verifications.settings import Config, account_ids
from app.workspaces.models import Organization

MAX_ITEMS = 200
ZERO = Decimal(0)


class Action(BaseModel):
    kind: str  # fix_stock_account
    label: str
    document_id: uuid.UUID


class Item(BaseModel):
    message: str
    amount: Decimal | None = None
    entry_date: date | None = None
    document_id: uuid.UUID | None = None
    doc_type: str | None = None
    doc_number: str | None = None
    account_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None
    suggestion: dict | None = None  # propunerea de document / operațiune (nu se creează singură)
    action: Action | None = None


class Check(BaseModel):
    code: str
    title: str
    description: str
    severity: str  # ok | warning | error | info
    count: int
    items: list[Item]


class Report(BaseModel):
    date_from: date
    date_to: date
    ok: bool
    checks: list[Check]


def _check(code: str, title: str, description: str, severity: str, items: list[Item]) -> Check:
    return Check(code=code, title=title, description=description, severity=severity if items else "ok", count=len(items), items=items[:MAX_ITEMS])


class Ctx:
    """Date comune ale unei rulări: conturile, proiectele, contrapartidele, documentele."""

    def __init__(self, db: Session, org: uuid.UUID, cfg: Config, date_from: date, date_to: date):
        self.db, self.org, self.cfg, self.date_from, self.date_to = db, org, cfg, date_from, date_to
        self.accounts = {a.id: a for a in db.scalars(select(Account).where(Account.organization_id == org))}
        self.grants = {g.id: g for g in db.scalars(select(Grant).where(Grant.organization_id == org))}
        self.counterparties = {c.id: c for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == org))}
        self._docs: dict[uuid.UUID, Document] = {}

    def doc(self, doc_id: uuid.UUID | None) -> Document | None:
        if doc_id is None:
            return None
        if doc_id not in self._docs:
            self._docs[doc_id] = self.db.get(Document, doc_id)
        return self._docs[doc_id]

    def grant_label(self, grant_id: uuid.UUID | None) -> str:
        g = self.grants.get(grant_id) if grant_id else None
        return g.code if g else "fără proiect"

    def party_label(self, cid: uuid.UUID | None) -> str:
        c = self.counterparties.get(cid) if cid else None
        return c.name if c else "fără contrapartidă"

    def item(self, message: str, *, document_id: uuid.UUID | None = None, **kw) -> Item:
        doc = self.doc(document_id)
        return Item(message=message, document_id=document_id, doc_type=doc.type.value if doc and doc.type else None,
                    doc_number=doc.doc_number if doc else None, **kw)  # fmt: skip

    def lines(self, codes: list[str] | str, date_to: date | None = None, date_from: date | None = None) -> list[dict]:
        """Rândurile de înregistrare care ating conturile cu codurile date; `side` = D/K față de acele conturi,
        `cp` = contrapartida (analitica de pe partea contului, apoi cea a documentului)."""
        out: list[dict] = []
        ids = set(account_ids(self.db, self.org, codes))
        if not ids:
            return out
        for side, col in (("D", EntryLine.debit_account_id), ("K", EntryLine.credit_account_id)):
            q = (
                select(EntryLine, EntryLineAnalytics.ref_id, Document.counterparty_id)
                .join(Document, Document.id == EntryLine.document_id)
                .outerjoin(
                    EntryLineAnalytics,
                    (EntryLineAnalytics.entry_line_id == EntryLine.id)
                    & (EntryLineAnalytics.entry_date == EntryLine.entry_date)
                    & (EntryLineAnalytics.side == side)
                    & (EntryLineAnalytics.subconto_type == SubcontoType.counterparty),
                )
                .where(EntryLine.organization_id == self.org, col.in_(ids), EntryLine.entry_date <= (date_to or self.date_to))
                .order_by(EntryLine.entry_date, EntryLine.id)
            )
            if date_from:
                q = q.where(EntryLine.entry_date >= date_from)
            for e, an_ref, doc_cp in self.db.execute(q):
                out.append({
                    "id": e.id, "date": e.entry_date, "amount": e.amount, "side": side, "grant_id": e.grant_id,
                    "cp": an_ref or doc_cp, "document_id": e.document_id, "description": e.description,
                    "account_id": e.debit_account_id if side == "D" else e.credit_account_id,
                    "other_id": e.credit_account_id if side == "D" else e.debit_account_id,
                })  # fmt: skip
        out.sort(key=lambda r: (r["date"], r["id"], r["side"]))
        return out


def fifo_open(lines: list[dict], key) -> list[dict]:
    """Soldul deschis pe cele mai vechi intrări (D): ieșirile (K) sting întâi cele mai vechi, pe grupa `key`."""
    groups: dict = defaultdict(lambda: {"in": [], "out": ZERO})
    for r in lines:
        g = groups[key(r)]
        if r["side"] == "D":
            g["in"].append({**r, "left": r["amount"]})
        else:
            g["out"] += r["amount"]
    open_rows: list[dict] = []
    for g in groups.values():
        to_use = g["out"]
        for r in g["in"]:
            take = min(r["left"], to_use)
            r["left"] -= take
            to_use -= take
            if r["left"] > 0:
                open_rows.append(r)
    return open_rows


def balance(ctx: Ctx, codes: list[str] | str, by=lambda r: None, side_sign=1) -> dict:
    out: dict = defaultdict(lambda: ZERO)
    for r in ctx.lines(codes):
        out[by(r)] += r["amount"] if r["side"] == "D" else -r["amount"]
    return out


# ───────────────────────── 1. bunuri casate pe analitica greșită ─────────────────────────


def check_stock_account(ctx: Ctx) -> Check:
    wrong, right = ctx.cfg.code("stock_wrong"), ctx.cfg.code("stock_right")
    items: list[Item] = []
    expense = ctx.cfg.code("expense")
    for r in ctx.lines(wrong, date_from=ctx.date_from):
        other = ctx.accounts.get(r["other_id"])
        if r["side"] != "K" or other is None or not (other.code == expense or other.code.startswith(f"{expense}.")):
            continue
        sdoc = ctx.db.scalar(select(StockDoc).where(StockDoc.document_id == r["document_id"], StockDoc.organization_id == ctx.org))
        action = None
        if sdoc is not None and sdoc.kind == stock_service.WRITEOFF:
            action = Action(kind="fix_stock_account", label=f"Corectează contul în act ({wrong} → {right}) și repostează", document_id=r["document_id"])
        items.append(ctx.item(
            f"{r['date']:%d.%m.%Y}: casare de {r['amount']} lei prin {wrong} ({ctx.grant_label(r['grant_id'])}) — trebuia {right}"
            + ("" if action else " (document care nu e act de casare: corectați manual)"),
            document_id=r["document_id"], amount=r["amount"], entry_date=r["date"], grant_id=r["grant_id"],
            account_id=r["account_id"], action=action,
        ))  # fmt: skip
    for acc_id, bal in balance(ctx, wrong, by=lambda r: r["account_id"]).items():
        if bal < 0:
            items.append(ctx.item(f"Contul {ctx.accounts[acc_id].code} are sold negativ ({bal} lei) la {ctx.date_to:%d.%m.%Y}", account_id=acc_id, amount=bal))
    return _check("stock_wrong_account", f"Cont {wrong}: casări pe analitică greșită / sold negativ",
                  f"Casările obișnuite (de ex. cartele) se fac pe {right}, nu pe {wrong}.", "error", items)  # fmt: skip


# ───────────────────────── 2. bunuri peste pragul mijloacelor fixe ─────────────────────────


def check_fixed_asset_threshold(ctx: Ctx) -> Check:
    code, threshold = ctx.cfg.code("fixed_asset_candidates"), ctx.cfg.fixed_asset_threshold
    items = []
    for r in ctx.lines(code, date_from=ctx.date_from):
        if r["side"] == "D" and r["amount"] > threshold:
            items.append(ctx.item(
                f"{r['date']:%d.%m.%Y}: bun de {r['amount']} lei pe {ctx.accounts[r['account_id']].code} depășește {threshold} lei (art. 261 Cod fiscal) — "
                f"propunere: trecere la {ctx.cfg.code('fixed_assets')}, formare fond {ctx.cfg.code('fixed_assets_fund')} și amortizare",
                document_id=r["document_id"], amount=r["amount"], entry_date=r["date"], grant_id=r["grant_id"], account_id=r["account_id"],
                suggestion={"debit": ctx.cfg.code("fixed_assets"), "credit": ctx.accounts[r["account_id"]].code, "fund": ctx.cfg.code("fixed_assets_fund"),
                            "note": "Doar semnalare; operațiunea o face modulul mijloacelor fixe"},
            ))  # fmt: skip
    return _check("fixed_asset_threshold", f"Cont {code}: bunuri peste {threshold} lei",
                  "Bunurile peste prag se trec la mijloace fixe, cu fond de active imobilizate și amortizare.", "warning", items)  # fmt: skip


# ───────────────────────── 3. bunuri fără act de utilizare / casare ─────────────────────────


def check_stock_without_act(ctx: Ctx) -> Check:
    days = ctx.cfg.stale_stock_days
    rows = fifo_open(ctx.lines(ctx.cfg.codes("stock_accounts")), key=lambda r: (r["account_id"], r["grant_id"]))
    items = []
    for r in sorted(rows, key=lambda r: (r["date"], -r["left"])):
        age = (ctx.date_to - r["date"]).days
        if age > days:
            items.append(ctx.item(
                f"{r['date']:%d.%m.%Y}: {r['left']} lei pe {ctx.accounts[r['account_id']].code} ({ctx.grant_label(r['grant_id'])}) fără act de utilizare / casare de {age} zile",
                document_id=r["document_id"], amount=r["left"], entry_date=r["date"], grant_id=r["grant_id"], account_id=r["account_id"],
            ))  # fmt: skip
    return _check("stock_without_act", "Bunuri achiziționate fără act de utilizare / casare",
                  f"Stocuri nedecontate de peste {days} zile (ieșirile sting întâi cele mai vechi intrări).", "warning", items)  # fmt: skip


# ───────────────────────── 4. creanțe / avansuri vechi ─────────────────────────


def check_old_receivables(ctx: Ctx) -> Check:
    days = ctx.cfg.stale_receivable_days
    rows = fifo_open(ctx.lines(ctx.cfg.codes("advances")), key=lambda r: (r["cp"], r["grant_id"]))
    items = []
    for r in sorted(rows, key=lambda r: (r["date"], -r["left"])):
        age = (ctx.date_to - r["date"]).days
        if age > days:
            items.append(ctx.item(
                f"{r['date']:%d.%m.%Y}: {r['left']} lei pe {ctx.accounts[r['account_id']].code}, {ctx.party_label(r['cp'])} / {ctx.grant_label(r['grant_id'])}, nestinși de {age} zile",
                document_id=r["document_id"], amount=r["left"], entry_date=r["date"], grant_id=r["grant_id"], counterparty_id=r["cp"], account_id=r["account_id"],
            ))  # fmt: skip
    return _check("old_receivables", "Creanțe / avansuri vechi", f"Înregistrări pe {', '.join(ctx.cfg.codes('advances'))} nestinse de peste {days} zile.", "warning", items)  # fmt: skip


# ───────────────────────── 5. facturi plătite din alt proiect ─────────────────────────


def _grant_shares(ctx: Ctx, document_id: uuid.UUID, side: str) -> dict:
    """Pe ce proiecte stă contul datoriilor comerciale în documentul dat (cota fiecărui proiect)."""
    col = EntryLine.credit_account_id if side == "K" else EntryLine.debit_account_id
    ids = set(account_ids(ctx.db, ctx.org, ctx.cfg.code("payables")))
    rows = ctx.db.execute(
        select(EntryLine.grant_id, func.sum(EntryLine.amount))
        .where(EntryLine.organization_id == ctx.org, EntryLine.document_id == document_id, col.in_(ids))
        .group_by(EntryLine.grant_id)
    ).all()
    total = sum((a for _, a in rows), ZERO)
    return {g: a / total for g, a in rows} if total else {}


def check_cross_project_payments(ctx: Ctx) -> Check:
    items = []
    settlements = ctx.db.scalars(select(InvoiceSettlement).where(InvoiceSettlement.organization_id == ctx.org))
    for st in settlements:
        pay, inv = ctx.doc(st.payment_document_id), ctx.doc(st.invoice_document_id)
        if pay is None or inv is None or not pay.is_posted or not inv.is_posted:
            continue
        if not (ctx.date_from <= (pay.doc_date or ctx.date_to) <= ctx.date_to):
            continue
        shares_i, shares_p = _grant_shares(ctx, inv.id, "K"), _grant_shares(ctx, pay.id, "D")
        if not shares_i or not shares_p:
            continue
        same = sum((min(shares_i.get(g, ZERO), shares_p.get(g, ZERO)) for g in {*shares_i, *shares_p}), ZERO)
        diff = (st.amount * (1 - same)).quantize(Decimal("0.01"))
        if diff <= ctx.cfg.tolerance:
            continue
        gi = max(shares_i, key=shares_i.get)
        gp = max(shares_p, key=shares_p.get)
        items.append(ctx.item(
            f"Factura {inv.doc_number or ''} ({ctx.grant_label(gi)}) plătită prin {pay.doc_number or 'ordinul de plată'} din {ctx.grant_label(gp)}: diferență {diff} lei",
            document_id=pay.id, amount=diff, entry_date=pay.doc_date, grant_id=gp, counterparty_id=inv.counterparty_id,
            suggestion={
                "document": "Regularizare între proiecte", "debit": ctx.cfg.code("payables"), "debit_grant_id": str(gi) if gi else None,
                "credit": ctx.cfg.code("payables"), "credit_grant_id": str(gp) if gp else None, "amount": str(diff),
                "invoice_document_id": str(inv.id), "payment_document_id": str(pay.id),
            },
        ))  # fmt: skip
    return _check("cross_project_payments", "Facturi plătite din alt proiect / finanțator",
                  f"Plata stinge factura contabilizată pe alt proiect: se propune regularizarea pe {ctx.cfg.code('payables')} între proiecte.", "warning", items)  # fmt: skip


def payables_book(ctx: Ctx, date_from: date) -> list[dict]:
    """Cartea contului 521 pe contrapartidă și proiect: sold inițial, rulaje, sold final."""
    rows: dict = defaultdict(lambda: {"open": ZERO, "debit": ZERO, "credit": ZERO})
    for r in ctx.lines(ctx.cfg.code("payables")):
        row = rows[(r["cp"], r["grant_id"])]
        if r["date"] < date_from:
            row["open"] += r["amount"] if r["side"] == "D" else -r["amount"]
        elif r["side"] == "D":
            row["debit"] += r["amount"]
        else:
            row["credit"] += r["amount"]
    out = []
    for (cp, g), v in sorted(rows.items(), key=lambda kv: (ctx.party_label(kv[0][0]), ctx.grant_label(kv[0][1]))):
        close = v["open"] + v["debit"] - v["credit"]
        if any(v.values()):
            out.append({"counterparty_id": cp, "counterparty": ctx.party_label(cp), "grant_id": g, "grant": ctx.grant_label(g),
                        "opening": v["open"], "debit": v["debit"], "credit": v["credit"], "closing": close})  # fmt: skip
    return out


# ───────────────────────── 6. 242 ↔ 357 ─────────────────────────


def check_bank_vs_sources(ctx: Ctx) -> Check:
    bank, spent = ctx.cfg.code("bank"), ctx.cfg.code("spent_from_sources")
    if not account_ids(ctx.db, ctx.org, spent):
        return _check("bank_vs_sources", f"Concordanță {bank} ↔ {spent}", "", "info",
                      [ctx.item(f"Contul {spent} nu există în planul de conturi: verificarea nu poate rula (alegeți alt cont în Setări → Verificări)")])  # fmt: skip
    b242 = balance(ctx, bank, by=lambda r: r["grant_id"])
    b357 = balance(ctx, spent, by=lambda r: r["grant_id"])
    items = []
    for g in sorted({*b242, *b357}, key=lambda k: ctx.grant_label(k)):
        a, b = abs(b242.get(g, ZERO)), abs(b357.get(g, ZERO))
        if abs(a - b) > ctx.cfg.tolerance:
            items.append(ctx.item(f"{ctx.grant_label(g)}: sold {bank} = {b242.get(g, ZERO)}, sold {spent} = {b357.get(g, ZERO)}, diferență {a - b}",
                                  amount=a - b, grant_id=g))  # fmt: skip
    return _check("bank_vs_sources", f"Concordanță {bank} (cont curent) ↔ {spent} (bani cheltuiți din surse)",
                  "Soldurile (în valoare absolută) trebuie să coincidă pe fiecare proiect.", "warning", items)  # fmt: skip


# ───────────────────────── 7. cifre de control ─────────────────────────


def check_controls(ctx: Ctx) -> Check:
    items = []
    control = stock_service.control_616_716(ctx.db, ctx.cfg, ctx.org, ctx.date_from, ctx.date_to)
    for r in control["rows"]:
        if not r["ok"]:
            items.append(ctx.item(
                f"{r['grant_title'] if r['grant_code'] is None else r['grant_code']}: rulaj {control['expense_account']} (Dt) = {r['expense']}, "
                f"rulaj {control['income_account']} (Kt) = {r['income']}, diferență {r['difference']}",
                amount=r["difference"], grant_id=r["grant_id"],
            ))  # fmt: skip
    fa, dep, fund = ctx.cfg.code("fixed_assets"), ctx.cfg.code("fixed_assets_depreciation"), ctx.cfg.code("fixed_assets_fund")
    net = sum(balance(ctx, fa).values(), ZERO) - (-sum(balance(ctx, dep).values(), ZERO))
    fund_balance = -sum(balance(ctx, fund).values(), ZERO)
    if abs(net - fund_balance) > ctx.cfg.tolerance:
        items.append(ctx.item(f"Sold {fa} − {dep} = {net}, dar sold Kt {fund} = {fund_balance}, diferență {net - fund_balance} (doar raportare)", amount=net - fund_balance))
    return _check("controls", f"Cifre de control: {ctx.cfg.code('income')} = {ctx.cfg.code('expense')}; {fa} − {dep} = {fund}",
                  "616 = 716 pe proiect (rulaje în perioadă); fondul 341 se raportează, logica lui e în modulul mijloacelor fixe.", "error", items)  # fmt: skip


# ───────────────────────── 8. casă și conturi bancare (L1) ─────────────────────────


def check_cash_and_bank(ctx: Ctx) -> Check:
    """Soldul casei (241) și al conturilor bancare (242/243) nu poate fi creditor; casa în valută se verifică separat."""
    items = []
    for code in ("241", "242", "243"):
        if not account_ids(ctx.db, ctx.org, code):
            continue
        running = ZERO
        reported = False
        for r in ctx.lines(code):
            running += r["amount"] if r["side"] == "D" else -r["amount"]
            if running < -ctx.cfg.tolerance and not reported and r["date"] <= ctx.date_to:
                items.append(ctx.item(f"Contul {code}: sold creditor {running} la {r['date']:%d.%m.%Y} (plată fără acoperire)",
                                      document_id=r["document_id"], entry_date=r["date"], amount=running))
                reported = True
    cash = account_ids(ctx.db, ctx.org, "241")
    if cash:
        fx: dict = defaultdict(lambda: ZERO)
        q = select(EntryLine).where(EntryLine.organization_id == ctx.org, EntryLine.entry_date <= ctx.date_to,
                                    EntryLine.currency.is_not(None),
                                    (EntryLine.debit_account_id.in_(cash)) | (EntryLine.credit_account_id.in_(cash)))
        for e in ctx.db.scalars(q.order_by(EntryLine.entry_date, EntryLine.id)):
            sign = 1 if e.debit_account_id in cash else -1
            fx[e.currency] += sign * (e.currency_amount or ZERO)
        for cur, bal in fx.items():
            if bal < 0:
                items.append(ctx.item(f"Casa în {cur}: sold creditor {bal}", amount=bal))
    return _check("cash_bank_negative", "Sold creditor în casă / conturi bancare",
                  "Casa (241) și conturile bancare (242, 243) sunt conturi de activ: un sold creditor indică o plată înregistrată fără acoperire.",
                  "error", items)  # fmt: skip


# ───────────────────────── 9. registrul TVA vs. contul TVA (L2b) ─────────────────────────


def check_vat_register(ctx: Ctx) -> Check:
    """Documentele de vânzări / L2 înregistrate: TVA din contul 534.4 trebuie să coincidă cu TVA din registrul TVA
    (altfel declarația TVA omite documentul sau îl numără greșit)."""
    from app.l2.models import L2Document
    from app.l2.service import get_settings
    from app.l6.models import VatInvoice
    from app.sales.models import SalesInvoice

    vat_codes = {get_settings(ctx.db, ctx.org)["vat_output"], get_settings(ctx.db, ctx.org)["vat_input"]}
    vat_ids = set(account_ids(ctx.db, ctx.org, list(vat_codes)))
    if not vat_ids:
        return _check("vat_register", "Registrul TVA = contul TVA", "Documentele cu TVA apar în registrul TVA cu aceeași sumă.", "warning", [])
    docs = list(ctx.db.scalars(
        select(Document).where(
            Document.organization_id == ctx.org, Document.is_posted.is_(True), Document.doc_date.between(ctx.date_from, ctx.date_to),
            Document.id.in_(select(SalesInvoice.document_id).where(SalesInvoice.organization_id == ctx.org)
                            .union(select(L2Document.document_id).where(L2Document.organization_id == ctx.org))))))  # fmt: skip
    items = []
    for d in docs:
        ledger = ZERO
        for e in ctx.db.scalars(select(EntryLine).where(EntryLine.document_id == d.id)):
            if e.credit_account_id in vat_ids:
                ledger += Decimal(e.amount)
            if e.debit_account_id in vat_ids:
                ledger -= Decimal(e.amount)
        register = ZERO
        for r in ctx.db.scalars(select(VatInvoice).where(VatInvoice.source_document_id == d.id, VatInvoice.status == "posted")):
            sign = -1 if r.kind == "advance_applied" else 1
            register += (1 if r.direction == "issued" else -1) * sign * Decimal(r.vat_amount)
        if abs(ledger - register) > ctx.cfg.tolerance:
            items.append(ctx.item(f"TVA în contul TVA = {ledger}, în registrul TVA = {register}"
                                  + (" (documentul lipsește din registru)" if register == 0 else ""),
                                  document_id=d.id, amount=ledger - register, entry_date=d.doc_date))  # fmt: skip
    return _check("vat_register", "Registrul TVA = contul TVA",
                  "Documentele de vânzări / achiziții cu TVA trebuie să apară în registrul TVA cu aceeași sumă; altfel declarația TVA e greșită.",
                  "error", items)  # fmt: skip


def run_all(db: Session, org: uuid.UUID, cfg: Config, date_from: date, date_to: date) -> Report:
    ctx = Ctx(db, org, cfg, date_from, date_to)
    entity = db.scalar(select(Organization.entity_type).where(Organization.id == org))
    # proiectele / finanțatorii / fondul 341 sunt doar la ONG; la SRL, ÎI, GȚ verificările acestea nu au sens
    ngo = [check_cross_project_payments(ctx), check_bank_vs_sources(ctx), check_controls(ctx)] if entity is not None and entity.value.startswith("ngo") else []
    checks = [check_stock_account(ctx), check_fixed_asset_threshold(ctx), check_stock_without_act(ctx), check_old_receivables(ctx),
              *ngo, check_cash_and_bank(ctx), check_vat_register(ctx)]  # fmt: skip
    return Report(date_from=date_from, date_to=date_to, ok=all(c.severity in ("ok", "info") for c in checks), checks=checks)
