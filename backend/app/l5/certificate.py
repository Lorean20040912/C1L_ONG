"""Certificat privind salariul (1C: Reports.СправкаПоЗарплате) — pentru bancă, ambasadă, instituții.

Antet: organizația, angajatul, funcția, data angajării, perioada; tabel pe luni: brut, CNAM, impozit, alte rețineri
(popriri, cotizații), net; totaluri. Se generează PDF.
"""

import io
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.l5.models import PaySheet, PaySheetLine
from app.payroll.models import Contract, PayrollEntry, PayrollPeriod, Person
from app.workspaces.models import Organization

MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]


def data(db: Session, org: uuid.UUID, person_id: uuid.UUID, start: date, end: date) -> dict:
    person = db.get(Person, person_id)
    if person is None or person.organization_id != org:
        raise LookupError("Persoana nu există")
    o = db.get(Organization, org)
    contract = db.scalar(select(Contract).where(Contract.person_id == person_id).order_by(Contract.is_main_job.desc(), Contract.start_date))
    key = lambda y, m: y * 100 + m  # noqa: E731
    lo, hi = key(start.year, start.month), key(end.year, end.month)
    rows: dict[tuple[int, int], dict] = {}
    for e, p in db.execute(select(PayrollEntry, PayrollPeriod).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                           .join(Contract, Contract.id == PayrollEntry.contract_id)
                           .where(Contract.person_id == person_id, PayrollPeriod.organization_id == org)):
        if not lo <= key(p.year, p.month) <= hi:
            continue
        r = rows.setdefault((p.year, p.month), {"gross": Decimal(0), "cnam": Decimal(0), "tax": Decimal(0), "other": Decimal(0), "net": Decimal(0)})
        r["gross"] += Decimal(e.gross)
        r["cnam"] += Decimal(e.cnam_employee or 0)
        r["tax"] += Decimal(e.income_tax or 0)
        r["net"] += Decimal(e.net or 0)
    for y, m, g in db.execute(select(PaySheet.year, PaySheet.month, func.sum(PaySheetLine.garnishment)).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
                              .where(PaySheet.organization_id == org, PaySheetLine.person_id == person_id).group_by(PaySheet.year, PaySheet.month)):
        if (y, m) in rows and g:
            rows[(y, m)]["other"] += Decimal(g)
            rows[(y, m)]["net"] -= Decimal(g)
    lines = [{"year": y, "month": m, "label": f"{MONTHS[m - 1]} {y}", **{k: str(v) for k, v in r.items()}} for (y, m), r in sorted(rows.items())]
    totals = {k: str(sum((Decimal(x[k]) for x in lines), Decimal(0))) for k in ("gross", "cnam", "tax", "other", "net")}
    return {"org_name": o.name, "idno": o.idno, "person": person.full_name, "position": contract.position if contract else None,
            "hired": contract.start_date.isoformat() if contract else None, "start": start.isoformat(), "end": end.isoformat(),
            "rows": lines, "totals": totals}


def to_pdf(d: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.l7.tabular import _register_fonts

    font, bold = _register_fonts()
    p = lambda s, f=font, sz=10, al=0: Paragraph(str(s), ParagraphStyle("x", fontName=f, fontSize=sz, leading=sz + 3, alignment=al))  # noqa: E731
    fm = lambda v: f"{Decimal(v):,.2f}".replace(",", " ").replace(".", ",")  # noqa: E731
    dd = lambda s: ".".join(reversed(s.split("-"))) if s else "—"  # noqa: E731
    head = ["Luna", "Salariul calculat", "Prima CNAM", "Impozit pe venit", "Alte rețineri", "Suma netă"]
    rows = [[p(h, bold, 9, 1) for h in head]] + [[r["label"], fm(r["gross"]), fm(r["cnam"]), fm(r["tax"]), fm(r["other"]), fm(r["net"])] for r in d["rows"]]
    t = d["totals"]
    rows.append([p("Total", bold), *[p(fm(t[k]), bold, 10, 2) for k in ("gross", "cnam", "tax", "other", "net")]])
    tbl = Table(rows, colWidths=[34 * mm] + [29 * mm] * 5, repeatRows=1)
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.black), ("FONT", (0, 0), (-1, -1), font, 10),
                             ("ALIGN", (1, 1), (-1, -1), "RIGHT"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee"))]))
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm)
    doc.build([p(d["org_name"], bold, 11), p(f"Cod fiscal: {d['idno']}"), Spacer(1, 10 * mm), p("CERTIFICAT PRIVIND SALARIUL", bold, 14, 1), Spacer(1, 6 * mm),
               p(f"Prin prezentul se confirmă că <b>{d['person']}</b> activează în cadrul {d['org_name']}"
                 + (f" în funcția de {d['position']}" if d["position"] else "") + f" din {dd(d['hired'])}."),
               p(f"Salariul pentru perioada {dd(d['start'])} – {dd(d['end'])} a constituit:"), Spacer(1, 4 * mm), tbl, Spacer(1, 6 * mm),
               p("Certificatul se eliberează pentru a fi prezentat la locul solicitării."), Spacer(1, 14 * mm),
               p("Director ______________________"), Spacer(1, 8 * mm), p("Contabil-șef ______________________        L.Ș.")])
    return buf.getvalue()
