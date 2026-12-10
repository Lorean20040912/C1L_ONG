"""Borderoul de calcul al salariilor în forma din practică (Excel / PDF): antet cu organizația, coloanele
Salariu total · Contribuții de asigurări sociale · Salariu brut · Prime AMO · Scutire · Impozit · Net, rândul cu cotele,
TOTAL și semnăturile. Datele vin din `period_entries` (același calcul ca statul de plată)."""

import calendar
import io
import uuid
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.payroll.service import period_entries
from app.workspaces.models import Organization

Z = Decimal(0)
MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]
LABELS = {"SAL": "SALARIU", "PL": "ONORARIU", "CONC": "CONCEDIU", "BOALA": "BOALĂ"}
HEAD = ["Nr.", "Nume, prenume", "Salariu total", "Contribuții de asigurări sociale obligatorii", "Salariu brut",
        "Prime de asig. oblig. de asist. med. achitate de angajat", "Impozit pe venit din salariu", "Salariu net spre plată"]


def _q(v) -> Decimal:
    return (Decimal(v or 0)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def build(db: Session, org_id: uuid.UUID, year: int, month: int, number: int | None = None) -> dict:
    org = db.get(Organization, org_id)
    rows = period_entries(db, org_id, year, month)
    per_person: dict = {}
    for r in rows:
        per_person.setdefault(r.person.id, []).append(r)
    out = []
    for lst in sorted(per_person.values(), key=lambda x: x[0].person.full_name):
        for r in lst:
            e = r.entry
            name = r.person.full_name
            if len(lst) > 1:
                name += " " + LABELS.get(e.income_code, e.income_code)
            out.append({
                "name": name, "cas": _q(e.cnas_employer), "gross": _q(e.gross), "cnam": _q(e.cnam_employee),
                "exemption": _q((e.personal_exemption or 0) + (e.dependents_exemption or 0)),
                "tax": _q(e.income_tax), "net": _q(e.net),
            })
    last = calendar.monthrange(year, month)[1]
    keys = ("cas", "gross", "cnam", "exemption", "tax", "net")
    totals = {k: sum((x[k] for x in out), Z) for k in keys}
    totals["total"] = totals["cas"] + totals["gross"]
    return {
        "org_name": org.name, "idno": org.idno, "year": year, "month": month,
        "title": f"BORDEROU DE CALCUL nr.{number or month} din {last:02d}.{month:02d}.{year}",
        "period": f"pentru {MONTHS[month - 1]} {year}", "rows": out, "totals": totals,
    }


def to_xlsx(d: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side

    wb = Workbook()
    ws = wb.active
    ws.title = f"{d['month']:02d}.{d['year']}"
    b, thin = Font(bold=True), Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws["A1"], ws["C1"] = "Denumirea organizației", d["org_name"]
    ws["A3"], ws["C3"] = "Cod fiscal", d["idno"]
    ws.merge_cells("A5:H5"); ws["A5"] = d["title"]; ws["A5"].font = Font(bold=True, size=13); ws["A5"].alignment = Alignment(horizontal="center")  # noqa: E702
    ws.merge_cells("A6:H6"); ws["A6"] = d["period"]; ws["A6"].alignment = Alignment(horizontal="center")  # noqa: E702
    for i, h in enumerate(HEAD):
        c = ws.cell(row=8, column=i + 1, value=h)
        c.font, c.border = b, box
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    for col, v in (("D", Decimal("0.24")), ("F", Decimal("0.09")), ("G", Decimal("0.12"))):
        ws[f"{col}9"] = float(v); ws[f"{col}9"].number_format = "0%"; ws[f"{col}9"].border = box  # noqa: E702
        ws[f"{col}9"].alignment = Alignment(horizontal="center")
    for col in "ABCEH":  # antetul pe două rânduri, ca în formular
        ws[f"{col}9"].border = box
        ws.merge_cells(f"{col}8:{col}9")
    r0 = 10
    for i, x in enumerate(d["rows"]):
        r = r0 + i
        vals = [i + 1, x["name"], f"=D{r}+E{r}", float(x["cas"]), float(x["gross"]), float(x["cnam"]), float(x["tax"]), float(x["net"])]
        for j, v in enumerate(vals):
            c = ws.cell(row=r, column=j + 1, value=v)
            c.border = box
            if j == 0:
                c.alignment = Alignment(horizontal="center")
            if j == 1:
                c.font = Font(italic=True)
            if j >= 2:
                c.number_format = "#,##0.00"
    rt = r0 + len(d["rows"])
    ws.cell(row=rt, column=2, value="TOTAL:").font = b
    ws.cell(row=rt, column=1).border = ws.cell(row=rt, column=2).border = box
    for j, col in enumerate("CDEFGH"):
        c = ws.cell(row=rt, column=3 + j, value=f"=SUM({col}{r0}:{col}{rt - 1})" if d["rows"] else 0)
        c.font, c.border, c.number_format = b, box, "#,##0.00"
    ws.cell(row=rt + 2, column=2, value="Contabil-șef")
    ws.cell(row=rt + 4, column=2, value="Director executiv"); ws.cell(row=rt + 4, column=5, value="L.Ș.")  # noqa: E702
    for r in (rt + 2, rt + 4):
        ws.cell(row=r, column=3).border = ws.cell(row=r, column=4).border = Border(bottom=thin)
    for col, w in zip("ABCDEFGH", (5, 34, 15, 20, 15, 22, 16, 16)):
        ws.column_dimensions[col].width = w
    ws.row_dimensions[8].height = 62
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "8:9"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(d: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.l7.tabular import _register_fonts

    font, bold = _register_fonts()
    p = lambda s, f=font, sz=8, al=0: Paragraph(str(s), ParagraphStyle("x", fontName=f, fontSize=sz, leading=sz + 2, alignment=al))  # noqa: E731
    fm = lambda v: f"{v:,.2f}".replace(",", " ").replace(".", ",")  # noqa: E731
    data = [[p(h, bold, 7, 1) for h in HEAD], ["", "", "", p("24%", font, 7, 1), "", p("9%", font, 7, 1), p("12%", font, 7, 1), ""]]
    for i, x in enumerate(d["rows"]):
        data.append([i + 1, p(x["name"]), fm(x["cas"] + x["gross"]), fm(x["cas"]), fm(x["gross"]), fm(x["cnam"]), fm(x["tax"]), fm(x["net"])])
    t = d["totals"]
    data.append(["", p("TOTAL:", bold), *[p(fm(v), bold, 8, 2) for v in (t["total"], t["cas"], t["gross"], t["cnam"], t["tax"], t["net"])]])
    tbl = Table(data, colWidths=[10 * mm, 60 * mm] + [30 * mm] * 6, repeatRows=2)
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.black), ("FONT", (0, 0), (-1, -1), font, 8),
                             ("ALIGN", (2, 2), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                             ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#eeeeee"))]))
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm)
    doc.build([p(f"Denumirea organizației: {d['org_name']}"), p(f"Cod fiscal: {d['idno']}"), Spacer(1, 6 * mm),
               p(d["title"], bold, 13, 1), p(d["period"], font, 10, 1), Spacer(1, 5 * mm), tbl, Spacer(1, 10 * mm),
               p("Contabil-șef ______________________"), Spacer(1, 6 * mm), p("Director executiv ______________________        L.Ș.")])
    return buf.getvalue()
