"""Rapoarte pentru conducător: panou cu solduri, venituri / cheltuieli, surse țintă și termene (cap. 11.5)."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from app.auth.deps import OrgContext, get_org_context
from app.catalogs.models import Account
from app.core.db import get_db
from app.grants.models import Grant
from app.l7.obligations import obligations
from app.posting.models import AccountTurnover, EntryLine

router = APIRouter(prefix="/organizations/{organization_id}", tags=["panou conducător"])
ZERO = Decimal(0)


def _prefix(col, *prefixes: str):
    return or_(*[col == p for p in prefixes], *[col.startswith(p + ".") for p in prefixes], *[col.startswith(p) for p in prefixes])


def _balances(db: Session, ctx: OrgContext, prefixes: tuple[str, ...], end: date, use_currency: bool = False):
    dcol, ccol = (AccountTurnover.debit_currency, AccountTurnover.credit_currency) if use_currency else (AccountTurnover.debit, AccountTurnover.credit)
    stmt = (
        select(Account.id, Account.code, Account.name, AccountTurnover.currency, func.coalesce(func.sum(dcol - ccol), 0))
        .join(AccountTurnover, AccountTurnover.account_id == Account.id)
        .where(Account.organization_id == ctx.organization_id, AccountTurnover.period <= end.replace(day=1), _prefix(Account.code, *prefixes))
        .group_by(Account.id, Account.code, Account.name, AccountTurnover.currency)
        .order_by(Account.code)
    )  # fmt: skip
    return [(i, c, n, cur, Decimal(v)) for i, c, n, cur, v in db.execute(stmt).all() if Decimal(v) != 0]


@router.get("/dashboard")
def dashboard(date_to: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    end = date_to or date.today()
    year_start = date(end.year, 1, 1)
    money = [
        {"account_id": str(i), "code": c, "name": n, "currency": cur, "balance": str(v), "drill": {"kind": "account-card", "account_id": str(i), "date_from": year_start.isoformat(), "date_to": end.isoformat()}}
        for i, c, n, cur, v in _balances(db, ctx, ("241", "242"), end) + _balances(db, ctx, ("243",), end, use_currency=True)
    ]  # fmt: skip
    # 243 în valută: soldul în valuta contului (nu în lei)
    receivables = sum((v for *_, v in _balances(db, ctx, ("221",), end) if v > 0), ZERO)
    payables = -sum((v for *_, v in _balances(db, ctx, ("521",), end) if v < 0), ZERO)
    # impozite și contribuții de plătit la buget (533 CNAS / CNAM, 534 impozite, TVA)
    taxes = -sum((v for *_, v in _balances(db, ctx, ("533", "534"), end) if v < 0), ZERO)
    months: dict[date, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    # din rânduri, nu din rulaje: închiderea lunii (Dt 6xx — Kt 351, Dt 351 — Kt 7xx) ar aduce soldul la zero
    dr, cr = aliased(Account), aliased(Account)
    month = func.date_trunc("month", EntryLine.entry_date)
    stmt = (
        select(month, dr.code, cr.code, func.sum(EntryLine.amount))
        .join(dr, dr.id == EntryLine.debit_account_id)
        .join(cr, cr.id == EntryLine.credit_account_id)
        .where(
            EntryLine.organization_id == ctx.organization_id, EntryLine.entry_date.between(year_start, end),
            or_(dr.code.startswith("6"), dr.code.startswith("7"), cr.code.startswith("6"), cr.code.startswith("7")),
            ~dr.code.startswith("35"), ~cr.code.startswith("35"),
        )
        .group_by(month, dr.code, cr.code)
    )  # fmt: skip
    for period, dcode, kcode, amount in db.execute(stmt).all():
        m, v = months[period.date() if hasattr(period, "date") else period], Decimal(amount)
        m[0] += (v if kcode.startswith("6") else ZERO) - (v if dcode.startswith("6") else ZERO)
        m[1] += (v if dcode.startswith("7") else ZERO) - (v if kcode.startswith("7") else ZERO)
    series = [{"month": m.isoformat(), "income": str(v[0]), "expense": str(v[1])} for m, v in sorted(months.items())]
    income = sum((v[0] for v in months.values()), ZERO)
    expense = sum((v[1] for v in months.values()), ZERO)
    # surse țintă: 425 (încasat, Kt) și 537 (consumat, Dt) pe grant
    grants = {g.id: g.code for g in db.scalars(select(Grant).where(Grant.organization_id == ctx.organization_id))}
    stmt = (
        select(AccountTurnover.grant_id, Account.code, func.sum(AccountTurnover.debit), func.sum(AccountTurnover.credit))
        .join(Account, Account.id == AccountTurnover.account_id)
        .where(Account.organization_id == ctx.organization_id, AccountTurnover.period <= end.replace(day=1), or_(Account.code.startswith("425"), Account.code.startswith("537")))
        .group_by(AccountTurnover.grant_id, Account.code)
    )  # fmt: skip
    per: dict = defaultdict(lambda: {"received": ZERO, "spent": ZERO, "balance": ZERO})
    for gid, code, dt, kt in db.execute(stmt).all():
        row = per[gid]
        if code.startswith("425"):
            row["received"] += Decimal(kt) - Decimal(dt)
        else:
            row["spent"] += Decimal(dt)
            row["balance"] += Decimal(kt) - Decimal(dt)
    targets = [
        {"grant_id": str(g) if g else None, "grant": grants.get(g, "(fără proiect)"), "received": str(v["received"]), "spent": str(v["spent"]), "balance": str(v["balance"]),
         "drill": {"kind": "report", "code": "osv", "params": {"date_from": year_start.isoformat(), "date_to": end.isoformat(), "group": "full", "prefix": "537", **({"grant_id": str(g)} if g else {})}}}
        for g, v in sorted(per.items(), key=lambda kv: grants.get(kv[0], "~"))
        if any(v.values())
    ]  # fmt: skip
    upcoming = [o.model_dump(mode="json") for o in obligations(end, end + timedelta(days=30), ctx, db) if o.status != "done"][:8]
    overdue = [o.model_dump(mode="json") for o in obligations(end - timedelta(days=90), end - timedelta(days=1), ctx, db) if o.status == "overdue"][:8]
    return {
        "as_of": end.isoformat(),
        "money": money,
        "money_total_mdl": str(sum((Decimal(m["balance"]) for m in money if m["currency"] == "MDL"), ZERO)),
        "receivables": str(receivables), "payables": str(payables), "taxes": str(taxes),
        "income": str(income), "expense": str(expense), "result": str(income - expense), "series": series,
        "targets": targets, "upcoming": upcoming, "overdue": overdue,
    }  # fmt: skip
