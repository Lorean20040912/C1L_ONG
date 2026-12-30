"""Constructorii rapoartelor standard L7 (cap. 11 din ghidul 1C). Fiecare întoarce un `Table`.

Parametrii vin ca text (query string) și sunt validați aici; orice id primit se verifică
să aparțină organizației (principiul 1 din DEZVOLTARE.md).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.auth.deps import OrgContext
from app.catalogs.models import Account, Counterparty
from app.core.enums import SubcontoType
from app.documents.models import Document
from app.grants.models import BudgetLine, Grant
from app.l7.tabular import Col, Row, Table, plain
from app.posting.models import AccountTurnover, EntryLine, EntryLineAnalytics

ZERO = Decimal(0)
MONTHS_RO = ["", "ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sep", "oct", "nov", "dec"]
SUBCONTO_LABELS = {
    "counterparty": "Contrapartidă", "contract": "Contract", "person": "Persoană fizică", "item": "Material / bun",
    "fixed_asset": "Mijloc fix", "bank_account": "Cont bancar", "grant": "Proiect / grant",
    "budget_line": "Linie de buget", "financing_source": "Sursă de finanțare",
}  # fmt: skip
DOC_TYPE_LABELS = {
    "invoice": "Factură primită", "e_invoice": "e-Factură", "payment_order": "Ordin de plată",
    "bank_statement": "Extras bancar", "contract": "Contract", "act": "Act", "receipt": "Chitanță / încasare",
    "individual_payment": "Plată persoană fizică", "other": "Alt document",
}  # fmt: skip


def bad(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, msg)


# ───────────────────────── parametri ─────────────────────────


def p_date(q: dict, key: str, label: str | None = None) -> date:
    raw = q.get(key)
    if not raw:
        raise bad(f"Indicați {label or key}")
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        raise bad(f"Data „{raw}” nu este validă") from None


def p_period(q: dict) -> tuple[date, date]:
    d1, d2 = p_date(q, "date_from", "începutul perioadei"), p_date(q, "date_to", "sfârșitul perioadei")
    if d2 < d1:
        raise bad("Sfârșitul perioadei este înaintea începutului")
    return d1, d2


def p_uuid(q: dict, key: str) -> uuid.UUID | None:
    raw = q.get(key)
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise bad(f"Identificator invalid: {key}") from None


def p_grant(db: Session, ctx: OrgContext, q: dict) -> uuid.UUID | None:
    gid = p_uuid(q, "grant_id")
    if gid is not None and not db.scalar(select(Grant.id).where(Grant.id == gid, Grant.organization_id == ctx.organization_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grantul nu a fost găsit")
    return gid


def p_account(db: Session, ctx: OrgContext, q: dict, key: str = "account_id", required: bool = False) -> Account | None:
    aid = p_uuid(q, key)
    if aid is None:
        if required:
            raise bad("Alegeți contul")
        return None
    acc = db.scalar(select(Account).where(Account.id == aid, Account.organization_id == ctx.organization_id))
    if acc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contul nu a fost găsit")
    return acc


def p_indicator(q: dict) -> str:
    ind = q.get("indicator") or "amount"
    if ind not in ("amount", "currency", "quantity"):
        raise bad("Indicator necunoscut (sumă / valută / cantitate)")
    return ind


def p_currency(q: dict) -> str | None:
    cur = (q.get("currency") or "").strip().upper()
    if cur and (len(cur) != 3 or not cur.isalpha()):
        raise bad("Valuta trebuie să aibă 3 litere (MDL, EUR...)")
    return cur or None


def subtree_ids(db: Session, ctx: OrgContext, acc: Account) -> set[uuid.UUID]:
    return set(
        db.scalars(
            select(Account.id).where(
                Account.organization_id == ctx.organization_id,
                or_(Account.code == acc.code, Account.code.startswith(acc.code + ".")),
            )
        )
    )


def split(balance: Decimal) -> tuple[Decimal, Decimal]:
    return (balance, ZERO) if balance >= 0 else (ZERO, -balance)


def period_text(d1: date, d2: date) -> str:
    return f"{d1:%d.%m.%Y} – {d2:%d.%m.%Y}"


def _month_start(d: date) -> date:
    return d.replace(day=1)


# ───────────────────────── balanța (OSV) ─────────────────────────

GROUP_LEVELS = {"1": "clase", "2": "grupe (2 cifre)", "3": "conturi sintetice", "full": "cu subconturi"}


def _group_key(code: str, level: str) -> str:
    if level == "full":
        return code
    base = code.split(".")[0]
    return base[: int(level)] if level in ("1", "2") else base


def build_osv(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Balanța de verificare: sold inițial, rulaje, sold final; grupare pe nivel de cont, valută, grant."""
    d1, d2 = p_period(q)
    start, end = _month_start(d1), _month_start(d2)
    level = q.get("group") or "full"
    if level not in GROUP_LEVELS:
        raise bad("Gruparea trebuie să fie 1, 2, 3 sau full")
    grant_id = p_grant(db, ctx, q)
    cur = p_currency(q)
    indicator = p_indicator(q)
    use_cur = indicator == "currency"
    if use_cur and not cur:
        raise bad("Pentru indicatorul „sumă în valută” alegeți valuta")
    prefix = (q.get("prefix") or "").strip()
    hide_zero = q.get("hide_zero", "1") != "0"
    dcol = AccountTurnover.debit_currency if use_cur else AccountTurnover.debit
    ccol = AccountTurnover.credit_currency if use_cur else AccountTurnover.credit
    before = AccountTurnover.period < start
    inside = AccountTurnover.period.between(start, end)
    stmt = (
        select(
            Account.id, Account.code, Account.name,
            func.coalesce(func.sum(case((before, dcol - ccol), else_=0)), 0),
            func.coalesce(func.sum(case((inside, dcol), else_=0)), 0),
            func.coalesce(func.sum(case((inside, ccol), else_=0)), 0),
        )  # fmt: skip
        .join(AccountTurnover, AccountTurnover.account_id == Account.id)
        .where(Account.organization_id == ctx.organization_id, AccountTurnover.period <= end)
        .group_by(Account.id)
        .order_by(Account.code)
    )
    if grant_id is not None:
        stmt = stmt.where(AccountTurnover.grant_id == grant_id)
    if cur:
        stmt = stmt.where(AccountTurnover.currency == cur)
    if prefix:
        stmt = stmt.where(or_(Account.code == prefix, Account.code.startswith(prefix)))
    groups: dict[str, dict] = {}
    for account_id, code, name, opening, dt, kt in db.execute(stmt).all():
        od, oc = split(Decimal(opening))
        cd, cc = split(Decimal(opening) + Decimal(dt) - Decimal(kt))
        if hide_zero and not any((od, oc, dt, kt, cd, cc)):
            continue
        key = _group_key(code, level)
        g = groups.setdefault(key, {"name": name if key == code else None, "ids": [], "v": [ZERO] * 6})
        g["ids"].append(account_id)
        for i, v in enumerate((od, oc, Decimal(dt), Decimal(kt), cd, cc)):
            g["v"][i] += v
    cols = [Col("code", "Cont", "text", 12), Col("name", "Denumire", "text", 38)] + [
        Col(k, lbl, "money", 15)
        for k, lbl in (("od", "Sold inițial Dt"), ("oc", "Sold inițial Kt"), ("td", "Rulaj Dt"), ("tc", "Rulaj Kt"), ("cd", "Sold final Dt"), ("cc", "Sold final Kt"))
    ]  # fmt: skip
    t = Table(
        "osv", "Balanța de verificare (OSV)",
        f"{period_text(d1, d2)} · grupare: {GROUP_LEVELS[level]}" + (f" · valuta {cur}" if cur else "") + (" · în valută" if use_cur else ""),
        cols, params={k: v for k, v in q.items() if v},
    )  # fmt: skip
    # numele conturilor de grup (clase / grupe): din planul de conturi dacă există
    names = {a.code: a.name for a in db.scalars(select(Account).where(Account.organization_id == ctx.organization_id))}
    totals = dict.fromkeys(("od", "oc", "td", "tc", "cd", "cc"), ZERO)
    keys = ("od", "oc", "td", "tc", "cd", "cc")
    for key in sorted(groups):
        g = groups[key]
        cells = {"code": key, "name": g["name"] or names.get(key, f"Grupa {key}")}
        cells.update(dict(zip(keys, g["v"], strict=True)))
        if len(g["ids"]) == 1:
            drill = {"kind": "account-card", "account_id": str(g["ids"][0]), "date_from": d1.isoformat(), "date_to": d2.isoformat(),
                     **({"grant_id": str(grant_id)} if grant_id else {})}  # fmt: skip
        else:
            drill = {"kind": "report", "code": "osv", "params": {**{k: v for k, v in q.items() if v}, "group": "full", "prefix": key}}
        t.rows.append(Row(cells, drill=drill))
        for i, k in enumerate(keys):
            totals[k] += g["v"][i]
    t.totals = totals
    t.checks = [
        {"label": "Rulaj Dt = rulaj Kt", "ok": totals["td"] == totals["tc"], "expected": totals["td"], "actual": totals["tc"]},
        {"label": "Sold inițial Dt = sold inițial Kt", "ok": totals["od"] == totals["oc"], "expected": totals["od"], "actual": totals["oc"]},
        {"label": "Sold final Dt = sold final Kt", "ok": totals["cd"] == totals["cc"], "expected": totals["cd"], "actual": totals["cc"]},
    ]  # fmt: skip
    return t


