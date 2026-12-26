"""Stocuri pe material (regulile contabilului-șef, ONG, OMF 119/2013).

Intrare (act de intrare):
  Dt 21x — Kt 521 (dacă achiziția nu e deja înregistrată prin factură) și, la partea rămasă
  neutilizată în luna procurării, concomitent Dt 537 — Kt 535 (venituri anticipate, analitică pe material).
Casare / decontare (act de consum):
  Dt 716 (proiectul) — Kt 21x și, concomitent, Dt 535 — Kt 616 pentru partea trecută pe 535
  (restul: Dt 537 — Kt 616).
Cifra de control: rulajul contului 616 = rulajul contului 716 pe fiecare proiect.
"""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.core.enums import SubcontoType
from app.documents.models import Document
from app.documents.posting import funding_of
from app.grants.models import Grant
from app.posting.engine import AnalyticsInput, PostingError
from app.posting.models import EntryLine
from app.posting.rules import OperationInput, build_lines
from app.stocks.models import StockDoc, StockDocLine, StockItem
from app.verifications.settings import Config, account_by_code, code_filter

INTAKE = "intake"
WRITEOFF = "writeoff"
DOC_TYPE = {INTAKE: "stock_intake", WRITEOFF: "stock_writeoff"}
PREFIX = {INTAKE: "SI-", WRITEOFF: "SC-"}


def _account(db: Session, organization_id: uuid.UUID, code: str) -> Account:
    acc = account_by_code(db, organization_id, code)
    if acc is None:
        raise PostingError(f"Contul {code} lipsește din planul de conturi")
    return acc


def line_account(db: Session, cfg: Config, sdoc: StockDoc, line: StockDocLine, item: StockItem) -> Account:
    """Contul 21x al rândului: cel ales pe rând, apoi cel al materialului, apoi primul cont de bunuri."""
    account_id = line.account_id or item.account_id
    if not account_id and item.group_id:  # contul grupei de nomenclator (L3)
        from app.depozit.service import item_stock_account

        account_id = item_stock_account(db, item, cfg.codes("stock_accounts")[0])
    acc = db.get(Account, account_id) if account_id else _account(db, sdoc.organization_id, cfg.codes("stock_accounts")[0])
    if acc is None or acc.organization_id != sdoc.organization_id:
        raise PostingError(f"Rândul {line.position + 1}: contul nu aparține organizației")
    allowed = cfg.codes("stock_accounts")
    if not any(acc.code == c or acc.code.startswith(f"{c}.") for c in allowed):
        raise PostingError(
            f"Rândul {line.position + 1}: contul {acc.code} nu e un cont de bunuri materiale ({', '.join(allowed)})"
        )
    return acc


def item_balance(
    db: Session, organization_id: uuid.UUID, item_id: uuid.UUID, on_date: date | None = None, exclude: uuid.UUID | None = None
) -> dict[str, Decimal]:
    """Stocul și partea rămasă pe 535 pentru un material, din documentele înregistrate."""

    def total(kind: str, column) -> Decimal:
        q = (
            select(func.coalesce(func.sum(column), 0))
            .select_from(StockDocLine)
            .join(StockDoc, StockDoc.id == StockDocLine.stock_doc_id)
            .join(Document, Document.id == StockDoc.document_id)
            .where(
                StockDocLine.organization_id == organization_id,
                StockDocLine.stock_item_id == item_id,
                StockDoc.kind == kind,
                Document.is_posted.is_(True),
                Document.deletion_mark.is_not(True),
            )
        )
        if on_date:
            q = q.where(Document.doc_date <= on_date)
        if exclude:
            q = q.where(StockDoc.id != exclude)
        return db.scalar(q)

    amount_in, amount_out = total(INTAKE, StockDocLine.amount), total(WRITEOFF, StockDocLine.amount)
    deferred_in, deferred_out = total(INTAKE, StockDocLine.deferred_amount), total(WRITEOFF, StockDocLine.deferred_amount)
    return {
        "received": amount_in, "written_off": amount_out, "stock": amount_in - amount_out,
        "deferred_received": deferred_in, "deferred_used": deferred_out, "deferred": deferred_in - deferred_out,
    }  # fmt: skip


