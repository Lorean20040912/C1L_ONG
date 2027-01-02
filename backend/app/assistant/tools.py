"""Instrumentele asistentului: citire (doar datele organizației curente) și propuneri de modificare.

Se apelează cu `OrgContext` — același filtru pe organizație ca în restul API-ului. Instrumentele de citire nu scriu
nimic; cele `propose_*` (actions.py) doar verifică și descriu schimbarea, aplicată abia la clicul utilizatorului.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext
from app.catalogs.models import Account, Counterparty
from app.documents.models import Document
from app.posting.models import EntryLine, PostingRule
from app.reports.router import trial_balance

LIMIT = 40

TOOLS: list[dict] = [
    {
        "name": "list_accounts",
        "description": "Caută în planul de conturi al organizației după cod sau denumire.",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}},
    },
    {
        "name": "get_money",
        "description": "Banii de azi pe fiecare cont bancar și casă, totalul în lei, cât ne datorează clienții, cât datorăm furnizorilor și bugetului, "
        "plus clienții care întârzie plata. Pentru întrebări ca „avem bani destui pentru…?”.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "check_client_payments",
        "description": "A plătit clientul? Facturile de vânzare ale unui client (după nume, IDNO sau număr de factură): suma, cât s-a încasat, "
        "cât a rămas, termenul.",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
    {
        "name": "get_trial_balance",
        "description": "Balanța de verificare (OSV) pe perioadă; date în format AAAA-LL-ZZ.",
        "input_schema": {
            "type": "object",
            "properties": {"date_from": {"type": "string"}, "date_to": {"type": "string"}},
            "required": ["date_from", "date_to"],
        },
    },
    {
        "name": "find_documents",
        "description": "Caută documente după număr sau contrapartidă (facturi, ordine de plată).",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}},
    },
    {
        "name": "get_document_entries",
        "description": "Înregistrările Dt/Kt ale unui document.",
        "input_schema": {
            "type": "object",
            "properties": {"document_id": {"type": "string"}},
            "required": ["document_id"],
        },
    },
    {
        "name": "get_invoice",
        "description": "Factura primită cu rândurile ei (număr de rând, denumire, cantitate, preț, cota TVA, suma, felul).",
        "input_schema": {"type": "object", "properties": {"document_id": {"type": "string"}}, "required": ["document_id"]},
    },
    {
        "name": "list_tax_rates",
        "description": (
            "Cotele și sumele fiscale din program, în vigoare azi (TVA, impozit pe venit, CNAS, CNAM, scutiri), cu temeiul. "
            "code: un cuvânt (TVA, impozit, CNAS, CNAM, scutire) sau gol = toate; istoric=true pentru valorile vechi."
        ),
        "input_schema": {"type": "object", "properties": {"code": {"type": "string"}, "istoric": {"type": "boolean"}}},
    },
    {
        "name": "get_settings",
        "description": "Setările organizației folosite în calcule (pragul mijloacelor fixe etc.) și aspectul interfeței utilizatorului.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_fiscal_news",
        "description": "Noutățile fiscale găsite deja (de citit / acceptate / ignorate), cu cotele propuse.",
        "input_schema": {"type": "object", "properties": {"status": {"type": "string", "enum": ["new", "accepted", "dismissed", "all"]}}},
    },
    {
        "name": "search_fiscal_news",
        "description": (
            "Caută pe internet (surse oficiale: SFS, Monitorul Fiscal, MF, legis.md) modificări fiscale noi din Moldova "
            "și le salvează ca noutăți de citit în widgetul „Noutăți fiscale” de pe pagina inițială. Opțional: tema."
        ),
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}},
    },
    {
        "name": "explain_posting_rules",
        "description": "Regulile de înregistrare (Dt/Kt) cu sursa legislativă; filtru opțional după tipul documentului.",
        "input_schema": {"type": "object", "properties": {"document_type": {"type": "string"}}},
    },
]


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _list_accounts(db: Session, ctx: OrgContext, query: str = "", **_: Any) -> dict:
    stmt = select(Account).where(Account.organization_id == ctx.organization_id).order_by(Account.code).limit(LIMIT)
    if query:
        stmt = stmt.where(or_(Account.code.ilike(_like(query)), Account.name.ilike(_like(query))))
    return {"accounts": [{"code": a.code, "name": a.name, "kind": a.account_kind.value} for a in db.scalars(stmt)]}


def _get_trial_balance(db: Session, ctx: OrgContext, date_from: str, date_to: str, **_: Any) -> dict:
    result = trial_balance(date_from=date.fromisoformat(date_from), date_to=date.fromisoformat(date_to), ctx=ctx, db=db)
    rows = [
        {"cont": r.code, "denumire": r.name + (" (total sintetic = suma subconturilor, nu se adună)" if r.synthetic else ""),
         "sold_final_debit": str(r.closing_debit), "sold_final_credit": str(r.closing_credit),
         "rulaj_debit": str(r.turnover_debit), "rulaj_credit": str(r.turnover_credit)}
        for r in result.rows[:LIMIT]
    ]
    return {"rows": rows, "total_conturi": len(result.rows), "totals": {k: str(v) for k, v in result.totals.items()}}


def _find_documents(db: Session, ctx: OrgContext, query: str = "", **_: Any) -> dict:
    stmt = (
        select(Document, Counterparty.name)
        .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
        .where(Document.organization_id == ctx.organization_id)
        .order_by(Document.doc_date.desc().nulls_last())
        .limit(LIMIT)
    )
    if query:
        stmt = stmt.where(or_(Document.doc_number.ilike(_like(query)), Counterparty.name.ilike(_like(query))))
    return {
        "documents": [
            {"id": str(d.id), "tip": d.type.value if d.type else None, "numar": d.doc_number,
             "data": d.doc_date.isoformat() if d.doc_date else None, "suma": str(d.total_amount) if d.total_amount is not None else None,
             "moneda": d.currency, "contrapartida": name, "inregistrat": bool(d.is_posted)}
            for d, name in db.execute(stmt)
        ]
    }


def _get_document_entries(db: Session, ctx: OrgContext, document_id: str, **_: Any) -> dict:
    try:
        doc_id = uuid.UUID(document_id)
    except ValueError:
        return {"error": "Identificator de document invalid"}
    doc = db.scalar(select(Document).where(Document.id == doc_id, Document.organization_id == ctx.organization_id))
    if doc is None:
        return {"error": "Documentul nu a fost găsit"}
    debit, credit = Account.__table__.alias("d"), Account.__table__.alias("k")
    stmt = (
        select(EntryLine.entry_date, debit.c.code, credit.c.code, EntryLine.amount)
        .join(debit, debit.c.id == EntryLine.debit_account_id)
        .join(credit, credit.c.id == EntryLine.credit_account_id)
        .where(EntryLine.document_id == doc.id, EntryLine.organization_id == ctx.organization_id)
        .order_by(EntryLine.line_no)
    )
    return {"entries": [{"data": d.isoformat(), "debit": dt, "credit": kt, "suma": str(a)} for d, dt, kt, a in db.execute(stmt)]}


def _explain_posting_rules(db: Session, ctx: OrgContext, document_type: str = "", **_: Any) -> dict:
    stmt = (
        select(PostingRule)
        .where(
            or_(PostingRule.organization_id.is_(None), PostingRule.organization_id == ctx.organization_id),
            PostingRule.release_id.is_(None),
        )
        .order_by(PostingRule.document_type, PostingRule.operation)
        .limit(LIMIT)
    )
    if document_type:
        stmt = stmt.where(PostingRule.document_type == document_type)
    return {
        "rules": [
            {"document": r.document_type, "operatiune": r.operation, "debit": r.debit_account, "credit": r.credit_account,
             "conditii": r.conditions, "sursa": r.source_ref, "de_la": r.valid_from.isoformat(),
             "pana_la": r.valid_to.isoformat() if r.valid_to else None}
            for r in db.scalars(stmt)
        ]
    }


def _get_invoice(db: Session, ctx: OrgContext, document_id: str, **_: Any) -> dict:
    from app.assistant.actions import ActionError, invoice_view

    try:
        return invoice_view(db, ctx, document_id)
    except ActionError as exc:
        return {"error": str(exc)}


TAX_ALIASES = {"tva": "VAT", "vat": "VAT", "impozit": "INCOME", "venit": "INCOME", "cnas": "CNAS", "cnam": "CNAM",
               "medical": "CNAM", "social": "CNAS", "scutir": "EXEMPTION", "exempt": "EXEMPTION"}  # fmt: skip


def _list_tax_rates(db: Session, ctx: OrgContext, code: str = "", istoric: bool = False, **_: Any) -> dict:
    from datetime import date

    from sqlalchemy import or_

    from app.taxes.models import TaxRate

    stmt = select(TaxRate).order_by(TaxRate.code, TaxRate.valid_from)
    if code:
        key = next((v for k, v in TAX_ALIASES.items() if k in code.lower()), code)
        stmt = stmt.where(TaxRate.code.ilike(_like(key)))
    if not istoric:
        today = date.today()
        stmt = stmt.where(TaxRate.valid_from <= today, or_(TaxRate.valid_to.is_(None), TaxRate.valid_to >= today))
    return {"rates": [{"code": r.code, "applies_to": r.applies_to.value if r.applies_to else None, "value": str(r.value.normalize()),
                       "de_la": r.valid_from.isoformat(), "pana_la": r.valid_to.isoformat() if r.valid_to else None,
                       "temei": r.legal_basis} for r in db.scalars(stmt.limit(80))]}  # fmt: skip


def _get_settings(db: Session, ctx: OrgContext, **_: Any) -> dict:
    from app.assistant.actions import _current_ui
    from app.verifications.settings import load_config

    c = load_config(db, ctx.organization_id)
    return {"fixed_asset_threshold": str(c.fixed_asset_threshold), "stale_receivable_days": c.stale_receivable_days,
            "stale_stock_days": c.stale_stock_days, "tolerance": str(c.tolerance), "ui": _current_ui(db, ctx) or "implicit"}  # fmt: skip


def _list_fiscal_news(db: Session, ctx: OrgContext, status: str = "new", **_: Any) -> dict:
    from app.taxes.models import LegalUpdate

    stmt = select(LegalUpdate).order_by(LegalUpdate.found_at.desc()).limit(20)
    if status and status != "all":
        stmt = stmt.where(LegalUpdate.status == status)
    return {"news": [{"id": str(u.id), "titlu": u.title, "rezumat": u.summary, "de_la": u.effective_from.isoformat() if u.effective_from else None,
                      "sursa": u.source_url, "stare": u.status, "cote_propuse": u.proposed} for u in db.scalars(stmt)]}  # fmt: skip


def _search_fiscal_news(db: Session, ctx: OrgContext, query: str = "", **_: Any) -> dict:
    from app.taxes.news import NewsError, search, store

    try:
        items, sources = search(db, query or None)
    except NewsError as exc:
        return {"error": str(exc)}
    added = store(db, items, ctx.user.id, sources)
    db.commit()
    return {"gasite": len(items), "noi": [{"id": str(u.id), "titlu": u.title, "rezumat": u.summary, "sursa": u.source_url,
                                           "cote_propuse": u.proposed} for u in added],
            "deja_cunoscute": len(items) - len(added)}  # fmt: skip


_HANDLERS = {
    "get_invoice": _get_invoice,
    "list_tax_rates": _list_tax_rates,
    "get_settings": _get_settings,
    "list_fiscal_news": _list_fiscal_news,
    "search_fiscal_news": _search_fiscal_news,
    "list_accounts": _list_accounts,
    "get_trial_balance": _get_trial_balance,
    "find_documents": _find_documents,
    "get_document_entries": _get_document_entries,
    "explain_posting_rules": _explain_posting_rules,
}


def _get_money(db: Session, ctx: OrgContext, **_: Any) -> dict:
    from app.l7.dashboard import dashboard

    d = dashboard(date_to=None, ctx=ctx, db=db)
    keys = ("as_of", "money", "money_total_mdl", "receivables", "payables", "taxes", "late_clients")
    return {k: d[k] for k in keys} | {"money": [{k: m[k] for k in ("code", "name", "currency", "balance")} for m in d["money"]]}


def _check_client_payments(db: Session, ctx: OrgContext, query: str = "", **_: Any) -> dict:
    from app.sales.router import list_invoices

    if not query.strip():
        return {"error": "Spuneți numele clientului, IDNO-ul sau numărul facturii"}
    rows = [i for i in list_invoices(date_from=None, date_to=None, counterparty_id=None, kind=None, posted=True, unpaid=None, q=query, ctx=ctx, db=db) if i.kind == "invoice" and i.status == "active"]
    return {
        "invoices": [{"number": f"{i.series}{i.number}", "date": str(i.doc_date), "due_date": str(i.due_date) if i.due_date else None,
                      "client": i.counterparty_name, "total": str(i.gross), "paid": str(i.paid), "left": str(i.balance)} for i in rows[:LIMIT]],
        "left_total": str(sum((i.balance for i in rows), Decimal(0))),
        "note": "Încasările se leagă de facturi la înregistrarea extrasului bancar (decontări automate).",
    }  # fmt: skip


_HANDLERS["get_money"] = _get_money
_HANDLERS["check_client_payments"] = _check_client_payments


def run_tool(db: Session, ctx: OrgContext, name: str, args: dict) -> dict:
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"error": f"Instrument necunoscut: {name}"}
    try:
        return handler(db, ctx, **args)
    except (TypeError, ValueError) as exc:
        return {"error": f"Parametri invalizi: {exc}"}
    except HTTPException as exc:
        return {"error": str(exc.detail)}
