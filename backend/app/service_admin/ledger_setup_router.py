"""Plan de conturi (vizualizare / extindere analitică în limitele Ordinului MF 119/2013), soldurile inițiale cu control,
politica contabilă pe versiuni — completări (1C 3.4, 3.5, 3.7)."""

import re
import uuid
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, OrgContext, get_org_context
from app.bank.models import BankAccount
from app.catalogs.models import Account, AccountAnalytics, Counterparty
from app.core.db import get_db
from app.core.enums import AccountKind, SubcontoType
from app.documents.models import Document
from app.features.models import CoaTemplate
from app.core.enums import DocumentType
from app.grants.models import Grant
from app.onec_import.models import OpeningBalance
from app.onec_import.service import OFFSET_ACCOUNT_CODE, _offset_account
from app.payroll.models import Person
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document, unpost_document
from app.posting.models import AccountingPeriod, AccountingPolicy, AccountTurnover, EntryLine, PostingRule
from app.stocks.models import StockItem

router = APIRouter(prefix="/organizations/{organization_id}", tags=["plan de conturi și solduri"])

# ───────────── 3.5 planul de conturi ─────────────

KIND_LABEL = {"active": "A", "passive": "P", "active_passive": "AP"}


def official_codes(db: Session) -> set[str]:
    """Conturile oficiale (Ordin 119/2013): cele din șabloanele planului și cele cerute de formulele standard (docs/11)."""
    codes: set[str] = set()
    for (accounts,) in db.execute(select(CoaTemplate.accounts)):
        codes.update(a["code"] for a in accounts)
    for debit, credit in db.execute(select(PostingRule.debit_account, PostingRule.credit_account).where(PostingRule.organization_id.is_(None))):
        for c in (debit, credit):
            if c and re.fullmatch(r"\d{3}(\.\d+)?", c):
                codes.add(c)
    return codes


def _is_official(code: str, official: set[str]) -> bool:
    return code in official


