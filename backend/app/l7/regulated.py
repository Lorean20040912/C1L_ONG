"""Previzualizare și PDF pentru raportarea reglementată (IPC21, RSF2, ONG17, 5-CON) cu sume de control.

PDF-ul este o ieșire de verificare / tipar; fișierul depus rămâne XML-ul formularului.
"""

import hashlib
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.l7 import builders as b
from app.l7.tabular import Col, Row, Table, to_pdf
from app.regulated import export, rsf2
from app.regulated.models import TaxReport
from app.regulated.router import _audit_export, _report, report_out
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/reports", tags=["raportare reglementată L7"])
ZERO = Decimal(0)


def fingerprint(items: list[tuple[str, object]]) -> str:
    """Amprenta valorilor (SHA-256 pe „cod=valoare”, sortat): se compară între previzualizare și fișierul depus."""
    text = ";".join(f"{k}={v}" for k, v in sorted(items))
    return hashlib.sha256(text.encode()).hexdigest()[:16].upper()


def tax_report_table(db: Session, ctx: OrgContext, report: TaxReport) -> Table:
    out = report_out(db, report)
    cols = [Col("code", "Rând", "text", 8), Col("label", "Indicator", "text", 60), Col("value", "Valoare", "money", 17), Col("calc", "Calculat", "money", 17), Col("manual", "Ajustat manual", "text", 12)]
    t = Table(f"tax-report:{out.code}", f"{out.code} — {out.title}", f"{out.period_from:%d.%m.%Y} – {out.period_to:%d.%m.%Y} · versiunea formularului {out.form_version} · stare: {out.status.value}", cols)
    total = ZERO
    for r in out.rows:
        t.rows.append(Row({"code": r.code, "label": r.label, "value": None if r.informative and not r.value else r.value, "calc": r.calculated if r.has_formula else None, "manual": "da" if r.overridden else ""},
                          level=min(r.indent, 3), bold=r.has_formula and not r.indent,
                          drill={"kind": "tax-cell", "report_id": str(out.id), "code": r.code} if not r.informative else None))  # fmt: skip
        if not r.informative and not r.has_formula:
            total += r.value
    errors = [c for c in out.checks if c.get("severity") == "error"]
    warnings = [c for c in out.checks if c.get("severity") != "error"]
    t.checks = [{"label": c.get("message") or f"Celula {c.get('cell')}", "ok": False, "expected": None, "actual": None} for c in errors]
    t.checks += [{"label": "Avertisment: " + (c.get("message") or ""), "ok": True, "expected": None, "actual": None} for c in warnings]
    if not errors:
        t.checks.insert(0, {"label": "Verificările formularului: fără erori", "ok": True, "expected": None, "actual": None})
    items = [(r.code, r.value) for r in out.rows if not r.informative]
    t.checks.append({"label": f"Suma valorilor introduse (fără totaluri) · amprentă {fingerprint(items)}", "ok": True, "expected": total, "actual": total})
    t.notes.append(f"Amprentă de control a valorilor: {fingerprint(items)} · rânduri: {len(items)}")
    return t


def build_rsf2(db: Session, ctx: OrgContext, q: dict) -> Table:
    try:
        year = int(q.get("year") or 0)
    except ValueError:
        year = 0
    if not 2000 <= year <= 2100:
        raise b.bad("Anul nu este valid")
    org = db.get(Organization, ctx.organization_id)
    prev = rsf2.preview(rsf2.compute(db, org, year))
    cols = [Col("section", "Anexa", "text", 26), Col("code", "Rând", "text", 8), Col("label", "Indicator", "text", 50),
            Col("v0", "Coloana 1", "money", 16), Col("v1", "Coloana 2", "money", 16), Col("v2", "Coloana 3", "money", 16), Col("v3", "Coloana 4", "money", 16)]  # fmt: skip
    t = Table("rsf2", f"RSF2 — situații financiare {year}", "Anexa 1 (bilanț), Anexa 2 (venituri și cheltuieli), Anexa 3 (surse de finanțare)", cols, params={k: v for k, v in q.items() if v})
    items = []
    for sec in prev["sections"]:
        t.rows.append(Row({"section": sec["title"], "label": " | ".join(sec["columns"])}, bold=True, subtotal=True))
        for r in sec["rows"]:
            vals = list(r["values"]) + [None] * (4 - len(r["values"]))
            t.rows.append(Row({"code": r["code"], "label": r["label"], **{f"v{i}": vals[i] for i in range(4)}}, level=1))
            items += [(f"{sec['id']}:{r['code']}:{i}", v) for i, v in enumerate(r["values"])]
    t.checks = [{"label": c["message"], "ok": bool(c["ok"]), "expected": c.get("expected"), "actual": c.get("actual")} for c in prev.get("checks", [])]
    t.notes.append(f"Amprentă de control a valorilor: {fingerprint(items)}")
    return t


def build_ipc21(db: Session, ctx: OrgContext, q: dict) -> Table:
    from app.payroll import ipc21

    try:
        year, month = int(q.get("year") or 0), int(q.get("month") or 0)
    except ValueError:
        year = month = 0
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise b.bad("Indicați anul și luna (1–12)")
    r = ipc21.build(db, ctx.organization_id, year, month)
    cols = [Col("row", "Rând", "text", 8), Col("code", "Cod venit", "text", 10), Col("title", "Denumire", "text", 52), Col("c4", "Venit calculat (c.4)", "money", 18), Col("c5", "Impozit reținut (c.5)", "money", 18), Col("c6", "CNAM (c.6)", "money", 15)]
    t = Table("ipc21", f"IPC21 — {month:02d}.{year}", "Tabelul 1 (venituri și impozit), Tabelul 2 (CNAS pe tarife) în sumele de control", cols, params={k: v for k, v in q.items() if v})
    for x in r.table1:
        if x.c4 or x.c5 or x.c6:
            t.rows.append(Row({"row": x.row, "code": x.code, "title": x.title, "c4": x.c4, "c5": x.c5, "c6": x.c6}))
    t.rows.append(Row({"row": r.total.row, "title": "TOTAL", "c4": r.total.c4, "c5": r.total.c5, "c6": r.total.c6}, bold=True, subtotal=True))
    for tf in r.tariffs:
        t.rows.append(Row({"title": f"CNAS — {tf['row']}", "c4": tf["c9"], "c5": tf["c11"]}, level=1))
    t.checks = [{"label": "Cifra de control a impozitului (Tabelul 1)", "ok": r.control_sum == 0, "expected": ZERO, "actual": r.control_sum}]
    t.checks += [{"label": e, "ok": False, "expected": None, "actual": None} for e in r.errors]
    t.notes.append(f"Amprentă de control: {fingerprint([(x.code, x.c5) for x in r.table1])}")
    return t


@router.get("/tax-reports/{report_id}/preview")
def tax_report_preview(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return tax_report_table(db, ctx, _report(db, ctx, report_id)).to_json()


@router.get("/tax-reports/{report_id}/export.pdf")
def tax_report_pdf(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    ctx.require(POSTING_ROLES)
    report = _report(db, ctx, report_id)
    org = db.get(Organization, ctx.organization_id)
    content = to_pdf(tax_report_table(db, ctx, report), org.name if org else "")
    out = report_out(db, report)
    _audit_export(db, ctx, out, "pdf")
    return Response(content, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{export.file_name(out)}.pdf"'})
