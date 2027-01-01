"""Pagina universală a unei secțiuni (Bancă și casă, Depozit): toate documentele ei într-o listă, cu starea
(neînregistrat / înregistrat / marcat pentru ștergere), numărul pe stări și, pe fiecare rând, ce ecran îl deschide
și pe ce cale se înregistrează. Marcarea și ștergerea definitivă folosesc rutele comune (`/documents/{id}/deletion-mark`,
`/service/marked/delete`)."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.catalogs.models import Counterparty
from app.core.db import get_db
from app.documents.models import Document

router = APIRouter(prefix="/organizations/{organization_id}/doc-hub", tags=["pagini universale"])

STATES = {"unposted": "Neînregistrate", "posted": "Înregistrate", "marked": "Marcate pentru ștergere"}
IN_KINDS = {"bank_receipt", "cash_receipt"}
OUT_KINDS = {"bank_payment", "cash_payment"}  # decontul de avans nu e ieșire de bani: banii au ieșit la plata avansului
STOCK_LABELS = {"intake": "Intrare în stoc", "writeoff": "Casare / decontare din stoc"}


def _base(doc: Document, partner: str | None) -> dict:
    return {
        "id": str(doc.id), "op_id": str(doc.id), "number": doc.doc_number, "date": doc.doc_date.isoformat() if doc.doc_date else None,
        "partner": partner, "partner_id": str(doc.counterparty_id) if doc.counterparty_id else None, "amount": str(doc.total_amount) if doc.total_amount is not None else None,
        "currency": doc.currency or "MDL", "posted": bool(doc.is_posted), "marked": bool(doc.deletion_mark),
        "state": "marked" if doc.deletion_mark else ("posted" if doc.is_posted else "unposted"),
        "delete": "mark",  # mark = la „Marcate pentru ștergere”; direct = se șterge pe loc; None = nu se șterge de aici
    }  # fmt: skip


LIMIT = 3000


def _filters(query, date_from, date_to, q, extra_like=()):
    if date_from:
        query = query.where(Document.doc_date >= date_from)
    if date_to:
        query = query.where(Document.doc_date <= date_to)
    if q and q.strip():
        like = f"%{q.strip()}%"
        from app.fix6.scans import split_number

        digits = f"%{split_number(q)[1]}%"  # „EAA1234567” găsește și numărul salvat fără serie
        query = query.where(or_(Document.doc_number.ilike(like), Document.doc_number.ilike(digits), Counterparty.name.ilike(like),
                                *[c.ilike(like) for c in extra_like]))  # fmt: skip
    return query.order_by(Document.doc_date.desc().nulls_last(), Document.doc_number.desc()).limit(LIMIT + 1)


def _fetch(db: Session, query) -> tuple[list, bool]:
    res = list(db.execute(query))
    return res[:LIMIT], len(res) > LIMIT


def _money(db: Session, org, date_from, date_to, q) -> list[dict]:
    from app.documents.models import PaymentOrder
    from app.treasury.models import TreasuryDoc
    from app.treasury.service import KINDS, OPS

    out = []
    qo = (select(Document, PaymentOrder, Counterparty.name).join(PaymentOrder, PaymentOrder.document_id == Document.id)
          .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id).where(Document.organization_id == org))  # fmt: skip
    res, c1 = _fetch(db, _filters(qo, date_from, date_to, q, (PaymentOrder.purpose, PaymentOrder.beneficiary_name)))
    for d, o, cp in res:
        inc = o.direction.value == "incoming"
        out.append({**_base(d, cp or o.beneficiary_name), "kind": "bank_receipt" if inc else "bank_payment",
                    "kind_label": "Încasare pe cont" if inc else "Plată din cont", "direction": "in" if inc else "out",
                    "purpose": o.purpose, "route": "payment-orders", "print": f"payment-orders/{d.id}/print",
                    "open": {"kind": "payment", "params": {"documentId": str(d.id)}}})  # fmt: skip
    from app.cashfin.models import CashFlowItem

    qt = (select(Document, TreasuryDoc, Counterparty.name, CashFlowItem.name).join(TreasuryDoc, TreasuryDoc.document_id == Document.id)
          .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
          .outerjoin(CashFlowItem, CashFlowItem.id == TreasuryDoc.cash_flow_item_id)
          .where(Document.organization_id == org, TreasuryDoc.kind != "service_act"))  # fmt: skip
    res, c2 = _fetch(db, _filters(qt, date_from, date_to, q, (TreasuryDoc.purpose, TreasuryDoc.payee_name)))
    for d, t, cp, article in res:
        op = OPS.get(t.kind, {}).get(t.operation or "")
        out.append({**_base(d, cp or t.payee_name), "kind": t.kind, "kind_label": KINDS.get(t.kind, "Document bănesc"),
                    "operation": op.label if op else None, "article": article,
                    "direction": "in" if t.kind in IN_KINDS else ("out" if t.kind in OUT_KINDS else "move"),
                    "purpose": t.purpose, "route": "treasury/docs", "print": None,
                    "open": {"kind": "treasury-doc", "params": {"kind": t.kind, "documentId": str(d.id)}}})  # fmt: skip
    return out, c1 or c2


def _stock(db: Session, org, date_from, date_to, q) -> list[dict]:
    from app.depozit.models import DepDoc
    from app.depozit.service import KINDS, PRODUCTION_KINDS
    from app.stocks.models import StockDoc

    out = []
    qs = (select(Document, StockDoc, Counterparty.name).join(StockDoc, StockDoc.document_id == Document.id)
          .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id).where(Document.organization_id == org))  # fmt: skip
    res, c1 = _fetch(db, _filters(qs, date_from, date_to, q))
    for d, s, cp in res:
        out.append({**_base(d, cp), "op_id": str(s.id), "kind": s.kind, "kind_label": STOCK_LABELS.get(s.kind, "Act de stoc"),
                    "direction": "in" if s.kind == "intake" else "out", "purpose": None, "route": "stocks/docs", "print": None,
                    "open": {"kind": "stock-docs", "screen": "Acte de stoc (intrare / casare)", "params": {"documentId": str(d.id)}}})  # fmt: skip
    qd = (select(Document, DepDoc, Counterparty.name).join(DepDoc, DepDoc.document_id == Document.id)
          .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id).where(Document.organization_id == org))  # fmt: skip
    res, c2 = _fetch(db, _filters(qd, date_from, date_to, q))
    for d, x, cp in res:
        screen = "depozit-productie" if x.kind in PRODUCTION_KINDS else ("depozit-omvsd" if x.kind.startswith("omvsd") or x.kind == "waybill" else "depozit-docs")
        out.append({**_base(d, cp), "op_id": str(x.id), "kind": x.kind, "kind_label": KINDS.get(x.kind, ("Act de depozit",))[0], "direction": "move",
                    "purpose": None, "route": "depozit/docs", "print": None, "open": {"kind": screen, "screen": SCREENS[screen], "params": {"documentId": str(d.id)}}})  # fmt: skip
    return out, c1 or c2


def _invoices(db: Session, org, date_from, date_to, q) -> tuple[list[dict], bool]:
    from app.core.enums import DocumentStatus, DocumentType
    from app.documents.models import Invoice
    from app.sales.models import SalesInvoice

    out = []
    qs = (select(Document, SalesInvoice, Counterparty.name).join(SalesInvoice, SalesInvoice.document_id == Document.id)
          .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
          .where(Document.organization_id == org, SalesInvoice.status != "cancelled"))  # anulatele rămân în pagina vânzărilor
    res, c1 = _fetch(db, _filters(qs, date_from, date_to, q))
    for d, si, cp in res:
        out.append({**_base(d, cp), "delete": None if d.is_posted else "direct", "kind": "sales", "kind_label": "Factură de vânzare", "direction": "in", "purpose": None,
                    "route": "sales/invoices", "print": None, "open": {"kind": "sales-invoice", "params": {"documentId": str(d.id)}}})
    qp = (select(Document, Counterparty.name, Invoice.series).join(Invoice, Invoice.document_id == Document.id)
          .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
          .where(Document.organization_id == org, Document.type.in_([DocumentType.invoice, DocumentType.e_invoice, DocumentType.act]),
                 Document.status.is_distinct_from(DocumentStatus.rejected)))  # fmt: skip
    res, c2 = _fetch(db, _filters(qp, date_from, date_to, q))
    for d, cp, series in res:
        num = d.doc_number or ""
        full = f"{series}{num}" if series and num and not num.startswith(series) else d.doc_number
        out.append({**_base(d, cp), "number": full, "kind": "purchase", "kind_label": "Factură de cumpărare", "direction": "out", "purpose": None,
                    "route": "invoices", "print": None, "open": {"kind": "invoice", "params": {"documentId": str(d.id)}}})
    return out, c1 or c2


def _others(db: Session, org, date_from, date_to, q, known: set) -> tuple[list[dict], bool]:
    """Restul documentelor (operații manuale, închiderea lunii, salarii, MF…): se văd și se deschid în Dt/Kt."""
    from app.core.enums import DocumentStatus, DocumentType
    from app.l7.builders import DOC_TYPE_LABELS
    from app.fix6.models import ScannedFile
    from app.storage.arrange import ATTACHED_NOTE

    qo = (select(Document, Counterparty.name).outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
          .where(Document.organization_id == org, Document.type.is_not(None), Document.type != DocumentType.contract,
                 Document.status.is_distinct_from(DocumentStatus.rejected),
                 ~select(ScannedFile.document_id).where(ScannedFile.document_id == Document.id,
                                                        ScannedFile.note.is_distinct_from(ATTACHED_NOTE)).exists()))  # fmt: skip
    res, cut = _fetch(db, _filters(qo, date_from, date_to, q))
    from app.core.db import Base

    ids = [d.id for d, _ in res if d.id not in known]
    real: dict = {}
    for table, label in (("manual_operations", "Operațiune manuală"), ("month_close_runs", "Închiderea lunii"),
                         ("fixed_asset_events", "Document MF"), ("l2_documents", "Document de decontări"),
                         ("l4_documents", "Document de salarii"), ("ffx_documents", "Document de finanțare")):  # fmt: skip
        t = Base.metadata.tables.get(table)
        if t is not None and ids:
            real.update({i: label for i in db.scalars(select(t.c.document_id).where(t.c.document_id.in_(ids)))})
    t = Base.metadata.tables.get("l5_pay_sheet_lines")  # borderoul de plată a salariilor (bancă / casă)
    if t is not None and ids:
        real.update({i: "Borderou de plată a salariilor" for i in db.scalars(select(t.c.payment_document_id).where(t.c.payment_document_id.in_(ids)))})
    out = []
    for d, cp in res:
        if d.id in known or ((d.doc_number or "").startswith("ÎL-") and not d.total_amount and not d.is_posted):
            continue
        label = real.get(d.id) or ("Închiderea lunii" if (d.doc_number or "").startswith("ÎL-") else DOC_TYPE_LABELS.get(d.type.value, "Document"))
        out.append({**_base(d, cp), "delete": None if d.is_posted else "mark", "kind": f"doc:{label}", "kind_label": label,
                    "direction": "move", "purpose": None, "route": None, "print": None,
                    "open": {"kind": "dtkt", "params": {"route": "documents", "documentId": str(d.id)}}})  # fmt: skip
    return out, cut


def _all(db: Session, org, date_from, date_to, q) -> tuple[list[dict], bool]:
    rows, cut = [], False
    for fn in (_invoices, _money, _stock):
        r, c = fn(db, org, date_from, date_to, q)
        rows += r
        cut = cut or c
    r, c = _others(db, org, date_from, date_to, q, {uuid.UUID(x["id"]) for x in rows})
    return rows + r, cut or c


SCREENS = {"depozit-docs": "Acte de depozit", "depozit-omvsd": "OMVSD și transport", "depozit-productie": "Producție"}
AREAS = {"money": _money, "stock": _stock, "all": _all}


@router.get("")
def doc_hub(area: str = Query(pattern=r"^(money|stock|all)$"), date_from: date | None = None, date_to: date | None = None,
            q: str | None = None, state: str | None = None, kind: str | None = None,
            ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:  # fmt: skip
    rows, cut = AREAS[area](db, ctx.organization_id, date_from, date_to, q)
    counts = {k: 0 for k in STATES}
    kinds: dict[str, dict] = {}
    for r in rows:
        counts[r["state"]] += 1
        k = kinds.setdefault(r["kind"], {"label": r["kind_label"], "n": 0})
        k["n"] += 1
    shown = [r for r in rows if (r["state"] == state if state else r["state"] != "marked") and (not kind or r["kind"] == kind)]
    shown.sort(key=lambda r: (r["date"] or "", r["number"] or ""), reverse=True)
    t_in = t_out = Decimal(0)
    for r in shown:
        if r["amount"] and r["currency"] == "MDL" and r["state"] != "marked":
            if r["direction"] == "in":
                t_in += Decimal(r["amount"])
            elif r["direction"] == "out":
                t_out += Decimal(r["amount"])
    return {"rows": shown[:1000], "counts": counts, "all": counts["unposted"] + counts["posted"], "states": STATES,
            "kinds": kinds, "total_in": str(t_in), "total_out": str(t_out), "truncated": cut or len(shown) > 1000}  # fmt: skip
