"""Statul de plată și borderoul de calcul în Excel (.xlsx): aceleași date ca formularele tipărite, cu formule la
total, ca să se poată verifica și completa în foaia de calcul."""

import io
import re

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.core.db import get_db
from app.l5 import borderou, reports
from app.payroll.hrdocx import MONTHS
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/print/xlsx", tags=["formulare tipărite"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MONEY = "#,##0.00"


def _send(data: bytes, name: str) -> Response:
    slug = re.sub(r"[^A-Za-z0-9.-]+", "-", name).strip("-")
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{slug}.xlsx"'})


@router.get("/borderou-calcul/{year}/{month}")
def borderou_xlsx(year: int, month: int, nr: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Borderoul de calcul: Salariu total · CAS 24% · brut · CNAM 9% · impozit 12% · net, cu formule."""
    return _send(borderou.to_xlsx(borderou.build(db, ctx.organization_id, year, month, nr)), f"borderou-calcul-{month:02d}-{year}")


@router.get("/statement/{year}/{month}")
def statement_xlsx(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Statul de plată al lunii: pe angajat calculat, reținut, net, plătit, datorie, CNAS angajator; total cu =SUM."""
    s = reports.statement(db, ctx.organization_id, year, month)
    org = db.get(Organization, ctx.organization_id)
    cols = [("gross", "Calculat (brut)"), ("cnam", "CNAM reținut"), ("income_tax", "Impozit pe venit"), ("net", "Net de plată"),
            ("paid", "Plătit"), ("garnishment", "Popriri"), ("balance", "Datorie"), ("cnas_employer", "CNAS angajator")]  # fmt: skip
    head = ["Nr.", "Numele, prenumele", "Subdiviziunea", *[c[1] for c in cols], "Semnătura"]
    wb = Workbook()
    ws = wb.active
    ws.title = f"{month:02d}.{year}"
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    bold = Font(bold=True)
    last = chr(ord("A") + len(head) - 1)
    ws["A1"] = org.name
    ws["A1"].font = Font(bold=True, size=11)
    ws["A2"] = f"IDNO {org.idno or ''}"
    ws.merge_cells(f"A4:{last}4")
    ws["A4"] = "STAT DE PLATĂ (BORDEROU DE CALCUL) A SALARIULUI"
    ws["A4"].font = Font(bold=True, size=13)
    ws["A4"].alignment = Alignment(horizontal="center")
    ws.merge_cells(f"A5:{last}5")
    ws["A5"] = f"pentru luna {MONTHS[month - 1]} {year}"
    ws["A5"].alignment = Alignment(horizontal="center")
    hr = 7
    for j, h in enumerate(head, 1):
        c = ws.cell(row=hr, column=j, value=h)
        c.font, c.border = bold, box
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    r0 = hr + 1
    for i, r in enumerate(s["rows"]):
        row = r0 + i
        vals = [i + 1, r["person_name"], r.get("department") or "", *[float(r[k]) for k, _ in cols], ""]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=row, column=j, value=v)
            c.border = box
            if j == 1:
                c.alignment = Alignment(horizontal="center")
            if 4 <= j < 4 + len(cols):
                c.number_format = MONEY
    rt = r0 + len(s["rows"])
    ws.cell(row=rt, column=2, value="Total").font = bold
    for j in range(1, len(head) + 1):
        c = ws.cell(row=rt, column=j)
        c.border = box
        if 4 <= j < 4 + len(cols):
            col = chr(ord("A") + j - 1)
            c.value = f"=SUM({col}{r0}:{col}{rt - 1})" if s["rows"] else 0
            c.font, c.number_format = bold, MONEY
    if len(s["by_department"]) > 1:  # totalurile pe subdiviziuni, ca în stat
        rd = rt + 2
        ws.cell(row=rd, column=2, value="Pe subdiviziuni").font = bold
        for i, d in enumerate(s["by_department"], 1):
            ws.cell(row=rd + i, column=3, value=d["department"]).border = box
            for j, (k, _) in enumerate(cols, 4):
                c = ws.cell(row=rd + i, column=j, value=float(d[k]))
                c.border, c.number_format = box, MONEY
        rt = rd + len(s["by_department"])
    rs = rt + 3
    for col, label in ((2, "Conducătorul ____________________"), (5, "Contabil-șef ____________________"), (9, "Casier / a plătit ____________________")):
        ws.cell(row=rs, column=col, value=label)
    for col, w in zip("ABCDEFGHIJKL", (5, 30, 18, 13, 12, 12, 13, 12, 11, 12, 13, 16)):
        ws.column_dimensions[col].width = w
    ws.row_dimensions[hr].height = 32
    ws.freeze_panes = ws.cell(row=r0, column=3)
    ws.print_title_rows = f"{hr}:{hr}"
    ps = ws.page_setup
    ps.orientation, ps.paperSize = "landscape", ws.PAPERSIZE_A4
    ps.fitToWidth, ps.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    buf = io.BytesIO()
    wb.save(buf)
    return _send(buf.getvalue(), f"stat-de-plata-{month:02d}-{year}")
