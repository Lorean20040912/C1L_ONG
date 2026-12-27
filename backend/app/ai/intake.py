"""Verificarea rândurilor unei facturi primite, comună pentru toate sursele (e-Factura, scan, Google Drive, mape
locale): felul fiecărui rând cu motivul și contul, gruparea aleasă (pe poziții / pe cotă TVA / pe fel și cotă TVA) și
cum va arăta factura în program — înainte de a o prelua."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.core.db import get_db

router = APIRouter(prefix="/organizations/{organization_id}/invoice-plan", tags=["facturi primite"])


def rows_to_fields(rows: list[dict], kinds: dict | None = None) -> dict:
    """Rândurile e-Factura (name, quantity, unit_price fără TVA, vat_rate, net, total) → rândurile planului."""
    kinds = {str(k): v for k, v in (kinds or {}).items()}
    out = []
    for i, r in enumerate(rows):
        line = {"description": r.get("name") or r.get("description") or f"Rândul {i + 1}", "quantity": r.get("quantity"),
                "unit": r.get("unit"), "unit_price": r.get("unit_price"), "vat_rate": r.get("vat_rate"),
                "net_amount": r.get("net"), "gross_amount": r.get("total")}  # fmt: skip
        if kinds.get(str(i)):
            line["kind_set"] = kinds[str(i)]
        out.append(line)
    return {"lines": out}


def kind_accounts(db: Session, org_id: uuid.UUID) -> dict[str, str]:
    """Felul → contul din planul de conturi al firmei (subcontul implicit, dacă există)."""
    from app.ai.classify import ACCOUNT_KIND
    from app.catalogs.models import Account
    from app.catalogs.subaccounts import DEFAULT_SUB

    codes = set(db.scalars(select(Account.code).where(Account.organization_id == org_id)))
    return {kind: (DEFAULT_SUB[base] if DEFAULT_SUB.get(base) in codes else base) for base, kind in ACCOUNT_KIND.items()}


def plan_view(db: Session, org_id: uuid.UUID, fields: dict, total: Decimal | None, on: date | None, group: str = "lines",
              **opts) -> dict:  # fmt: skip
    from app.ai.classify import LABELS
    from app.ai.invoice_lines import build_plan
    from app.fix6.scans import _known_items, _org_catering, _org_context

    raw = [r for r in (fields.get("lines") or []) if isinstance(r, dict)]
    if total is None:
        total = sum((Decimal(str(r.get("gross_amount") or r.get("net_amount") or 0)) for r in raw), Decimal(0))
    payer, threshold, trade = _org_context(db, org_id, on or date.today())
    known, _ = _known_items(db, org_id)
    acc = kind_accounts(db, org_id)
    opts.setdefault("catering", _org_catering(db, org_id, on or date.today()))
    base = build_plan(fields, Decimal(total), payer=payer, threshold=threshold, trade=trade, known=known, **opts)
    lines = [{"index": pl.src, "kind": pl.kind, "label": LABELS[pl.kind], "reason": pl.reason, "confidence": pl.confidence,
              "chosen": bool(raw[pl.src].get("kind_set")), "account": acc.get(pl.kind), "amount": str(pl.amount)}
             for pl in base.lines if pl.src is not None and pl.src < len(raw)]  # fmt: skip
    out = base
    if group != "lines":
        out = build_plan(fields, Decimal(total), payer=payer, threshold=threshold, trade=trade, known=known, group=group, **opts)
    grouped = [{"description": pl.description, "vat_rate": str(pl.vat_rate) if pl.vat_rate is not None else None,
                "amount": str(pl.amount), "kind": pl.kind, "label": LABELS[pl.kind], "account": acc.get(pl.kind)}
               for pl in out.lines]  # fmt: skip
    return {"lines": lines, "grouped": grouped, "warnings": out.warnings, "group": group, "trade": trade,
            "threshold": str(threshold)}  # fmt: skip


class PlanIn(BaseModel):
    rows: list[dict] = Field(min_length=1, max_length=500)  # ca în lista e-Factura: name, quantity, unit_price, vat_rate, net, total
    kinds: dict[str, str] = Field(default_factory=dict)  # indicele rândului → felul ales
    doc_date: date | None = None
    group: str = Field(default="lines", pattern=r"^(lines|vat|kind)$")


@router.post("")
def plan(body: PlanIn, organization_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Planul unei facturi încă nepreluate (de exemplu din e-Factura): felul rândurilor și gruparea, fără să scrie nimic."""
    return plan_view(db, ctx.organization_id, rows_to_fields(body.rows, body.kinds), None, body.doc_date, body.group)