# ───────────────────────── analitică (subconto) ─────────────────────────

_NAME_SOURCES = {
    "counterparty": lambda ids, org: select(Counterparty.id, func.concat(Counterparty.name, " ", func.coalesce(Counterparty.idno, ""))).where(Counterparty.id.in_(ids)),
    "grant": lambda ids, org: select(Grant.id, Grant.code).where(Grant.id.in_(ids)),
    "budget_line": lambda ids, org: select(BudgetLine.id, func.concat(BudgetLine.code, " ", BudgetLine.name)).where(BudgetLine.id.in_(ids)),
}  # fmt: skip


def resolve_names(db: Session, kind: str, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Denumirea fiecărui subconto (cataloage diferite pe tip); un id necunoscut apare prescurtat."""
    if not ids:
        return {}
    from app.bank.models import BankAccount
    from app.ffx.models import Funder
    from app.fixed_assets.models import FixedAsset
    from app.payroll.models import Contract, Person
    from app.stocks.models import StockItem

    stmt = None
    if kind in _NAME_SOURCES:
        stmt = _NAME_SOURCES[kind](ids, None)
    elif kind == "person":
        stmt = select(Person.id, Person.full_name).where(Person.id.in_(ids))
    elif kind == "item":
        stmt = select(StockItem.id, func.concat(StockItem.code, " ", StockItem.name)).where(StockItem.id.in_(ids))
    elif kind == "fixed_asset":
        stmt = select(FixedAsset.id, func.concat(FixedAsset.inventory_no, " ", FixedAsset.name)).where(FixedAsset.id.in_(ids))
    elif kind == "bank_account":
        # IBAN-ul e criptat: denumirea se compune după decriptare (banca, IBAN, valuta)
        accounts = db.scalars(select(BankAccount).where(BankAccount.id.in_(ids))).all()
        named = {a.id: f"{a.bank_name or 'Cont bancar'} {a.iban} {a.currency}" for a in accounts}
        return {i: named.get(i) or f"({str(i)[:8]})" for i in ids}
    elif kind == "financing_source":
        stmt = select(Funder.id, func.concat(Funder.code, " ", Funder.name)).where(Funder.id.in_(ids))
    elif kind == "contract":
        stmt = select(Contract.id, Contract.number).where(Contract.id.in_(ids))
    out = {i: str(n).strip() for i, n in db.execute(stmt).all()} if stmt is not None else {}
    return {i: out.get(i) or f"({str(i)[:8]})" for i in ids}


def _p_subconto(q: dict) -> SubcontoType:
    raw = q.get("subconto_type") or "counterparty"
    try:
        return SubcontoType(raw)
    except ValueError:
        raise bad("Tip de subconto necunoscut") from None


def _amount_col(indicator: str, cur: str | None):
    if indicator == "currency":
        return EntryLine.currency_amount
    if indicator == "quantity":
        return EntryLine.quantity
    return EntryLine.amount


def build_osv_analytics(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Balanța pe cont cu analitică: pentru fiecare cont, pe fiecare subconto (contrapartidă, grant ...)."""
    d1, d2 = p_period(q)
    kind = _p_subconto(q)
    acc = p_account(db, ctx, q)
    grant_id = p_grant(db, ctx, q)
    indicator = p_indicator(q)
    cur = p_currency(q)
    if indicator == "currency" and not cur:
        raise bad("Pentru indicatorul „sumă în valută” alegeți valuta")
    amt = _amount_col(indicator, cur)
    ids = subtree_ids(db, ctx, acc) if acc else None
    totals_by: dict[tuple[uuid.UUID, uuid.UUID | None], list[Decimal]] = defaultdict(lambda: [ZERO] * 3)  # (cont, ref) → [sold înainte, Dt, Kt]
    for side, acc_col in (("D", EntryLine.debit_account_id), ("K", EntryLine.credit_account_id)):
        an = aliased(EntryLineAnalytics)
        stmt = (
            select(
                acc_col, an.ref_id,
                func.coalesce(func.sum(case((EntryLine.entry_date < d1, amt), else_=0)), 0),
                func.coalesce(func.sum(case((EntryLine.entry_date.between(d1, d2), amt), else_=0)), 0),
            )  # fmt: skip
            .outerjoin(
                an,
                and_(an.entry_line_id == EntryLine.id, an.entry_date == EntryLine.entry_date, an.side == side, an.subconto_type == kind),
            )
            .where(EntryLine.organization_id == ctx.organization_id, EntryLine.entry_date <= d2)
            .group_by(acc_col, an.ref_id)
        )
        if ids is not None:
            stmt = stmt.where(acc_col.in_(ids))
        if grant_id is not None:
            stmt = stmt.where(EntryLine.grant_id == grant_id)
        if cur:
            stmt = stmt.where(EntryLine.currency == cur)
        for account_id, ref, before, inside in db.execute(stmt).all():
            row = totals_by[(account_id, ref)]
            sign = 1 if side == "D" else -1
            row[0] += sign * Decimal(before)
            row[1 if side == "D" else 2] += Decimal(inside)
    accounts = {a.id: a for a in db.scalars(select(Account).where(Account.organization_id == ctx.organization_id))}
    names = resolve_names(db, kind.value, {r for (_, r) in totals_by if r is not None})
    unit = {"amount": "MDL", "currency": cur or "", "quantity": "cantitate"}[indicator]
    cols = [Col("account", "Cont", "text", 10), Col("subconto", SUBCONTO_LABELS[kind.value], "text", 40)] + [
        Col(k, lbl, "money" if indicator != "quantity" else "num", 15)
        for k, lbl in (("od", "Sold inițial Dt"), ("oc", "Sold inițial Kt"), ("td", "Rulaj Dt"), ("tc", "Rulaj Kt"), ("cd", "Sold final Dt"), ("cc", "Sold final Kt"))
    ]  # fmt: skip
    t = Table(
        "osv-analytics", "Balanța pe conturi cu analitică",
        f"{period_text(d1, d2)} · analitică: {SUBCONTO_LABELS[kind.value]} · indicator: {unit}",
        cols, params={k: v for k, v in q.items() if v},
    )  # fmt: skip
    keys = ("od", "oc", "td", "tc", "cd", "cc")
    totals = dict.fromkeys(keys, ZERO)
    by_account: dict[uuid.UUID, list] = defaultdict(list)
    for (account_id, ref), (before, dt, kt) in totals_by.items():
        od, oc = split(before)
        cd, cc = split(before + dt - kt)
        if not any((od, oc, dt, kt, cd, cc)):
            continue
        by_account[account_id].append((ref, (od, oc, dt, kt, cd, cc)))
    for account_id in sorted(by_account, key=lambda i: accounts[i].code):
        a = accounts[account_id]
        items = sorted(by_account[account_id], key=lambda it: (names.get(it[0], "") if it[0] else "~"))
        sub = [ZERO] * 6
        t.rows.append(Row({"account": a.code, "subconto": a.name}, bold=True, subtotal=True,
                          drill={"kind": "account-card", "account_id": str(a.id), "date_from": d1.isoformat(), "date_to": d2.isoformat()}))  # fmt: skip
        head = t.rows[-1]
        for ref, vals in items:
            cells = {"account": "", "subconto": names.get(ref, "(fără analitică)") if ref else "(fără analitică)"}
            cells.update(dict(zip(keys, vals, strict=True)))
            drill = None
            if ref is not None:
                drill = {"kind": "report", "code": "subconto-statement",
                         "params": {"date_from": d1.isoformat(), "date_to": d2.isoformat(), "subconto_type": kind.value,
                                    "ref_id": str(ref), "account_id": str(a.id), "indicator": indicator, **({"currency": cur} if cur else {})}}  # fmt: skip
            t.rows.append(Row(cells, level=1, drill=drill))
            for i, v in enumerate(vals):
                sub[i] += v
        head.cells.update(dict(zip(keys, sub, strict=True)))
        for i, k in enumerate(keys):
            totals[k] += sub[i]
    t.totals = totals
    t.checks = [
        {"label": "Rulaj Dt = rulaj Kt pe toate conturile selectate" if acc is None else "Rulajul contului (informativ)", "ok": acc is not None or totals["td"] == totals["tc"], "expected": totals["td"], "actual": totals["tc"]},
    ]  # fmt: skip
    return t


def build_subconto_statement(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Extras pe subconto: mișcările unui subconto (document cu document), cu sold curent."""
    d1, d2 = p_period(q)
    kind = _p_subconto(q)
    acc = p_account(db, ctx, q)
    indicator = p_indicator(q)
    cur = p_currency(q)
    amt = _amount_col(indicator, cur)
    ref = p_uuid(q, "ref_id")
    refs: set[uuid.UUID] = set()
    if ref is not None:
        refs.add(ref)
    elif (q.get("q") or "").strip():
        needle = f"%{q['q'].strip()}%"
        found = _search_refs(db, ctx, kind.value, needle)
        if not found:
            raise bad("Niciun subconto nu corespunde căutării")
        refs |= found
    else:
        raise bad("Alegeți subcontoul (denumire sau identificator)")
    ids = subtree_ids(db, ctx, acc) if acc else None
    names = resolve_names(db, kind.value, refs)
    debit, credit = aliased(Account), aliased(Account)
    an_d, an_k = aliased(EntryLineAnalytics), aliased(EntryLineAnalytics)

    def lines(*extra):
        stmt = (
            select(EntryLine, debit, credit, Document.doc_number, Document.type, an_d.ref_id, an_k.ref_id, amt)
            .join(debit, debit.id == EntryLine.debit_account_id)
            .join(credit, credit.id == EntryLine.credit_account_id)
            .join(Document, Document.id == EntryLine.document_id)
            .outerjoin(an_d, and_(an_d.entry_line_id == EntryLine.id, an_d.entry_date == EntryLine.entry_date, an_d.side == "D", an_d.subconto_type == kind))
            .outerjoin(an_k, and_(an_k.entry_line_id == EntryLine.id, an_k.entry_date == EntryLine.entry_date, an_k.side == "K", an_k.subconto_type == kind))
            .where(EntryLine.organization_id == ctx.organization_id, or_(an_d.ref_id.in_(refs), an_k.ref_id.in_(refs)), *extra)
            .order_by(EntryLine.entry_date, EntryLine.id)
        )  # fmt: skip
        if cur:
            stmt = stmt.where(EntryLine.currency == cur)
        return db.execute(stmt).all()

    def effects(row):
        entry, dacc, kacc, _num, _typ, dref, kref, value = row
        value = Decimal(value or 0)
        out = []
        if dref in refs and (ids is None or dacc.id in ids):
            out.append(("D", dacc, kacc, value))
        if kref in refs and (ids is None or kacc.id in ids):
            out.append(("K", kacc, dacc, value))
        return out

    opening = sum((v if s == "D" else -v for r in lines(EntryLine.entry_date < d1) for s, _o, _c, v in effects(r)), ZERO)
    unit = "num" if indicator == "quantity" else "money"
    cols = [Col("date", "Data", "date", 11), Col("doc", "Document", "text", 24), Col("desc", "Conținut", "text", 34), Col("account", "Cont", "text", 9),
            Col("corr", "Cont corespondent", "text", 11), Col("debit", "Debit", unit, 14), Col("credit", "Credit", unit, 14), Col("balance", "Sold", unit, 15)]  # fmt: skip
    label = ", ".join(sorted(names.values()))
    t = Table("subconto-statement", "Extras pe subconto", f"{SUBCONTO_LABELS[kind.value]}: {label} · {period_text(d1, d2)}", cols, params={k: v for k, v in q.items() if v})
    bal = opening
    t.rows.append(Row({"desc": "Sold inițial", "balance": bal}, bold=True, subtotal=True))
    dt_t = kt_t = ZERO
    for row in lines(EntryLine.entry_date.between(d1, d2)):
        entry, _d, _k, number, dtype, _a, _b, _c = row
        for side, own, other, value in effects(row):
            dt = value if side == "D" else ZERO
            kt = value if side == "K" else ZERO
            bal += dt - kt
            dt_t += dt
            kt_t += kt
            doc_label = f"{DOC_TYPE_LABELS.get(dtype.value, dtype.value) if dtype else 'Document'} {number or ''}".strip()
            t.rows.append(Row({"date": entry.entry_date, "doc": doc_label, "desc": entry.description or "", "account": own.code, "corr": other.code,
                               "debit": dt or None, "credit": kt or None, "balance": bal},
                              drill={"kind": "document", "document_id": str(entry.document_id)}))  # fmt: skip
    t.rows.append(Row({"desc": "Total rulaje / sold final", "debit": dt_t, "credit": kt_t, "balance": bal}, bold=True, subtotal=True))
    t.totals = {"debit": dt_t, "credit": kt_t}
    t.checks = [{"label": "Sold final = sold inițial + Dt − Kt", "ok": bal == opening + dt_t - kt_t, "expected": opening + dt_t - kt_t, "actual": bal}]
    return t


def _search_refs(db: Session, ctx: OrgContext, kind: str, needle: str) -> set[uuid.UUID]:
    org = ctx.organization_id
    from app.bank.models import BankAccount
    from app.ffx.models import Funder
    from app.fixed_assets.models import FixedAsset
    from app.payroll.models import Person
    from app.stocks.models import StockItem

    stmt = {
        "counterparty": select(Counterparty.id).where(Counterparty.organization_id == org, or_(Counterparty.name.ilike(needle), Counterparty.idno.ilike(needle))),
        "grant": select(Grant.id).where(Grant.organization_id == org, Grant.code.ilike(needle)),
        "person": select(Person.id).where(Person.organization_id == org, Person.full_name.ilike(needle)),
        "item": select(StockItem.id).where(StockItem.organization_id == org, or_(StockItem.name.ilike(needle), StockItem.code.ilike(needle))),
        "fixed_asset": select(FixedAsset.id).where(FixedAsset.organization_id == org, or_(FixedAsset.name.ilike(needle), FixedAsset.inventory_no.ilike(needle))),
        "bank_account": select(BankAccount.id).where(BankAccount.organization_id == org, BankAccount.bank_name.ilike(needle)),
        "financing_source": select(Funder.id).where(Funder.organization_id == org, or_(Funder.name.ilike(needle), Funder.code.ilike(needle))),
        "budget_line": select(BudgetLine.id).join(Grant, Grant.id == BudgetLine.grant_id).where(Grant.organization_id == org, or_(BudgetLine.name.ilike(needle), BudgetLine.code.ilike(needle))),
    }.get(kind)
    return set(db.scalars(stmt)) if stmt is not None else set()


# ───────────────────────── jurnal-ordin ─────────────────────────


def build_journal_order(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Jurnal-ordin al contului: corespondențele cu alte conturi, pe luni (Dt contului / Kt contului)."""
    d1, d2 = p_period(q)
    acc = p_account(db, ctx, q, required=True)
    grant_id = p_grant(db, ctx, q)
    ids = subtree_ids(db, ctx, acc)
    months: list[date] = []
    m = _month_start(d1)
    while m <= d2:
        months.append(m)
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    if len(months) > 36:
        raise bad("Jurnal-ordinul se întocmește pe cel mult 36 de luni")
    debit, credit = aliased(Account), aliased(Account)
    stmt = (
        select(EntryLine.entry_date, debit.id, debit.code, credit.id, credit.code, func.sum(EntryLine.amount))
        .join(debit, debit.id == EntryLine.debit_account_id)
        .join(credit, credit.id == EntryLine.credit_account_id)
        .where(EntryLine.organization_id == ctx.organization_id, EntryLine.entry_date.between(d1, d2),
               or_(EntryLine.debit_account_id.in_(ids), EntryLine.credit_account_id.in_(ids)))
        .group_by(EntryLine.entry_date, debit.id, debit.code, credit.id, credit.code)
    )  # fmt: skip
    if grant_id is not None:
        stmt = stmt.where(EntryLine.grant_id == grant_id)
    side_rows: dict[tuple[str, str], dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for d, did, dcode, kid, kcode, total in db.execute(stmt).all():
        if did in ids and kid in ids:
            continue
        month = _month_start(d)
        if did in ids:
            side_rows[("Dt", kcode)][month] += Decimal(total)
        if kid in ids:
            side_rows[("Kt", dcode)][month] += Decimal(total)
    cols = [Col("dir", "Mișcare", "text", 12), Col("corr", "Cont corespondent", "text", 14)] + [
        Col(f"m{m:%Y%m}", f"{MONTHS_RO[m.month]} {m:%y}", "money", 13) for m in months
    ] + [Col("total", "Total", "money", 15)]  # fmt: skip
    t = Table("journal-order", f"Jurnal-ordin, contul {acc.code}", f"{acc.name} · {period_text(d1, d2)}", cols, params={k: v for k, v in q.items() if v})
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for side, label in (("Dt", f"Dt {acc.code} / Kt"), ("Kt", f"Kt {acc.code} / Dt")):
        block = sorted(k for k in side_rows if k[0] == side)
        sub: dict[str, Decimal] = defaultdict(Decimal)
        for k in block:
            cells: dict = {"dir": label, "corr": k[1]}
            row_total = ZERO
            for m in months:
                v = side_rows[k].get(m, ZERO)
                cells[f"m{m:%Y%m}"] = v or None
                sub[f"m{m:%Y%m}"] += v
                row_total += v
            cells["total"] = row_total
            sub["total"] += row_total
            t.rows.append(Row(cells, level=1, drill={"kind": "account-card", "account_id": str(acc.id), "date_from": d1.isoformat(), "date_to": d2.isoformat()}))
        if block:
            t.rows.append(Row({"dir": f"Total {side}", **sub}, bold=True, subtotal=True))
        totals[f"_{side}"] = sub["total"]
    t.totals = None
    t.checks = [{"label": f"Total rulaj Dt {acc.code} (jurnal) — informativ", "ok": True, "expected": totals["_Dt"], "actual": totals["_Dt"]},
                {"label": f"Total rulaj Kt {acc.code} (jurnal) — informativ", "ok": True, "expected": totals["_Kt"], "actual": totals["_Kt"]}]  # fmt: skip
    return t


# ───────────────────────── jurnal de documente ─────────────────────────


def build_document_journal(db: Session, ctx: OrgContext, q: dict) -> Table:
    d1, d2 = p_period(q)
    entries = (
        select(EntryLine.document_id.label("document_id"), func.sum(EntryLine.amount).label("total"))
        .where(EntryLine.organization_id == ctx.organization_id)
        .group_by(EntryLine.document_id)
        .subquery()
    )
    stmt = (
        select(Document, Counterparty.name, entries.c.total)
        .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
        .outerjoin(entries, entries.c.document_id == Document.id)
        .where(Document.organization_id == ctx.organization_id, Document.doc_date.between(d1, d2), Document.deletion_mark.is_not(True))
        .order_by(Document.doc_date, Document.doc_number)
        .limit(5001)
    )  # fmt: skip
    dtype = q.get("doc_type")
    if dtype:
        if dtype not in DOC_TYPE_LABELS:
            raise bad("Tip de document necunoscut")
        stmt = stmt.where(Document.type == dtype)
    posted = q.get("posted")
    if posted in ("yes", "no"):
        stmt = stmt.where(Document.is_posted.is_(True) if posted == "yes" else Document.is_posted.is_not(True))
    cp = p_uuid(q, "counterparty_id")
    if cp is not None:
        stmt = stmt.where(Document.counterparty_id == cp)
    text = (q.get("q") or "").strip()
    if text:
        stmt = stmt.where(or_(Document.doc_number.ilike(f"%{text}%"), Counterparty.name.ilike(f"%{text}%")))
    rows = db.execute(stmt).all()
    cols = [Col("date", "Data", "date", 11), Col("type", "Tip", "text", 20), Col("number", "Număr", "text", 14), Col("cp", "Contrapartidă", "text", 34),
            Col("amount", "Suma documentului", "money", 16), Col("entries", "Total înregistrări", "money", 16), Col("posted", "Înregistrat", "text", 12)]  # fmt: skip
    t = Table("document-journal", "Jurnal de documente", period_text(d1, d2), cols, params={k: v for k, v in q.items() if v})
    # documentele „other” au tabelul lor (vânzări, bancă / casă, stocuri, depozit): tipul real se ia de acolo
    from app.depozit.models import DepDoc
    from app.sales.models import SalesInvoice
    from app.stocks.models import StockDoc
    from app.treasury.models import TreasuryDoc
    from app.treasury.service import KINDS as TREASURY_KINDS

    other_ids = [doc.id for doc, *_ in rows[:5000] if doc.type and doc.type.value == "other"]
    real: dict = {}
    if other_ids:
        real.update({i: "Factură emisă" for i in db.scalars(select(SalesInvoice.document_id).where(SalesInvoice.document_id.in_(other_ids)))})
        real.update({i: TREASURY_KINDS.get(k, "Bancă / casă") for i, k in db.execute(select(TreasuryDoc.document_id, TreasuryDoc.kind).where(TreasuryDoc.document_id.in_(other_ids)))})
        real.update({i: "Act de stoc" for i in db.scalars(select(StockDoc.document_id).where(StockDoc.document_id.in_(other_ids)))})
        real.update({i: "Act de depozit" for i in db.scalars(select(DepDoc.document_id).where(DepDoc.document_id.in_(other_ids)))})

    def type_label(doc: Document) -> str:
        if doc.id in real:
            return real[doc.id]
        if doc.type and doc.type.value == "other" and (doc.doc_number or "").startswith("ÎL-"):
            return "Închiderea lunii"
        return DOC_TYPE_LABELS.get(doc.type.value, "Document") if doc.type else "Document"

    amount_t = entries_t = ZERO
    for doc, cp_name, total in rows[:5000]:
        if not total and not doc.total_amount and (doc.doc_number or "").startswith("ÎL-") and doc.id not in real:
            continue  # pașii închiderii lunii fără sume nu sunt documente de urmărit
        t.rows.append(Row({
            "date": doc.doc_date, "type": type_label(doc), "number": doc.doc_number or "",
            "cp": cp_name or "", "amount": doc.total_amount, "entries": total, "posted": "da" if doc.is_posted else "nu"}, drill={"kind": "document", "document_id": str(doc.id)}))  # fmt: skip
        amount_t += doc.total_amount or ZERO
        entries_t += Decimal(total or 0)
    t.totals = {"amount": amount_t, "entries": entries_t}
    if len(rows) > 5000:
        t.notes.append("Sunt afișate primele 5000 de documente; restrângeți perioada sau filtrele.")
    return t


# ───────────────────────── TVA ─────────────────────────


def _vat_report(db: Session, ctx: OrgContext, q: dict):
    from app.fix8.vat import build_report

    d1, d2 = p_period(q)
    rate = q.get("rate")
    return d1, d2, build_report(db, ctx, d1, d2, Decimal(rate) if rate else None)


def _book(code: str, title: str, who: str, rows, d1, d2, q: dict) -> Table:
    cols = [Col("no", "Nr.", "num", 6), Col("date", "Data", "date", 11), Col("doc", "Document", "text", 16), Col("cp", who, "text", 32), Col("idno", "IDNO", "text", 15),
            Col("vat_code", "Cod TVA", "text", 12), Col("rate", "Cota %", "num", 8), Col("base", "Baza impozabilă", "money", 15), Col("vat", "TVA", "money", 14), Col("total", "Total", "money", 15)]  # fmt: skip
    t = Table(code, title, period_text(d1, d2), cols, params={k: v for k, v in q.items() if v})
    base = vat = ZERO
    by_rate: dict[Decimal, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    for i, r in enumerate(rows, start=1):
        t.rows.append(Row({"no": i, "date": r.entry_date, "doc": r.doc_number or "", "cp": r.counterparty or "", "idno": r.counterparty_idno or "",
                           "vat_code": r.vat_code or "", "rate": plain(r.rate), "base": r.base, "vat": r.vat, "total": r.total},
                          drill={"kind": "document", "document_id": str(r.document_id)}))  # fmt: skip
        base += r.base
        vat += r.vat
        by_rate[r.rate][0] += r.base
        by_rate[r.rate][1] += r.vat
    for rate in sorted(by_rate):
        b, v = by_rate[rate]
        t.rows.append(Row({"cp": f"Total cota {plain(rate)}%", "base": b, "vat": v, "total": b + v}, bold=True, subtotal=True))
    t.totals = {"base": base, "vat": vat, "total": base + vat}
    t.checks = [{"label": "Total pe cote = total registru", "ok": sum((v[1] for v in by_rate.values()), ZERO) == vat, "expected": vat, "actual": sum((v[1] for v in by_rate.values()), ZERO)}]
    return t


def build_vat_purchases(db: Session, ctx: OrgContext, q: dict) -> Table:
    d1, d2, rep = _vat_report(db, ctx, q)
    return _book("vat-purchases", "Cartea de achiziții (TVA dedusă)", "Furnizor", rep.rows, d1, d2, q)


def build_vat_sales(db: Session, ctx: OrgContext, q: dict) -> Table:
    d1, d2, rep = _vat_report(db, ctx, q)
    return _book("vat-sales", "Cartea de vânzări (TVA colectată)", "Cumpărător", rep.sales_rows, d1, d2, q)


def build_vat_return(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Decontul TVA pe cote: livrări (colectată), achiziții (dedusă), TVA de plată / de recuperat."""
    d1, d2, rep = _vat_report(db, ctx, q)
    cols = [Col("item", "Indicator", "text", 46), Col("rate", "Cota %", "num", 9), Col("base", "Baza impozabilă", "money", 17), Col("vat", "TVA", "money", 17)]
    t = Table("vat-return", "Decont TVA", period_text(d1, d2), cols, params={k: v for k, v in q.items() if v})
    t.rows.append(Row({"item": "I. Livrări impozabile (TVA colectată)"}, bold=True, subtotal=True))
    for r in rep.sales_by_rate:
        t.rows.append(Row({"item": "Livrări", "rate": plain(r.rate), "base": r.base, "vat": r.vat}, level=1,
                          drill={"kind": "report", "code": "vat-sales", "params": {"date_from": d1.isoformat(), "date_to": d2.isoformat(), "rate": str(r.rate)}}))  # fmt: skip
    t.rows.append(Row({"item": "Total TVA colectată", "base": rep.sales_base_total, "vat": rep.collected_vat_total}, bold=True, subtotal=True))
    t.rows.append(Row({"item": "II. Achiziții (TVA dedusă)"}, bold=True, subtotal=True))
    for r in rep.by_rate:
        t.rows.append(Row({"item": "Achiziții", "rate": plain(r.rate), "base": r.base, "vat": r.vat}, level=1,
                          drill={"kind": "report", "code": "vat-purchases", "params": {"date_from": d1.isoformat(), "date_to": d2.isoformat(), "rate": str(r.rate)}}))  # fmt: skip
    t.rows.append(Row({"item": "Total TVA dedusă", "base": rep.base_total, "vat": rep.deductible_vat_total}, bold=True, subtotal=True))
    label = "III. TVA de plată la buget" if rep.net_vat >= 0 else "III. TVA de recuperat / de reportat"
    t.rows.append(Row({"item": label, "vat": abs(rep.net_vat)}, bold=True, subtotal=True))
    t.totals = None
    t.checks = [
        {"label": "TVA de plată = colectată − dedusă", "ok": rep.net_vat == rep.collected_vat_total - rep.deductible_vat_total, "expected": rep.collected_vat_total - rep.deductible_vat_total, "actual": rep.net_vat},
        {"label": "TVA calculată din facturi = TVA înregistrată în contabilitate (net)", "ok": rep.net_vat == rep.posted_net_vat, "expected": rep.net_vat, "actual": rep.posted_net_vat},
    ]  # fmt: skip
    t.notes.append("Fișierul XML pentru e-Cabinet se descarcă din ecranul „TVA12”; decontul de aici servește la verificare.")
    if not rep.vat_payer:
        t.notes.append("Organizația nu este marcată ca plătitoare de TVA (setări organizație).")
    return t


# ───────────────────────── CNAS / CNAM / impozit pe salarii ─────────────────────────


def build_contributions(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Contribuții (CNAS angajator, CNAM angajat) și impozit pe venit pe luni, cu control față de IPC21."""
    from app.payroll import ipc21
    from app.payroll.models import PayrollEntry, PayrollPeriod

    try:
        year = int(q.get("year") or date.today().year)
    except ValueError:
        raise bad("Anul nu este valid") from None
    stmt = (
        select(
            PayrollPeriod.month, func.sum(PayrollEntry.gross), func.sum(PayrollEntry.cnas_base), func.sum(PayrollEntry.cnas_employer),
            func.sum(PayrollEntry.cnam_employee), func.sum(PayrollEntry.income_tax), func.sum(PayrollEntry.net),
        )  # fmt: skip
        .join(PayrollEntry, PayrollEntry.period_id == PayrollPeriod.id)
        .where(PayrollPeriod.organization_id == ctx.organization_id, PayrollPeriod.year == year)
        .group_by(PayrollPeriod.month)
        .order_by(PayrollPeriod.month)
    )
    cols = [Col("month", "Luna", "text", 12)] + [
        Col(k, lbl, "money", 15)
        for k, lbl in (("gross", "Venit brut"), ("cnas_base", "Baza CNAS"), ("cnas", "CNAS angajator"), ("cnam", "CNAM reținută"), ("tax", "Impozit pe venit"), ("net", "Net de plată"))
    ]  # fmt: skip
    t = Table("contributions", "Contribuții CNAS / CNAM și impozit pe salarii", f"Anul {year}", cols, params={k: v for k, v in q.items() if v})
    keys = ("gross", "cnas_base", "cnas", "cnam", "tax", "net")
    totals = dict.fromkeys(keys, ZERO)
    for month, *vals in db.execute(stmt).all():
        vals = [Decimal(v or 0) for v in vals]
        cells = {"month": f"{MONTHS_RO[month]} {year}"}
        cells.update(dict(zip(keys, vals, strict=True)))
        t.rows.append(Row(cells, drill={"kind": "screen", "screen": "ipc21", "title": f"IPC21 {month:02d}.{year}", "params": {"year": str(year), "month": str(month)}}))
        for k, v in zip(keys, vals, strict=True):
            totals[k] += v
    t.totals = totals
    # control: IPC21 ia salariile în luna îndreptării către plată (data plății rândului), nu în luna calculului;
    # impozitul declarat pe lunile anului = impozitul rândurilor plătite în acele luni (+ plățile către persoane fizice)
    from app.payroll.service import paid_in_month

    ipc_tax, paid_tax = ZERO, ZERO
    for month in range(1, 13):
        paid = paid_in_month(db, ctx.organization_id, year, month)
        if not paid:
            continue
        paid_tax += sum((r.entry.income_tax or ZERO for r in paid), ZERO)
        try:
            rep = ipc21.build(db, ctx.organization_id, year, month)
            ipc_tax += sum((b["c5"] for b in rep.breakdown if b.get("source") == "payroll"), ZERO)
        except Exception:  # noqa: BLE001 — raportul IPC21 poate lipsi / avea erori; controlul se omite
            ipc_tax = None
            break
    if ipc_tax is not None:
        t.checks.append({"label": "Impozitul salariilor plătite în an = IPC21 (Tabelul 1, c.5, pe luna plății)", "ok": ipc_tax == paid_tax,
                         "expected": ipc_tax, "actual": paid_tax})  # fmt: skip
    t.checks.append({"label": "Net = brut − CNAM − impozit (fără rețineri suplimentare)", "ok": totals["gross"] - totals["cnam"] - totals["tax"] == totals["net"],
                     "expected": totals["gross"] - totals["cnam"] - totals["tax"], "actual": totals["net"]})  # fmt: skip
    return t