def _has_intake(db: Session, organization_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(func.count())
            .select_from(StockDocLine)
            .join(StockDoc, StockDoc.id == StockDocLine.stock_doc_id)
            .join(Document, Document.id == StockDoc.document_id)
            .where(
                StockDocLine.organization_id == organization_id, StockDocLine.stock_item_id == item_id,
                StockDoc.kind == INTAKE, Document.is_posted.is_(True),
            )
        )
        > 0
    )  # fmt: skip


def _grant_stock(db: Session, cfg: Config, organization_id: uuid.UUID, grant_id: uuid.UUID, acc: Account, on_date: date, exclude: uuid.UUID | None) -> Decimal:
    base = (EntryLine.organization_id == organization_id, EntryLine.grant_id == grant_id, EntryLine.entry_date <= on_date)
    if exclude:
        base = (*base, EntryLine.document_id != exclude)
    from app.catalogs.subaccounts import family_of

    ids = family_of(db, acc.id)
    total_in = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(*base, EntryLine.debit_account_id.in_(ids)))
    total_out = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(*base, EntryLine.credit_account_id.in_(ids)))
    return total_in - total_out


def _analytics(item: StockItem, side: str, doc: Document | None = None) -> list[AnalyticsInput]:
    out = [AnalyticsInput(side=side, subconto_type=SubcontoType.item, ref_id=item.id)]
    return out


def stock_operations(db: Session, cfg: Config, sdoc: StockDoc, doc: Document, *, persist: bool = False) -> list[OperationInput]:
    """Operațiunile actului. `persist` fixează pe rândurile de casare partea acoperită din 535."""
    oid = sdoc.organization_id
    if doc.doc_date is None:
        raise PostingError("Actul nu are dată")
    if not sdoc.lines:
        raise PostingError("Actul nu are rânduri")
    grant = db.get(Grant, sdoc.grant_id) if sdoc.grant_id else None
    if grant is not None and grant.organization_id != oid:
        raise PostingError("Proiectul nu aparține organizației")
    funding = funding_of(grant) if grant else None
    payables = _account(db, oid, cfg.code("payables"))
    deferred_acc = _account(db, oid, cfg.code("deferred_income"))
    funds_acc = _account(db, oid, cfg.code("special_funds"))
    income_acc = _account(db, oid, cfg.code("income"))
    expense_code = {"special_purpose": "expense", "unrestricted": "unrestricted_expense", "economic": "economic_expense"}
    ops: list[OperationInput] = []
    pending: dict[uuid.UUID, Decimal] = {}  # acoperirea din 535 consumată în același act, pe material
    for line in sdoc.lines:
        item = db.get(StockItem, line.stock_item_id)
        if item is None or item.organization_id != oid:
            raise PostingError(f"Rândul {line.position + 1}: materialul nu aparține organizației")
        acc = line_account(db, cfg, sdoc, line, item)
        common = dict(grant_id=grant.id if grant else None, description=item.name)
        if sdoc.kind == INTAKE:
            if not sdoc.invoice_document_id:
                supplier = (
                    [AnalyticsInput(side="K", subconto_type=SubcontoType.counterparty, ref_id=doc.counterparty_id)]
                    if doc.counterparty_id else []
                )  # fmt: skip
                ops.append(OperationInput(
                    operation="purchase", amount=line.amount, quantity=line.quantity, debit_account_id=acc.id,
                    credit_account_id=payables.id, analytics=_analytics(item, "D") + supplier, **common,
                ))  # fmt: skip
            if line.deferred_amount > 0:
                if grant is None or funding != "special_purpose":
                    raise PostingError("Trecerea pe venituri anticipate cere un proiect cu destinație specială")
                ops.append(OperationInput(
                    operation="deferred_income", amount=line.deferred_amount, debit_account_id=funds_acc.id,
                    credit_account_id=deferred_acc.id, analytics=_analytics(item, "K"), **common,
                ))  # fmt: skip
            continue
        # casare / decontare
        if grant is None:
            raise PostingError("Actul de casare cere proiectul (cheltuiala se ține pe proiecte)")
        if _has_intake(db, oid, item.id):
            have = item_balance(db, oid, item.id, doc.doc_date, exclude=sdoc.id)["stock"]
            if have < line.amount:
                raise PostingError(f"Rândul {line.position + 1}: stocul „{item.name}” ({have}) nu acoperă suma {line.amount}")
        elif _grant_stock(db, cfg, oid, grant.id, acc, doc.doc_date, doc.id) < line.amount:
            raise PostingError(f"Rândul {line.position + 1}: stocul proiectului pe contul {acc.code} nu acoperă suma {line.amount}")
        covered = Decimal(0)
        if funding == "special_purpose":
            available = item_balance(db, oid, item.id, doc.doc_date, exclude=sdoc.id)["deferred"] - pending.get(item.id, Decimal(0))
            covered = max(Decimal(0), min(line.amount, available))
            pending[item.id] = pending.get(item.id, Decimal(0)) + covered
        if persist:
            line.deferred_amount = covered
        expense_acc = _account(db, oid, cfg.code(expense_code[funding]))
        ops.append(OperationInput(
            operation="expense", amount=line.amount, quantity=line.quantity, debit_account_id=expense_acc.id,
            credit_account_id=acc.id, analytics=_analytics(item, "K"), attributes={"funding": funding}, **common,
        ))  # fmt: skip
        if funding != "special_purpose":
            continue
        if line.amount - covered > 0:
            ops.append(OperationInput(
                operation="income_recognition", amount=line.amount - covered, debit_account_id=funds_acc.id,
                credit_account_id=income_acc.id, **common,
            ))  # fmt: skip
        if covered > 0:
            ops.append(OperationInput(
                operation="income_recognition", amount=covered, attributes={"income_from": "deferred"},
                debit_account_id=deferred_acc.id, credit_account_id=income_acc.id,
                analytics=_analytics(item, "D"), **common,
            ))  # fmt: skip
    if not ops:
        raise PostingError("Actul nu generează înregistrări")
    return ops