class ChartAccount(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    parent_id: uuid.UUID | None
    account_kind: str
    kind_short: str
    is_group: bool
    is_currency: bool
    is_official: bool
    analytics: list[dict]
    children: int
    movements: int
    deletable: bool


@router.get("/chart/accounts", response_model=list[ChartAccount])
def chart_accounts(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[ChartAccount]:
    official = official_codes(db)
    accounts = list(db.scalars(select(Account).where(Account.organization_id == ctx.organization_id).order_by(Account.code)))
    analytics: dict[uuid.UUID, list[dict]] = {}
    for a in db.scalars(select(AccountAnalytics).join(Account, Account.id == AccountAnalytics.account_id)
                        .where(Account.organization_id == ctx.organization_id).order_by(AccountAnalytics.position)):  # fmt: skip
        analytics.setdefault(a.account_id, []).append({"position": a.position, "subconto_type": a.subconto_type.value, "is_required": bool(a.is_required)})
    children: dict[uuid.UUID, int] = {}
    for a in accounts:
        if a.parent_id:
            children[a.parent_id] = children.get(a.parent_id, 0) + 1
    moves = {}
    for col in (EntryLine.debit_account_id, EntryLine.credit_account_id):
        for acc_id, n in db.execute(select(col, func.count()).where(EntryLine.organization_id == ctx.organization_id).group_by(col)):
            moves[acc_id] = moves.get(acc_id, 0) + n
    out = []
    for a in accounts:
        off = _is_official(a.code, official)
        used = moves.get(a.id, 0)
        out.append(ChartAccount(
            id=a.id, code=a.code, name=a.name, parent_id=a.parent_id, account_kind=a.account_kind.value,
            kind_short=KIND_LABEL.get(a.account_kind.value, "?"), is_group=bool(a.is_group), is_currency=bool(a.is_currency),
            is_official=off, analytics=analytics.get(a.id, []), children=children.get(a.id, 0), movements=used,
            deletable=(not off and not children.get(a.id) and not used),
        ))  # fmt: skip
    return out


class ChartAccountIn(BaseModel):
    code: str = Field(min_length=2, max_length=10, pattern=r"^[0-9][0-9.]*$")
    name: str = Field(min_length=1)
    parent_id: uuid.UUID | None = None
    is_currency: bool = False


def _get_account(db: Session, ctx: OrgContext, account_id: uuid.UUID) -> Account:
    acc = db.scalar(select(Account).where(Account.id == account_id, Account.organization_id == ctx.organization_id))
    if acc is None:
        raise HTTPException(404, "Contul nu a fost găsit")
    return acc


@router.post("/chart/accounts", response_model=ChartAccount, status_code=201)
def chart_add_account(body: ChartAccountIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Doar extindere: subcont analitic sub un cont existent, sau un cont oficial lipsă din plan (nu se inventează conturi sintetice)."""
    ctx.require(ADMIN_ROLES)
    official = official_codes(db)
    if db.scalar(select(Account.id).where(Account.organization_id == ctx.organization_id, Account.code == body.code)):
        raise HTTPException(409, f"Contul {body.code} există deja")
    if body.parent_id is None:
        if body.code not in official:
            raise HTTPException(422, "Contul nu e în planul oficial (Ordin MF 119/2013): creați-l ca subcont al unui cont existent")
        kind = _official_kind(db, body.code)
        parent = None
    else:
        parent = _get_account(db, ctx, body.parent_id)
        if not body.code.startswith(parent.code) or len(body.code) <= len(parent.code) or not re.fullmatch(r"\.?\d+(\.\d+)*", body.code[len(parent.code):]):
            raise HTTPException(422, f"Codul unui subcont trebuie să înceapă cu {parent.code} (ex. {parent.code}.1)")
        if body.code in official and body.code != parent.code:
            pass  # subconturile oficiale (ex. 123.5) se pot adăuga sub părinte
        kind = parent.account_kind
    acc = Account(organization_id=ctx.organization_id, code=body.code, name=body.name.strip(), parent_id=body.parent_id,
                  account_kind=kind, is_group=False, is_currency=body.is_currency)  # fmt: skip
    db.add(acc)
    if parent is not None and parent.is_group is False:
        pass  # un cont cu mișcări poate avea subconturi; înregistrările se fac pe subconturi doar dacă părintele devine sintetic (decizia utilizatorului)
    db.flush()
    write_audit(db, action="create", entity="accounts", entity_id=acc.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"code": acc.code, "name": acc.name, "parent": str(body.parent_id)})  # fmt: skip
    db.commit()
    return next(x for x in chart_accounts(ctx, db) if x.id == acc.id)


def _official_kind(db: Session, code: str) -> AccountKind:
    for (accounts,) in db.execute(select(CoaTemplate.accounts).order_by(CoaTemplate.version.desc())):
        for a in accounts:
            if a["code"] == code:
                return AccountKind(a["kind"])
    return AccountKind.active_passive


class ChartAccountPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    is_currency: bool | None = None


@router.patch("/chart/accounts/{account_id}", response_model=ChartAccount)
def chart_patch_account(account_id: uuid.UUID, body: ChartAccountPatch, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    ctx.require(ADMIN_ROLES)
    acc = _get_account(db, ctx, account_id)
    official = _is_official(acc.code, official_codes(db))
    old = {"name": acc.name, "is_currency": acc.is_currency}
    if body.name is not None and body.name != acc.name:
        if official:
            raise HTTPException(422, "Denumirea unui cont oficial (Ordin 119/2013) nu se modifică")
        acc.name = body.name.strip()
    if body.is_currency is not None:
        if official and body.is_currency is False and acc.is_currency:
            raise HTTPException(422, "Evidența valutară a unui cont oficial nu se dezactivează")
        acc.is_currency = body.is_currency
    write_audit(db, action="update", entity="accounts", entity_id=acc.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values=old, new_values={"name": acc.name, "is_currency": acc.is_currency})  # fmt: skip
    db.commit()
    return next(x for x in chart_accounts(ctx, db) if x.id == acc.id)


@router.delete("/chart/accounts/{account_id}", status_code=204)
def chart_delete_account(account_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    row = next((x for x in chart_accounts(ctx, db) if x.id == account_id), None)
    if row is None:
        raise HTTPException(404, "Contul nu a fost găsit")
    if row.is_official:
        raise HTTPException(422, "Un cont oficial nu se șterge")
    if row.children or row.movements:
        raise HTTPException(409, "Contul are subconturi sau mișcări")
    used = db.scalar(select(func.count()).select_from(OpeningBalance).where(OpeningBalance.account_id == account_id)) or db.scalar(
        select(func.count()).select_from(AccountTurnover).where(AccountTurnover.account_id == account_id))
    if used:
        raise HTTPException(409, "Contul are solduri sau rulaje")
    db.execute(delete(AccountAnalytics).where(AccountAnalytics.account_id == account_id))
    write_audit(db, action="delete", entity="accounts", entity_id=account_id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values={"code": row.code, "name": row.name})  # fmt: skip
    db.execute(delete(Account).where(Account.id == account_id))
    db.commit()


class AnalyticIn(BaseModel):
    subconto_type: SubcontoType
    is_required: bool = True


@router.put("/chart/accounts/{account_id}/analytics", response_model=list[dict])
def chart_set_analytics(account_id: uuid.UUID, body: list[AnalyticIn], ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Extinderea analitică: până la 3 subconto-uri pe cont; cele existente ale unui cont oficial nu se elimină și nu se relaxează."""
    ctx.require(ADMIN_ROLES)
    acc = _get_account(db, ctx, account_id)
    if len(body) > 3:
        raise HTTPException(422, "Cel mult 3 subconto-uri pe cont")
    if len({b.subconto_type for b in body}) != len(body):
        raise HTTPException(422, "Un tip de subconto apare o singură dată")
    current = list(db.scalars(select(AccountAnalytics).where(AccountAnalytics.account_id == account_id).order_by(AccountAnalytics.position)))
    new_types = {b.subconto_type: b for b in body}
    official = _is_official(acc.code, official_codes(db))
    for c in current:
        keep = new_types.get(c.subconto_type)
        if keep is None and (official or _analytic_used(db, ctx, account_id, c.subconto_type)):
            raise HTTPException(422, f"Subconto-ul „{c.subconto_type.value}” nu poate fi eliminat" + (" (cont oficial)" if official else " (are mișcări)"))
        if keep is not None and c.is_required and not keep.is_required and (official or _analytic_used(db, ctx, account_id, c.subconto_type)):
            raise HTTPException(422, f"Subconto-ul „{c.subconto_type.value}” rămâne obligatoriu")
    # ordinea existentă se păstrează; cele noi se adaugă la sfârșit
    order = [c.subconto_type for c in current if c.subconto_type in new_types] + [b.subconto_type for b in body if b.subconto_type not in {c.subconto_type for c in current}]
    db.execute(delete(AccountAnalytics).where(AccountAnalytics.account_id == account_id))
    db.flush()
    for pos, t in enumerate(order, start=1):
        db.add(AccountAnalytics(account_id=account_id, position=pos, subconto_type=t, is_required=new_types[t].is_required))
    write_audit(db, action="update", entity="account_analytics", entity_id=account_id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values={"analytics": [c.subconto_type.value for c in current]}, new_values={"analytics": [t.value for t in order]})  # fmt: skip
    db.commit()
    return [{"position": i, "subconto_type": t.value, "is_required": new_types[t].is_required} for i, t in enumerate(order, start=1)]


def _analytic_used(db: Session, ctx: OrgContext, account_id: uuid.UUID, t: SubcontoType) -> bool:
    from app.posting.models import EntryLineAnalytics

    return bool(db.scalar(
        select(func.count()).select_from(EntryLineAnalytics).join(
            EntryLine, (EntryLine.id == EntryLineAnalytics.entry_line_id) & (EntryLine.entry_date == EntryLineAnalytics.entry_date))
        .where(EntryLine.organization_id == ctx.organization_id, EntryLineAnalytics.subconto_type == t,
               or_(EntryLine.debit_account_id == account_id, EntryLine.credit_account_id == account_id))
    ))  # fmt: skip


@router.get("/chart/compliance")
def chart_compliance(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Verifică planul organizației față de planul oficial: conturi oficiale lipsă, denumiri / tipuri schimbate, conturi sintetice străine."""
    official: dict[str, dict] = {}
    for (accounts,) in db.execute(select(CoaTemplate.accounts).order_by(CoaTemplate.version)):
        for a in accounts:
            official[a["code"]] = a
    mine = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == ctx.organization_id))}
    issues = []
    for code, a in official.items():
        m = mine.get(code)
        if m is None:
            issues.append({"code": code, "problem": "lipsește", "detail": a["name"]})
        else:
            if m.account_kind.value != a["kind"] and a["kind"] != "active_passive":
                issues.append({"code": code, "problem": "tip schimbat", "detail": f"{m.account_kind.value} ≠ {a['kind']}"})
    synth = [c for c in mine if re.fullmatch(r"\d{3}", c) and c not in official and c != OFFSET_ACCOUNT_CODE and mine[c].parent_id is None]
    return {"official_count": len(official), "missing_or_changed": issues, "extra_synthetic": sorted(synth), "ok": not issues}


# ───────────── 3.7 soldurile inițiale (introducere manuală cu control) ─────────────

SUBCONTO_KEYS = {"counterparty_id": (SubcontoType.counterparty, Counterparty), "person_id": (SubcontoType.person, Person),
                 "item_id": (SubcontoType.item, StockItem), "bank_account_id": (SubcontoType.bank_account, BankAccount)}  # fmt: skip
MANUAL_SOURCE = "manual-opening"
MANUAL_NUMBER = "SOLD-INITIAL"


class OpeningRow(BaseModel):
    account_id: uuid.UUID
    debit: Decimal = Field(default=Decimal(0), ge=0)
    credit: Decimal = Field(default=Decimal(0), ge=0)
    subconto: dict | None = None  # counterparty_id / person_id / item_id / bank_account_id / grant_id / currency / currency_amount


class OpeningIn(BaseModel):
    balance_date: date
    rows: list[OpeningRow]


def _opening_check(db: Session, ctx: OrgContext, body: OpeningIn) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    ids = {r.account_id for r in body.rows}
    accs = {a.id: a for a in db.scalars(select(Account).where(Account.id.in_(ids), Account.organization_id == ctx.organization_id))} if ids else {}
    total_d = total_k = Decimal(0)
    seen: set = set()
    for i, r in enumerate(body.rows, start=1):
        a = accs.get(r.account_id)
        if a is None:
            errors.append(f"Rând {i}: contul nu aparține organizației")
            continue
        if a.is_group:
            errors.append(f"Rând {i}: contul sintetic {a.code} nu primește solduri (folosiți subconturile)")
        if r.debit and r.credit:
            errors.append(f"Rând {i} ({a.code}): sold și Dt, și Kt — alegeți una")
        if a.code[0] in "67":
            errors.append(f"Rând {i} ({a.code}): conturile de venituri / cheltuieli (6, 7) nu au sold inițial")
        if a.code == OFFSET_ACCOUNT_CODE:
            errors.append(f"Contul {OFFSET_ACCOUNT_CODE} este tehnic")
        if a.account_kind == AccountKind.active and r.credit:
            errors.append(f"Rând {i} ({a.code}): cont de activ — sold doar debitor")
        if a.account_kind == AccountKind.passive and r.debit:
            errors.append(f"Rând {i} ({a.code}): cont de pasiv — sold doar creditor")
        for key, val in (r.subconto or {}).items():
            if key in SUBCONTO_KEYS:
                model = SUBCONTO_KEYS[key][1]
                try:
                    vid = uuid.UUID(str(val))
                except ValueError:
                    errors.append(f"Rând {i}: {key} invalid")
                    continue
                if not db.scalar(select(model.id).where(model.id == vid, model.organization_id == ctx.organization_id)):
                    errors.append(f"Rând {i}: {key} nu aparține organizației")
            elif key == "grant_id":
                try:
                    vid = uuid.UUID(str(val))
                except ValueError:
                    errors.append(f"Rând {i}: grant_id invalid")
                    continue
                if not db.scalar(select(Grant.id).where(Grant.id == vid, Grant.organization_id == ctx.organization_id)):
                    errors.append(f"Rând {i}: proiectul nu aparține organizației")
            elif key not in ("currency", "currency_amount"):
                errors.append(f"Rând {i}: cheie necunoscută „{key}” în analitică")
        k = (r.account_id, tuple(sorted((r.subconto or {}).items())))
        if k in seen:
            warnings.append(f"Rând {i} ({a.code}): analitică repetată")
        seen.add(k)
        total_d += r.debit
        total_k += r.credit
    if total_d != total_k:
        errors.append(f"Totalul Dt ({total_d}) ≠ totalul Kt ({total_k}): diferență {total_d - total_k}")
    # cifra de control a mijloacelor fixe: sold(123) − sold(124) = sold Kt 341
    def net(prefix_list, side):
        t = Decimal(0)
        for r in body.rows:
            a = accs.get(r.account_id)
            if a and any(a.code == p or a.code.startswith(p + ".") for p in prefix_list):
                t += r.debit if side == "d" else r.credit
        return t
    fa_net = net(["123"], "d") - net(["124"], "k")
    fund = net(["341.3", "3412"], "k")
    if (fa_net or fund) and fa_net != fund:
        warnings.append(f"Cifra de control MF: sold(123) − sold(124) = {fa_net} ≠ sold Kt 341.3 = {fund}")
    if db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == ctx.organization_id, EntryLine.entry_date < body.balance_date)):
        warnings.append("Există înregistrări înainte de data soldurilor — soldurile se vor suprapune peste ele")
    closed = db.scalar(select(AccountingPeriod.id).where(AccountingPeriod.organization_id == ctx.organization_id, AccountingPeriod.is_closed.is_(True),
                       AccountingPeriod.year == body.balance_date.year, AccountingPeriod.month == body.balance_date.month))  # fmt: skip
    if closed:
        errors.append("Perioada datei soldurilor este închisă")
    return {"total_debit": total_d, "total_credit": total_k, "errors": errors, "warnings": warnings, "balanced": total_d == total_k}


@router.get("/opening-balance-entry")
def opening_get(balance_date: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    rows = db.execute(
        select(OpeningBalance, Account.code, Account.name).join(Account, Account.id == OpeningBalance.account_id)
        .where(OpeningBalance.organization_id == ctx.organization_id, OpeningBalance.balance_date == balance_date).order_by(Account.code)
    ).all()  # fmt: skip
    doc = db.scalar(select(Document).where(Document.organization_id == ctx.organization_id, Document.doc_number == MANUAL_NUMBER,
                    Document.doc_date == balance_date, Document.file_name == MANUAL_SOURCE))  # fmt: skip
    return {
        "balance_date": balance_date,
        "posted": bool(doc and doc.is_posted),
        "rows": [{"account_id": str(b.account_id), "account_code": c, "account_name": n, "debit": b.debit or 0, "credit": b.credit or 0,
                  "subconto": b.subconto, "imported_from_1c": b.imported_from_1c} for b, c, n in rows],
    }


@router.post("/opening-balance-entry/check")
def opening_check(body: OpeningIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return _opening_check(db, ctx, body)


@router.put("/opening-balance-entry")
def opening_save(body: OpeningIn, post: bool = False, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Salvează soldurile introduse manual; cu `post=true` le și înregistrează (document „SOLD-INITIAL”, contra 000)."""
    ctx.require(ADMIN_ROLES)
    check = _opening_check(db, ctx, body)
    if post and check["errors"]:
        raise HTTPException(422, "; ".join(check["errors"]))
    db.execute(delete(OpeningBalance).where(OpeningBalance.organization_id == ctx.organization_id, OpeningBalance.balance_date == body.balance_date,
               OpeningBalance.imported_from_1c.is_(False)))  # fmt: skip
    for r in body.rows:
        db.add(OpeningBalance(organization_id=ctx.organization_id, account_id=r.account_id, balance_date=body.balance_date, debit=r.debit,
                              credit=r.credit, subconto=r.subconto, imported_from_1c=False))  # fmt: skip
    db.flush()
    write_audit(db, action="update", entity="opening_balances", entity_id=None, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"date": body.balance_date.isoformat(), "rows": len(body.rows), "posted": post})  # fmt: skip
    result = {"saved": len(body.rows), "posted": False, **check}
    if post:
        result["posted"] = _post_opening(db, ctx, body)
    db.commit()
    return result


def _post_opening(db: Session, ctx: OrgContext, body: OpeningIn) -> bool:
    org = ctx.organization_id
    accounts = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org, Account.code == OFFSET_ACCOUNT_CODE))}
    offset = _offset_account(db, org, accounts)
    lines: list[LineInput] = []
    for r in body.rows:
        net = r.debit - r.credit
        if net == 0:
            continue
        sub = r.subconto or {}
        analytics = []
        for key, (stype, _) in SUBCONTO_KEYS.items():
            if sub.get(key):
                analytics.append(AnalyticsInput("D" if net > 0 else "K", stype, uuid.UUID(str(sub[key]))))
        cur = sub.get("currency")
        lines.append(LineInput(
            debit_account_id=r.account_id if net > 0 else offset.id, credit_account_id=offset.id if net > 0 else r.account_id, amount=abs(net),
            entry_date=body.balance_date, description="Sold inițial", analytics=analytics,
            grant_id=uuid.UUID(str(sub["grant_id"])) if sub.get("grant_id") else None,
            currency=cur, currency_amount=Decimal(str(sub["currency_amount"])) if cur and sub.get("currency_amount") else None,
        ))  # fmt: skip
    doc = db.scalar(select(Document).where(Document.organization_id == org, Document.doc_number == MANUAL_NUMBER, Document.doc_date == body.balance_date,
                    Document.file_name == MANUAL_SOURCE))  # fmt: skip
    if doc is None:
        doc = Document(organization_id=org, type=DocumentType.other, doc_number=MANUAL_NUMBER, doc_date=body.balance_date, file_name=MANUAL_SOURCE, uploaded_by=ctx.user.id)
        db.add(doc)
        db.flush()
    doc.total_amount = sum((x.amount for x in lines), Decimal(0))
    try:
        if lines:
            post_document(db, organization_id=org, document_id=doc.id, lines=lines, user_id=ctx.user.id, rule_refs=["solduri inițiale (introducere manuală)"])
        elif doc.is_posted:
            unpost_document(db, organization_id=org, document_id=doc.id, user_id=ctx.user.id)
    except PostingError as e:
        raise HTTPException(422, str(e)) from None
    return bool(lines)


