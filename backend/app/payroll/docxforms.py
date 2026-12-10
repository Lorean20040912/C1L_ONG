"""Pontajul (Time sheet pe angajat, modelul cerut de donatori) și borderoul de calcul în Word (.docx), aceleași
date și aceeași așezare ca formularele tipărite, ca să se poată modifica înainte de semnare."""

import io
import re
import uuid
from decimal import Decimal

from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.core.db import get_db
from app.l5 import borderou
from app.payroll import timesheet
from app.payroll.hrdocx import MONTHS, _cell_text, _line, _new, _no_borders, _para, _run, _widths, dd, lei
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/print/docx", tags=["formulare tipărite"])
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

LEGEND = [
    ["1-12 ore (se indică durata concretă a timpului de muncă)", "R – zile de repaus (odihnă)", "Sn – zile de sărbătoare nelucrătoare",
     "Ls – zile libere cu menținerea salariului", "A – absențe"],
    ["C – concediu anual plătit", "Cn – concediu neplătit", "Cs – concediu de studii", "Cm – concediu medical",
     "Cc – concediul de maternitate, concediu pentru îngrijirea copilului, concediu paternal"],
    ["D – deplasare", "Dt – detașare", "Sp – perioada de suspendare a contractului individual de muncă", "Șt – șomaj tehnic", "St – staționare"],
]  # fmt: skip


def _shade(cell, fill: str):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def _tight(table, cm=0.05):
    mar = OxmlElement("w:tblCellMar")
    for side in ("left", "right"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), str(int(cm * 567)))
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    table._tbl.tblPr.append(mar)


def _h(v) -> str:
    return f"{Decimal(str(v)):.2f}"


def _send(doc, name: str) -> Response:
    buf = io.BytesIO()
    doc.save(buf)
    slug = re.sub(r"[^A-Za-z0-9.-]+", "-", name).strip("-")
    return Response(buf.getvalue(), media_type=DOCX, headers={"Content-Disposition": f'attachment; filename="{slug}.docx"'})


# ───────────── pontajul ─────────────


