"""Rapoarte standard L7: `/rpt` (catalog), `/rpt/{cod}` (JSON), `.xlsx`, `.pdf`; variante salvate per utilizator.

Rapoartele existente (fișa contului, analiza contului, Cartea mare, TVA) sunt expuse și aici ca tabele,
ca să aibă export Excel / PDF și decriptare uniforme; rutele lor vechi rămân neschimbate.
"""

import uuid
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import OrgContext, get_org_context
from app.core.db import get_db
from app.l7 import builders as b
from app.l7.models import ReportVariant
from app.l7.tabular import XLSX_TYPE, Col, Row, Table, to_pdf, to_xlsx
from app.localtax.reports import build_bij17, build_local_tax, build_tl13
from app.payroll.declarations import build_bass, build_cnam
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}", tags=["rapoarte L7"])


# ───────── adaptoare pentru rapoartele existente ─────────


def build_account_card(db: Session, ctx: OrgContext, q: dict) -> Table:
    from app.reports.accounts_router import _card

    d1, d2 = b.p_period(q)
    acc = b.p_account(db, ctx, q, required=True)
    card = _card(db, ctx, acc.id, d1, d2, b.p_grant(db, ctx, q), b.p_uuid(q, "counterparty_id"))
    cols = [Col("date", "Data", "date", 11), Col("doc", "Document", "text", 16), Col("desc", "Conținut", "text", 40), Col("corr", "Cont corespondent", "text", 14),
            Col("debit", "Debit", "money", 14), Col("credit", "Credit", "money", 14), Col("balance", "Sold", "money", 15)]  # fmt: skip
    t = Table("account-card", f"Fișa contului {card.code}", f"{card.name} · {b.period_text(d1, d2)}", cols, params={k: v for k, v in q.items() if v})
    t.rows.append(Row({"desc": "Sold inițial", "balance": card.opening}, bold=True, subtotal=True))
    for r in card.rows:
        t.rows.append(Row({"date": r.entry_date, "doc": r.doc_number or "", "desc": r.description or "", "corr": r.corresponding_account,
                           "debit": r.debit or None, "credit": r.credit or None, "balance": r.balance},
                          drill={"kind": "document", "document_id": str(r.document_id)}))  # fmt: skip
    t.rows.append(Row({"desc": "Total rulaje / sold final", "debit": card.turnover_debit, "credit": card.turnover_credit, "balance": card.closing}, bold=True, subtotal=True))
    t.totals = {"debit": card.turnover_debit, "credit": card.turnover_credit}
    t.checks = [{"label": "Sold final = sold inițial + Dt − Kt", "ok": card.closing == card.opening + card.turnover_debit - card.turnover_credit,
                 "expected": card.opening + card.turnover_debit - card.turnover_credit, "actual": card.closing}]  # fmt: skip
    return t


def build_account_analysis(db: Session, ctx: OrgContext, q: dict) -> Table:
    from app.reports.accounts_router import account_analysis

    d1, d2 = b.p_period(q)
    acc = b.p_account(db, ctx, q, required=True)
    res = account_analysis(acc.id, d1, d2, b.p_grant(db, ctx, q), b.p_uuid(q, "counterparty_id"), ctx, db)
    cols = [Col("code", "Cont corespondent", "text", 14), Col("name", "Denumire", "text", 40), Col("debit", "Rulaj Dt", "money", 15), Col("credit", "Rulaj Kt", "money", 15)]
    t = Table("account-analysis", f"Analiza contului {res.code}", f"{res.name} · {b.period_text(d1, d2)} · sold inițial {res.opening}", cols, params={k: v for k, v in q.items() if v})
    for r in res.rows:
        t.rows.append(Row({"code": r.code, "name": r.name, "debit": r.debit or None, "credit": r.credit or None},
                          drill={"kind": "account-card", "account_id": str(r.account_id), "date_from": d1.isoformat(), "date_to": d2.isoformat()}))  # fmt: skip
    t.totals = {"debit": res.turnover_debit, "credit": res.turnover_credit}
    t.notes.append(f"Sold final: {res.closing}")
    return t


