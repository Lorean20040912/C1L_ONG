"""Pagina unică a facturilor (Vânzări sau Cumpărări): toate facturile din program, oricum au intrat (scanate cu AI,
din e-Factura, introduse de mână), cu starea fiecăreia și numărul pe stări. Doar date locale: portalul e-Factura se
întreabă separat (`/efactura/remote`), ca o eroare a portalului să nu strice pagina."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.catalogs.models import Counterparty
from app.core.db import get_db
from app.core.enums import DocumentStatus, DocumentType
from app.documents.models import Document, Invoice
from app.efactura.models import EfacturaMessage
from app.fix6.models import ScannedFile

router = APIRouter(prefix="/organizations/{organization_id}/invoice-hub", tags=["facturi"])

STATES = {
    "purchase": {"draft": "De verificat", "unposted": "Neînregistrate", "posted": "Înregistrate", "marked": "Marcate pentru ștergere"},
    "sales": {"unposted": "Neînregistrate", "unpaid": "Neachitate", "paid": "Achitate", "cancelled": "Anulate"},
}
SCAN_TYPES = (None, DocumentType.other, DocumentType.invoice, DocumentType.e_invoice, DocumentType.act)
EF_LABEL = {"draft": "ciornă", "sent": "trimisă", "signed": "semnată", "accepted": "acceptată", "rejected": "refuzată"}


def _purchase(db: Session, org, date_from, date_to, q) -> list[dict]:
    has_inv = Invoice.id.is_not(None)  # Invoice e alăturată mai jos
    has_scan = exists().where(ScannedFile.document_id == Document.id)
    query = (select(Document, Counterparty.name, Invoice.series, Invoice.id)
             .outerjoin(Invoice, Invoice.document_id == Document.id)
             .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
             .where(Document.organization_id == org,
                    Document.status != DocumentStatus.rejected,
                    or_(has_inv & Document.type.in_((DocumentType.invoice, DocumentType.e_invoice, DocumentType.act)),
                        has_scan & Invoice.id.is_(None) & or_(Document.type.is_(None), Document.type.in_([t for t in SCAN_TYPES if t])))))  # fmt: skip
    if date_from:
        query = query.where(or_(Document.doc_date >= date_from, Document.doc_date.is_(None) & (Document.created_at >= date_from)))
    if date_to:
        query = query.where(or_(Document.doc_date <= date_to, Document.doc_date.is_(None)))
    if q and q.strip():
        like = f"%{q.strip()}%"
        from app.fix6.scans import split_number

        digits = f"%{split_number(q)[1]}%"  # „EAA1234567” găsește și numărul salvat fără serie
        query = query.where(or_(Document.doc_number.ilike(like), Document.doc_number.ilike(digits), Counterparty.name.ilike(like),
                                Counterparty.idno.ilike(like), Document.file_name.ilike(like)))  # fmt: skip
    rows = db.execute(query.order_by(Document.doc_date.desc().nulls_first(), Document.created_at.desc()).limit(800)).all()
    ids = [d.id for d, *_ in rows]
    from app.fix6.scans import full_number, scan_series

    scan_fields = dict(db.execute(select(ScannedFile.document_id, ScannedFile.ai_fields).where(ScannedFile.document_id.in_(ids))).all()) if ids else {}
    scans = set(scan_fields)
    ef = {m.document_id: m.status for m in db.scalars(select(EfacturaMessage).where(EfacturaMessage.document_id.in_(ids)))} if ids else {}
    out = []
    for d, partner, series, inv_id in rows:
        state = "marked" if d.deletion_mark else ("posted" if d.is_posted else ("unposted" if inv_id else "draft"))
        out.append({
            "id": str(d.id), "number": full_number(series if inv_id else scan_series(scan_fields.get(d.id)), d.doc_number),
            "date": d.doc_date.isoformat() if d.doc_date else None, "partner": partner, "partner_id": str(d.counterparty_id) if d.counterparty_id else None, "total": str(d.total_amount) if d.total_amount is not None else None,
            "currency": d.currency or "MDL", "state": state, "state_label": STATES["purchase"][state],
            "source": "efactura" if d.id in ef else ("scan" if d.id in scans else "manual"),
            "has_file": d.id in scans, "file_name": d.file_name, "is_invoice": inv_id is not None,
            "efactura": EF_LABEL.get(ef.get(d.id) or "", None) if d.id in ef else None,
            "ai_status": d.status.value if d.id in scans else None, "paid_method": d.paid_method,
        })  # fmt: skip
    return out


def _sales(db: Session, ctx: OrgContext, date_from, date_to, q) -> list[dict]:
    from app.sales.router import list_invoices

    items = list_invoices(date_from=date_from, date_to=date_to, counterparty_id=None, kind=None, posted=None, unpaid=None, q=q, ctx=ctx, db=db)
    ids = [i.document_id for i in items]
    ef = {m.document_id: m.status for m in db.scalars(select(EfacturaMessage).where(EfacturaMessage.document_id.in_(ids)))} if ids else {}
    paid = dict(db.execute(select(Document.id, Document.paid_method).where(Document.id.in_(ids))).all()) if ids else {}
    out = []
    for i in items:
        if i.status == "cancelled":
            state = "cancelled"
        elif not i.is_posted:
            state = "unposted"
        else:
            state = "unpaid" if i.kind == "invoice" and i.balance > 0 else "paid"
        out.append({
            "id": str(i.document_id), "number": f"{i.series}{i.number}", "date": i.doc_date.isoformat() if i.doc_date else None,
            "partner": i.counterparty_name, "total": str(i.gross), "currency": i.currency or "MDL", "balance": str(i.balance),
            "state": state, "state_label": STATES["sales"][state], "kind": i.kind, "kind_label": i.kind_label,
            "source": "efactura" if i.document_id in ef else "manual", "has_file": False, "is_invoice": True,
            "efactura": EF_LABEL.get(ef.get(i.document_id) or "", None) if i.document_id in ef else None,
            "paid_method": paid.get(i.document_id),
        })  # fmt: skip
    return out


class PaidIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)
    value: Literal["cash", "transfer"] | None = None


@router.put("/paid-method")
def set_paid_method(body: PaidIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Nota „Achitat: numerar / transfer” pe facturile bifate (și pe cele înregistrate): doar informativă —
    nu schimbă înregistrările, soldul sau starea facturii."""
    from app.audit.service import write_audit
    from app.auth.deps import POSTING_ROLES

    ctx.require(POSTING_ROLES)
    docs = list(db.scalars(select(Document).where(Document.organization_id == ctx.organization_id, Document.id.in_(body.ids))))
    if len(docs) != len(set(body.ids)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unele facturi nu există în această firmă")
    for d in docs:
        if d.paid_method != body.value:
            write_audit(db, action="update", entity="documents", entity_id=d.id, organization_id=ctx.organization_id,
                        user_id=ctx.user.id, old_values={"paid_method": d.paid_method}, new_values={"paid_method": body.value})  # fmt: skip
            d.paid_method = body.value
    db.commit()
    return {"updated": len(docs)}


@router.get("")
def hub(side: str = Query(pattern=r"^(purchase|sales)$"), date_from: date | None = None, date_to: date | None = None,
        q: str | None = None, state: str | None = None, ctx: OrgContext = Depends(get_org_context),
        db: Session = Depends(get_db)) -> dict:  # fmt: skip
    rows = _purchase(db, ctx.organization_id, date_from, date_to, q) if side == "purchase" else _sales(db, ctx, date_from, date_to, q)
    counts = {k: 0 for k in STATES[side]}
    total = Decimal(0)
    for r in rows:
        counts[r["state"]] += 1
    shown = [r for r in rows if (r["state"] == state if state else r["state"] != "marked")]
    for r in shown:
        if r["total"] and r["currency"] == "MDL" and r["state"] != "cancelled":
            total += Decimal(r["total"])
    return {"rows": shown, "counts": counts, "all": len(rows) - counts.get("marked", 0), "states": STATES[side], "total_mdl": str(total)}