def _ts_page(doc, ts: dict, person: dict, org_name: str, idno: str):
    days = ts["days"]
    n = len(days)
    BLUE, GREY = "C6D9F1", "D9D9D9"
    _line(doc, ["", (org_name, "")], [6, 21.7])
    _line(doc, ["*Cod fiscal", (idno, "")], [6, 21.7])
    _line(doc, ["*TIME SHEET", ""], [6, 21.7])
    _line(doc, ["*Numele, Prenumele angajatului", (person["name"], "")], [6, 21.7])
    period = f"Luna, anul {MONTHS[ts['month'] - 1].capitalize()} {ts['year']}"
    if ts["period_kind"] != "month":
        period += f" ({dd(ts['period_from'])} – {dd(ts['period_to'])})"
    _line(doc, ["*Perioada", (period, "")], [6, 21.7])

    rows = person["rows"]
    blank = max(0, 7 - len(rows))
    day_w = round(min(0.56, 17.2 / n), 3)
    widths = [4.9, 1.15, 1.15] + [day_w] * n + [1.25, 1.15]
    t = doc.add_table(rows=1 + len(rows) + blank + 1, cols=len(widths))
    t.style = "Table Grid"
    _widths(t, widths)
    _tight(t, 0.02)
    head = ["Descrierea", "Număr total de ore lucrătoare", "Număr total de zile lucrătoare", *[str(d["day"]) for d in days],
            "Număr total de ore lucrate", "Număr total de zile lucrate"]  # fmt: skip
    for j, v in enumerate(head):
        c = t.rows[0].cells[j]
        _cell_text(c, v, 6, True, WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.CENTER)
        _shade(c, BLUE if j in (1, 2, len(head) - 2, len(head) - 1) else (GREY if 3 <= j < 3 + n and days[j - 3]["rest"] else "F2F2F2"))

    def body_row(i, values, bold=False):
        for j, v in enumerate(values):
            c = t.rows[i].cells[j]
            _cell_text(c, v, 5 if 3 <= j < 3 + n else 6, bold, WD_ALIGN_PARAGRAPH.LEFT if j == 0 else (WD_ALIGN_PARAGRAPH.RIGHT if j in (1, 2) or j >= 3 + n else WD_ALIGN_PARAGRAPH.CENTER))
            if j in (1, 2, len(values) - 2, len(values) - 1):
                _shade(c, BLUE)
            elif 3 <= j < 3 + n and days[j - 3]["rest"]:
                _shade(c, GREY)

    norm_h = Decimal(rows[0]["norm_hours"]) if rows else Decimal(0)
    norm_d = rows[0]["norm_days"] if rows else 0
    fmt_norm = f"{norm_h:.1f}"
    for i, r in enumerate(rows, 1):
        cells = [(_h(x["h"]) if x.get("h") else x.get("c") or "") for x in r["cells"]]
        body_row(i, [r.get("description") or "", fmt_norm, str(norm_d), *cells, _h(r["totals"]["worked_hours"]), _h(r["totals"]["worked_days"])])
    for i in range(len(rows) + 1, len(rows) + 1 + blank):
        body_row(i, [""] * len(widths))
    per_day = [sum((Decimal(str(r["cells"][k].get("h") or 0)) for r in rows), Decimal(0)) for k in range(n)]
    hours = sum((Decimal(str(r["totals"]["worked_hours"])) for r in rows), Decimal(0))
    worked = {k for r in rows for k, x in enumerate(r["cells"]) if Decimal(str(x.get("h") or 0)) > 0 or x.get("c") in timesheet.WORKED_CODES}
    body_row(len(rows) + 1 + blank, ["Total per zi", fmt_norm, str(norm_d), *[_h(v) for v in per_day], _h(hours), _h(len(worked))], bold=True)

    _para(doc, space_after=4)
    date = dd(ts["doc_date"])
    _line(doc, [f"*Semnătura angajatului: {person['name']}", ("", "")], [9, 6])
    _line(doc, [f"*Data: {date}", ("", "")], [9, 6])
    _line(doc, ["*Aprobat:", ""], [9, 6])
    _line(doc, [f"*Nume, Prenume: {ts.get('approver_name') or ''}", ("", "")], [9, 6])
    _line(doc, [f"*Funcția: {ts.get('approver_position') or ''}", ("", "")], [9, 6])
    _line(doc, [f"*Data: {date}", ("", "")], [9, 6])

    lg = doc.add_table(rows=1, cols=3)
    _no_borders(lg)
    _widths(lg, [9.2, 9.2, 9.3])
    for j, col in enumerate(LEGEND):
        c = lg.rows[0].cells[j]
        p = c.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        if j == 0:
            _run(p, "Notă - cu titlu de recomandare:", 6, True)
            p = c.add_paragraph()
            p.paragraph_format.space_after = Pt(0)
        for k, line in enumerate(col):
            if k:
                p = c.add_paragraph()
                p.paragraph_format.space_after = Pt(0)
            _run(p, line, 6)
    p = _para(doc, space_after=0)
    _run(p, "Notă:", 7, True)
    _para(doc, "Modelul este adaptat situațiilor în care persoana are mai multe implicări simultan/este implicată în două și mai multe proiecte simultan.", 7, True)