def build_general_ledger(db: Session, ctx: OrgContext, q: dict) -> Table:
    from app.fix8.ledger import build_ledger

    d1, d2 = b.p_period(q)
    acc = b.p_account(db, ctx, q)
    res = build_ledger(db, ctx, d1.replace(day=1), d2.replace(day=1), acc.id if acc else None, b.p_grant(db, ctx, q))
    cols = [Col("account", "Cont", "text", 28), Col("period", "Perioada", "text", 14), Col("debit", "Rulaj Dt", "money", 15), Col("credit", "Rulaj Kt", "money", 15), Col("balance", "Sold (+Dt / −Kt)", "money", 17)]
    t = Table("general-ledger", "Cartea mare", b.period_text(d1, d2), cols, params={k: v for k, v in q.items() if v})
    for a in res.accounts:
        drill = {"kind": "account-card", "account_id": str(a.account_id), "date_from": d1.isoformat(), "date_to": d2.isoformat()}
        t.rows.append(Row({"account": f"{a.code} {a.name}", "period": "Sold inițial", "balance": a.opening}, bold=True, subtotal=True, drill=drill))
        for m in a.months:
            t.rows.append(Row({"period": f"{m.month:%Y-%m}", "debit": m.debit, "credit": m.credit, "balance": m.balance}, level=1))
        t.rows.append(Row({"period": "Total / sold final", "debit": a.turnover_debit, "credit": a.turnover_credit, "balance": a.closing}, bold=True, subtotal=True))
    t.totals = {"debit": res.total_debit, "credit": res.total_credit}
    return t