# ───────────── 3.4 politica contabilă: versiuni (completări) ─────────────

POLICY_FIELDS = {
    "fa_valuation_method": "Evaluarea mijloacelor fixe",
    "grant_recognition": "Recunoașterea granturilor",
    "stock_to_deferred_income": "Stocuri neutilizate → venituri anticipate",
    "stock_valuation": "Evaluarea stocurilor (fifo / mediu / specific)",
    "depreciation_method": "Metoda de amortizare",
    "fa_threshold": "Pragul mijlocului fix (lei)",
}


def _policy_dict(p: AccountingPolicy) -> dict:
    s = p.settings or {}
    return {"valid_from": p.valid_from.isoformat(), "fa_valuation_method": p.fa_valuation_method, "grant_recognition": p.grant_recognition,
            "stock_to_deferred_income": p.stock_to_deferred_income, **{k: s.get(k) for k in ("stock_valuation", "depreciation_method", "fa_threshold")}}  # fmt: skip


@router.get("/accounting-policies/at")
def policy_at(on: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Politica în vigoare la o dată (versiunile sunt pe date, per organizație)."""
    p = db.scalar(select(AccountingPolicy).where(AccountingPolicy.organization_id == ctx.organization_id, AccountingPolicy.valid_from <= on)
                  .order_by(AccountingPolicy.valid_from.desc()).limit(1))  # fmt: skip
    if p is None:
        raise HTTPException(404, "Nu există politică contabilă la această dată")
    return {"id": str(p.id), "fields": POLICY_FIELDS, **_policy_dict(p), "settings": p.settings}


@router.get("/accounting-policies/compare")
def policy_compare(a: uuid.UUID, b: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    rows = [db.scalar(select(AccountingPolicy).where(AccountingPolicy.id == i, AccountingPolicy.organization_id == ctx.organization_id)) for i in (a, b)]
    if None in rows:
        raise HTTPException(404, "Versiunea nu a fost găsită")
    da, db_ = _policy_dict(rows[0]), _policy_dict(rows[1])
    sa_, sb = rows[0].settings or {}, rows[1].settings or {}
    diffs = [{"field": k, "label": POLICY_FIELDS.get(k, k), "a": da.get(k), "b": db_.get(k)} for k in da if k != "valid_from" and da.get(k) != db_.get(k)]
    for k in sorted(set(sa_) | set(sb)):
        if k not in da and sa_.get(k) != sb.get(k):
            diffs.append({"field": k, "label": k, "a": sa_.get(k), "b": sb.get(k)})
    return {"a": da["valid_from"], "b": db_["valid_from"], "differences": diffs}


def _policy_editable(db: Session, ctx: OrgContext, p: AccountingPolicy) -> None:
    used = db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == ctx.organization_id, EntryLine.entry_date >= p.valid_from))
    if used:
        raise HTTPException(409, "Există înregistrări de la data acestei versiuni: creați o versiune nouă, nu o modificați")


@router.delete("/accounting-policies/{policy_id}", status_code=204)
def policy_delete(policy_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    p = db.scalar(select(AccountingPolicy).where(AccountingPolicy.id == policy_id, AccountingPolicy.organization_id == ctx.organization_id))
    if p is None:
        raise HTTPException(404, "Versiunea nu a fost găsită")
    count = db.scalar(select(func.count()).select_from(AccountingPolicy).where(AccountingPolicy.organization_id == ctx.organization_id))
    if count <= 1:
        raise HTTPException(409, "Ultima versiune a politicii nu se șterge")
    _policy_editable(db, ctx, p)
    write_audit(db, action="delete", entity="accounting_policies", entity_id=p.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values={"valid_from": p.valid_from.isoformat()})  # fmt: skip
    db.delete(p)
    db.commit()


_ = datetime  # păstrat pentru extinderi