@router.get("/timesheet/{timesheet_id}")
def timesheet_docx(timesheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Time sheet pe angajat (o pagină pe angajat), ca formularul tipărit din Tabele de pontaj."""
    ts = timesheet.get_timesheet(timesheet_id, False, ctx=ctx, db=db)
    org = db.get(Organization, ctx.organization_id)
    people: dict = {}
    for r in ts["rows"]:
        people.setdefault(r["person_id"], {"name": r["person_name"], "rows": []})["rows"].append(r)
    doc = _new(landscape=True)
    s = doc.sections[0]
    s.left_margin = s.right_margin = Cm(1)
    s.top_margin = s.bottom_margin = Cm(1)
    for i, p in enumerate(people.values()):
        if i:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        _ts_page(doc, ts, p, org.name, org.idno or "")
    if not people:
        _para(doc, "Pontajul nu are rânduri.")
    return _send(doc, f"time-sheet-{ts['month']:02d}-{ts['year']}-nr-{ts.get('doc_number') or ''}")


# ───────────── borderoul de calcul ─────────────


@router.get("/borderou-calcul/{year}/{month}")
def borderou_docx(year: int, month: int, nr: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Borderoul de calcul ca formularul organizației: Salariu total · CAS 24% · brut · CNAM 9% · impozit 12% · net."""
    d = borderou.build(db, ctx.organization_id, year, month, nr)
    doc = _new(landscape=True)
    _line(doc, ["*Denumirea organizației", (d["org_name"], "")], [5, 9])
    _line(doc, ["*Cod fiscal", (d["idno"] or "", "")], [5, 9])
    _para(doc, space_after=6)
    _para(doc, d["title"], 13, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, d["period"], 10, False, WD_ALIGN_PARAGRAPH.CENTER, 8)
    widths = [1.1, 6, 2.8, 3.6, 2.8, 3.8, 2.9, 3]
    t = doc.add_table(rows=2 + len(d["rows"]) + 1, cols=8)
    t.style = "Table Grid"
    _widths(t, widths)
    head = ["Nr.", "Nume, prenume", "Salariu total", "Contribuții de asigurări sociale obligatorii", "Salariu brut",
            "Prime de asig. oblig. de asist. med achitate de angajat", "Impozit pe venit din salariu", "Salariul net spre plata"]  # fmt: skip
    for j, v in enumerate(head):
        _cell_text(t.rows[0].cells[j], v, 8, False, WD_ALIGN_PARAGRAPH.CENTER)
    for j, v in ((3, "24%"), (5, "9%"), (6, "12%")):
        _cell_text(t.rows[1].cells[j], v, 8, False, WD_ALIGN_PARAGRAPH.CENTER)
    for j in (0, 1, 2, 4, 7):  # celulele de antet pe două rânduri
        t.rows[0].cells[j].merge(t.rows[1].cells[j])
    R = WD_ALIGN_PARAGRAPH.RIGHT
    for i, x in enumerate(d["rows"]):
        cells = t.rows[2 + i].cells
        _cell_text(cells[0], str(i + 1), 9, False, WD_ALIGN_PARAGRAPH.CENTER)
        _run(cells[1].paragraphs[0], x["name"], 9, italic=True)
        for j, v in enumerate((x["cas"] + x["gross"], x["cas"], x["gross"], x["cnam"], x["tax"], x["net"]), 2):
            _cell_text(cells[j], lei(str(v)), 9, False, R)
    tot, cells = d["totals"], t.rows[-1].cells
    _cell_text(cells[1], "TOTAL:", 9, True)
    for j, k in enumerate(("total", "cas", "gross", "cnam", "tax", "net"), 2):
        _cell_text(cells[j], lei(str(tot[k])), 9, True, R)
    _para(doc, space_after=14)
    _line(doc, ["Contabil-șef", ("", "")], [4, 6])
    _para(doc, space_after=6)
    _line(doc, ["Director executiv", ("", ""), "", "L.Ș."], [4, 6, 1, 2])
    return _send(doc, f"borderou-calcul-{month:02d}-{year}")



# ───────────── fluturașii și statul de plată ─────────────


def _kv_table(doc, rows: list[tuple[str, str, bool]], widths=(13.4, 4)):
    t = doc.add_table(rows=len(rows), cols=2)
    t.style = "Table Grid"
    _widths(t, list(widths))
    for i, (label, value, bold) in enumerate(rows):
        _cell_text(t.rows[i].cells[0], label, 8, bold)
        _cell_text(t.rows[i].cells[1], value, 8, bold, WD_ALIGN_PARAGRAPH.RIGHT)
    return t


@router.get("/payslips/{year}/{month}")
def payslips_docx(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Fluturașii lunii (câte unul pe angajat, cu linie de tăiere între ei), ca formularul tipărit."""
    from app.payroll.printforms import payslips

    d = payslips(year, month, ctx=ctx, db=db)
    doc = _new()
    for i, p in enumerate(d["people"]):
        if i:
            _para(doc, "✂ " + "- " * 60, 6, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=6)
        _line(doc, [f"*{d['employer']['name']}", f"FLUTURAȘ (calculul salariului) — {MONTHS[month - 1]} {year}"], [8.7, 8.7])
        _line(doc, [f"Angajat: {p['person_name']}", ""], [12, 5.4])
        t = doc.add_table(rows=1 + len(p["lines"]), cols=6)
        t.style = "Table Grid"
        _widths(t, [3, 5.2, 3.8, 1.2, 1.2, 3])
        for j, v in enumerate(("Calculat", "Contract / funcția", "Perioada", "Zile", "Ore", "Suma")):
            _cell_text(t.rows[0].cells[j], v, 8, True, WD_ALIGN_PARAGRAPH.CENTER)
        for k, ln in enumerate(p["lines"], 1):
            c = t.rows[k].cells
            period = " – ".join(dd(x) for x in ln["period"].split(" – "))
            hours = str(ln.get("worked_hours") or "").replace(".", ",")
            vals = [f"Salariu ({ln['income_code']})", ln["contract"] + (f" — {ln['position']}" if ln.get("position") else ""), period,
                    str(ln.get("worked_days") or ""), hours, lei(ln["gross"])]  # fmt: skip
            for j, v in enumerate(vals):
                _cell_text(c[j], v, 8, False, WD_ALIGN_PARAGRAPH.RIGHT if j == 5 else (WD_ALIGN_PARAGRAPH.CENTER if j in (3, 4) else WD_ALIGN_PARAGRAPH.LEFT))
        rows = []
        for ln in p["lines"]:
            if Decimal(ln.get("sick_benefit") or 0):
                rows.append(("Indemnizație de boală", lei(ln["sick_benefit"]), False))
        withheld = Decimal(p["cnam"]) + Decimal(p["income_tax"])
        rows += [
            ("Total calculat", lei(p["gross"]), True),
            ("Reținut:", "", True),
            ("Prima de asigurare medicală (CNAM)", lei(p["cnam"]), False),
            (f"Impozit pe venit (scutiri acordate: {lei(p['exemptions'])})", lei(p["income_tax"]), False),
            ("Total reținut", lei(str(withheld)), True),
            ("Net de plată", lei(p["net"]), True),
            ("Plătit", lei(p["paid"]), False),
            ("Datoria la sfârșitul lunii", lei(p["to_pay"]), True),
        ]
        _kv_table(doc, rows)
        _para(doc, f"Contribuția CNAS a angajatorului (nu se reține din salariu): {lei(p['cnas_employer'])}", 7, space_after=8)
    if not d["people"]:
        _para(doc, "Nu sunt salarii calculate în luna aleasă.")
    return _send(doc, f"fluturasi-{month:02d}-{year}")


@router.get("/statement/{year}/{month}")
def statement_docx(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Statul de plată (borderoul de calcul detaliat) al lunii, cu coloana pentru semnătură."""
    from app.l5 import reports

    s = reports.statement(db, ctx.organization_id, year, month)
    org = db.get(Organization, ctx.organization_id)
    doc = _new(landscape=True)
    _para(doc, org.name, 10, True, space_after=0)
    _para(doc, f"IDNO {org.idno or ''}", 9, space_after=8)
    _para(doc, "STAT DE PLATĂ (BORDEROU DE CALCUL) A SALARIULUI", 12, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, f"pentru luna {MONTHS[month - 1]} {year}", 9, False, WD_ALIGN_PARAGRAPH.CENTER, 8)
    cols = [("gross", "Calculat (brut)"), ("cnam", "CNAM reținut"), ("income_tax", "Impozit pe venit"), ("net", "Net de plată"),
            ("paid", "Plătit"), ("balance", "Datorie"), ("cnas_employer", "CNAS angajator")]  # fmt: skip
    widths = [0.9, 4.5, 2.8] + [2.1] * len(cols) + [2.2]
    t = doc.add_table(rows=2 + len(s["rows"]), cols=len(widths))
    t.style = "Table Grid"
    _widths(t, widths)
    for j, v in enumerate(["Nr.", "Numele, prenumele", "Subdiviziunea", *[x[1] for x in cols], "Semnătura"]):
        _cell_text(t.rows[0].cells[j], v, 8, True, WD_ALIGN_PARAGRAPH.CENTER)
    R = WD_ALIGN_PARAGRAPH.RIGHT
    for i, r in enumerate(s["rows"], 1):
        c = t.rows[i].cells
        _cell_text(c[0], str(i), 8, False, WD_ALIGN_PARAGRAPH.CENTER)
        _cell_text(c[1], r["person_name"], 8)
        _cell_text(c[2], r.get("department") or "", 8)
        for j, (k, _) in enumerate(cols, 3):
            _cell_text(c[j], lei(str(r[k])), 8, False, R)
    c = t.rows[-1].cells
    _cell_text(c[1], "Total", 8, True)
    for j, (k, _) in enumerate(cols, 3):
        _cell_text(c[j], lei(str(s["totals"][k])), 8, True, R)
    _para(doc, space_after=14)
    _line(doc, ["Conducătorul", ("", ""), "", "Contabil-șef", ("", ""), "", "Casier / a plătit", ("", "")], [2.6, 4.5, 0.8, 2.6, 4.5, 0.8, 3, 4.5])
    return _send(doc, f"stat-de-plata-{month:02d}-{year}")