def build_vat_full(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Jurnalul TVA (achiziții + vânzări) într-un singur tabel."""
    d1, d2, rep = b._vat_report(db, ctx, q)
    p = b._book("vat", "Jurnalul TVA", "Furnizor", rep.rows, d1, d2, q)
    s = b._book("vat", "", "Cumpărător", rep.sales_rows, d1, d2, q)
    p.rows.insert(0, Row({"cp": "ACHIZIȚII"}, bold=True, subtotal=True))
    p.rows.append(Row({"cp": "VÂNZĂRI"}, bold=True, subtotal=True))
    p.rows += s.rows
    p.rows.append(Row({"cp": "TVA de plătit (+) / de recuperat (−)", "vat": rep.net_vat}, bold=True, subtotal=True))
    p.totals = {"base": rep.base_total, "vat": rep.deductible_vat_total}
    return p


# ───────── registrul ─────────

DATE_PARAMS = ["date_from", "date_to"]
REGISTRY: dict[str, dict] = {
    "osv": {"title": "Balanța de verificare (OSV)", "build": b.build_osv, "params": [*DATE_PARAMS, "group", "grant_id", "currency", "indicator", "prefix", "hide_zero"]},
    "osv-analytics": {"title": "Balanța pe conturi cu analitică", "build": b.build_osv_analytics, "params": [*DATE_PARAMS, "account_id", "subconto_type", "grant_id", "currency", "indicator"]},
    "account-card": {"title": "Fișa contului", "build": build_account_card, "params": [*DATE_PARAMS, "account_id", "grant_id", "counterparty_id"]},
    "account-analysis": {"title": "Analiza contului", "build": build_account_analysis, "params": [*DATE_PARAMS, "account_id", "grant_id", "counterparty_id"]},
    "general-ledger": {"title": "Cartea mare", "build": build_general_ledger, "params": [*DATE_PARAMS, "account_id", "grant_id"]},
    "journal-order": {"title": "Jurnal-ordin", "build": b.build_journal_order, "params": [*DATE_PARAMS, "account_id", "grant_id"]},
    "subconto-statement": {"title": "Extras pe subconto", "build": b.build_subconto_statement, "params": [*DATE_PARAMS, "subconto_type", "q", "ref_id", "account_id", "indicator", "currency"]},
    "document-journal": {"title": "Jurnal de documente", "build": b.build_document_journal, "params": [*DATE_PARAMS, "doc_type", "posted", "counterparty_id", "q"]},
    "vat": {"title": "Jurnalul TVA", "build": build_vat_full, "params": [*DATE_PARAMS, "rate"]},
    "vat-purchases": {"title": "Cartea de achiziții", "build": b.build_vat_purchases, "params": [*DATE_PARAMS, "rate"]},
    "vat-sales": {"title": "Cartea de vânzări", "build": b.build_vat_sales, "params": [*DATE_PARAMS, "rate"]},
    "vat-return": {"title": "Decont TVA", "build": b.build_vat_return, "params": [*DATE_PARAMS, "rate"]},
    "rsf2": {"title": "RSF2 — previzualizare", "build": lambda db, ctx, q: __import__("app.l7.regulated", fromlist=["x"]).build_rsf2(db, ctx, q), "params": ["year"]},
    "ipc21": {"title": "IPC21 — previzualizare", "build": lambda db, ctx, q: __import__("app.l7.regulated", fromlist=["x"]).build_ipc21(db, ctx, q), "params": ["year", "month"]},
    "local-tax": {"title": "Impozit pe bunuri imobiliare (taxe locale)", "build": build_local_tax, "params": ["year", "kind"]},
    "bij17": {"title": "BIJ17 — impozit pe bunuri imobiliare (verificare)", "build": build_bij17, "params": ["year"]},
    "tl13": {"title": "TL13 — taxe locale (verificare)", "build": build_tl13, "params": ["year", "quarter"]},
    "bass": {"title": "Declarația BASS (CNAS)", "build": build_bass, "params": ["year", "month"]},
    "cnam": {"title": "Declarația CNAM", "build": build_cnam, "params": ["year", "month"]},
    "contributions": {"title": "Contribuții CNAS / CNAM și impozit pe salarii", "build": b.build_contributions, "params": ["year"]},
}


def _build(db: Session, ctx: OrgContext, code: str, q: dict) -> Table:
    spec = REGISTRY.get(code)
    if spec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Raport necunoscut")
    return spec["build"](db, ctx, q)


@router.get("/rpt")
def catalog(ctx: OrgContext = Depends(get_org_context)) -> list[dict]:
    return [{"code": c, "title": s["title"], "params": s["params"]} for c, s in REGISTRY.items()]


def _file(content: bytes, media: str, name: str) -> Response:
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/rpt/{code}.xlsx")
def report_xlsx(code: str, request: Request, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    return _file(to_xlsx(_build(db, ctx, code, dict(request.query_params))), XLSX_TYPE, f"{code}.xlsx")


@router.get("/rpt/{code}.pdf")
def report_pdf(code: str, request: Request, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    org = db.get(Organization, ctx.organization_id)
    return _file(to_pdf(_build(db, ctx, code, dict(request.query_params)), org.name if org else ""), "application/pdf", f"{code}.pdf")


@router.get("/rpt/{code}")
def report_json(code: str, request: Request, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return _build(db, ctx, code, dict(request.query_params)).to_json()


# ───────── variante salvate ─────────


class VariantIn(BaseModel):
    report_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    params: dict[str, str] = {}
    is_default: bool = False


class VariantOut(BaseModel):
    id: uuid.UUID
    report_code: str
    name: str
    params: dict
    is_default: bool


def _out(v: ReportVariant) -> VariantOut:
    return VariantOut(id=v.id, report_code=v.report_code, name=v.name, params=v.params or {}, is_default=bool(v.is_default))


@router.get("/saved-report-variants", response_model=list[VariantOut])
def list_variants(report_code: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[VariantOut]:
    stmt = select(ReportVariant).where(ReportVariant.organization_id == ctx.organization_id, ReportVariant.user_id == ctx.user.id).order_by(ReportVariant.name)
    if report_code:
        stmt = stmt.where(ReportVariant.report_code == report_code)
    return [_out(v) for v in db.scalars(stmt)]


@router.put("/saved-report-variants", response_model=VariantOut)
def save_variant(body: VariantIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> VariantOut:
    """Creează sau înlocuiește varianta cu același nume a utilizatorului curent."""
    name = body.name.strip()
    if not name:
        raise b.bad("Numele variantei este obligatoriu")
    v = db.scalar(select(ReportVariant).where(
        ReportVariant.organization_id == ctx.organization_id, ReportVariant.user_id == ctx.user.id,
        ReportVariant.report_code == body.report_code, ReportVariant.name == name))  # fmt: skip
    if v is None:
        v = ReportVariant(organization_id=ctx.organization_id, user_id=ctx.user.id, report_code=body.report_code, name=name)
        db.add(v)
    v.params = body.params
    if body.is_default:
        for o in db.scalars(select(ReportVariant).where(ReportVariant.organization_id == ctx.organization_id, ReportVariant.user_id == ctx.user.id, ReportVariant.report_code == body.report_code)):
            o.is_default = False
    v.is_default = body.is_default
    db.flush()
    write_audit(db, action="save", entity="l7_report_variants", organization_id=ctx.organization_id, user_id=ctx.user.id, entity_id=v.id, new_values={"report": body.report_code, "name": name})
    db.commit()
    return _out(v)


@router.delete("/saved-report-variants/{variant_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_variant(variant_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    v = db.scalar(select(ReportVariant).where(ReportVariant.id == variant_id, ReportVariant.organization_id == ctx.organization_id, ReportVariant.user_id == ctx.user.id))
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Varianta nu a fost găsită")
    db.delete(v)
    db.commit()