def build(db: Session, cfg: Config, sdoc: StockDoc, doc: Document, *, persist: bool = False):
    ops = stock_operations(db, cfg, sdoc, doc, persist=persist)
    return build_lines(
        db, organization_id=sdoc.organization_id, document_type=DOC_TYPE[sdoc.kind], doc_date=doc.doc_date, operations=ops
    )


# ───────────────────────── cifra de control 616 = 716 ─────────────────────────


def control_616_716(db: Session, cfg: Config, organization_id: uuid.UUID, date_from: date, date_to: date) -> dict:
    """Rulajul contului 716 (Dt) față de 616 (Kt) pe proiect, în perioadă; diferența se semnalează."""
    expense, income = cfg.code("expense"), cfg.code("income")

    def by_grant(side, code: str) -> dict:
        acc = EntryLine.debit_account_id if side == "D" else EntryLine.credit_account_id
        rows = db.execute(
            select(EntryLine.grant_id, func.sum(EntryLine.amount))
            .join(Account, Account.id == acc)
            .where(
                EntryLine.organization_id == organization_id, EntryLine.entry_date.between(date_from, date_to),
                code_filter(Account.code, code),
            )
            .group_by(EntryLine.grant_id)
        ).all()
        return {g: s for g, s in rows}

    dt716, kt616 = by_grant("D", expense), by_grant("K", income)
    grants = {
        g.id: g for g in db.scalars(select(Grant).where(Grant.organization_id == organization_id, Grant.id.in_([k for k in {*dt716, *kt616} if k])))
    }
    rows = []
    for gid in sorted({*dt716, *kt616}, key=lambda k: (k is None, grants[k].code if k in grants else "")):
        e, i = dt716.get(gid, Decimal(0)), kt616.get(gid, Decimal(0))
        g = grants.get(gid)
        rows.append({
            "grant_id": gid, "grant_code": g.code if g else None, "grant_title": g.title if g else "Fără proiect",
            "expense": e, "income": i, "difference": e - i, "ok": abs(e - i) <= cfg.tolerance,
        })  # fmt: skip
    total_e, total_i = sum((r["expense"] for r in rows), Decimal(0)), sum((r["income"] for r in rows), Decimal(0))
    return {
        "date_from": date_from, "date_to": date_to, "expense_account": expense, "income_account": income,
        "expense": total_e, "income": total_i, "difference": total_e - total_i, "ok": all(r["ok"] for r in rows), "rows": rows,
    }  # fmt: skip
