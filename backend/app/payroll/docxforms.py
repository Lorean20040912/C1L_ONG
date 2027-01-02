"""Pontajul (Time sheet pe angajat, modelul cerut de donatori) și borderoul de calcul în Word (.docx), aceleași
date și aceeași așezare ca formularele tipărite, ca să se poată modifica înainte de semnare."""

import io
import uuid
from decimal import Decimal

from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.core.db import get_db
from app.core.xlsx import slug as xlsx_slug
from app.l5 import borderou
from app.payroll import hrprints, printforms, schedule, timesheet
from app.payroll.hrdocx import MONTHS, _cell_text, _line, _new, _no_borders, _para, _run, _widths, dd, lei, long
from app.payroll.models import Person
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
    slug = xlsx_slug(name)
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


# ───────────── fișa personală (Anexa nr. 8) ─────────────

ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]


def _card_page(doc, c: dict):
    p = _para(doc, "Anexa nr. 8 la Regulamentul cu privire la reținerea impozitului pe venit din salariu și din alte plăți efectuate de "
              "către patron în folosul angajatului, precum și din plățile achitate în folosul persoanelor fizice care nu practică "
              "activitate de întreprinzător", 6, False, WD_ALIGN_PARAGRAPH.RIGHT, 6)
    p.paragraph_format.left_indent = Cm(14)
    _para(doc, "FIȘA PERSONALĂ", 12, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, f"de evidență a veniturilor sub formă de salariu și alte plăți, efectuate de către patron în folosul angajatului, pe anul "
               f"{c['year']}, precum și a impozitului pe venit reținut din aceste plăți", 8, False, WD_ALIGN_PARAGRAPH.CENTER, 2)
    _para(doc, "în lei", 7, False, WD_ALIGN_PARAGRAPH.RIGHT, 2)

    def kv(title: str, rows: list[tuple[str, str]]):
        _para(doc, title, 8, True, space_after=1)
        t = doc.add_table(rows=len(rows), cols=2)
        t.style = "Table Grid"
        _widths(t, [11, 14.7])
        for i, (k, v) in enumerate(rows):
            _cell_text(t.rows[i].cells[0], k, 7)
            _cell_text(t.rows[i].cells[1], v, 7, True)

    e = c["employee"]
    kv("1. Date generale privind patronul", [("1.1. Denumirea patronului", c["employer"]["name"]), ("1.2. Codul fiscal al patronului", c["employer"]["idno"] or ""),
                                              ("1.3. Denumirea patronului reorganizat", ""), ("1.4. Codul fiscal al patronului reorganizat", "")])  # fmt: skip
    kv("2. Date generale privind angajatul", [("2.1. Numele și prenumele", e["name"]), ("2.2. Codul fiscal", e["idnp"] or ""), ("2.3. Domiciliul permanent", ""),
                                               ("2.4. Codul fiscal al soțului (soției)", ""), ("2.5. Data angajării la serviciu", dd(e["hired"])),
                                               ("2.6. Data concedierii din serviciu", dd(e["dismissed"])), ("2.7. Data restabilirii la serviciu", "")])  # fmt: skip
    _para(doc, "3. Suma restanței la plățile salariale pentru anul precedent: ____________", 8, True, space_after=1)
    _para(doc, "4. Informația privind suma scutirilor care se acordă conform legislației pentru anul curent", 8, True, space_after=1)
    claims = [[dd(x["date"]), x["kind"] + (f" ({x['dependents']} pers.)" if x["dependents"] else "")] for x in c["claims"]] or [["—", ""]]
    t = doc.add_table(rows=1 + len(claims), cols=2)
    t.style = "Table Grid"
    _widths(t, [8, 17.7])
    for i, r in enumerate([["Data prezentării Cererii privind acordarea scutirii", "Scutirea"], *claims]):
        for j, v in enumerate(r):
            _cell_text(t.rows[i].cells[j], v, 7, i == 0, WD_ALIGN_PARAGRAPH.CENTER if i == 0 or j == 0 else WD_ALIGN_PARAGRAPH.LEFT)
    _para(doc, "5. Suma scutirilor aferentă fiecărei luni a anului curent", 8, True, space_after=1)
    t = doc.add_table(rows=2, cols=13)
    t.style = "Table Grid"
    _widths(t, [4.1] + [1.8] * 12)
    _cell_text(t.rows[0].cells[0], "Lunile anului fiscal", 7, True)
    _cell_text(t.rows[1].cells[0], "Suma lunară a scutirilor", 7)
    for j in range(12):
        _cell_text(t.rows[0].cells[j + 1], ROMAN[j], 7, True, WD_ALIGN_PARAGRAPH.CENTER)
        v = c["monthly_exemptions"][j]
        _cell_text(t.rows[1].cells[j + 1], lei(v) if v and Decimal(v) else "", 6, False, WD_ALIGN_PARAGRAPH.RIGHT)
    _para(doc, f"6. Suma totală a scutirilor pentru anul curent: {lei(c['total_exemptions'])}", 8, True, space_after=1)
    _para(doc, "7. Suma restanței la plățile salariale la finele anului curent: ____________", 8, True, space_after=1)
    head = ["Data efectuării plății în folosul angajatului", "Suma venitului îndreptat spre achitare — curentă",
            "Suma venitului — cumulativ de la începutul perioadei fiscale", "Numărul de luni", "Suma scutirilor",
            "Suma venitului cumulativ de la care se determină primele de asigurare obligatorie de asistență medicală",
            "Prime de asigurare obligatorie de asistență medicală", "Venitul impozabil", "Impozitul calculat din venitul impozabil",
            "Impozitul pe venit aferent reținerii / restituirii (+/−)"]  # fmt: skip
    rows = c["rows"]
    t = doc.add_table(rows=2 + len(rows) + (1 if rows else 0), cols=10)
    t.style = "Table Grid"
    _widths(t, [2.2, 2.6, 2.8, 1.5, 2.3, 3.6, 2.8, 2.6, 2.7, 2.6])
    _tight(t)
    R, C = WD_ALIGN_PARAGRAPH.RIGHT, WD_ALIGN_PARAGRAPH.CENTER
    for j, v in enumerate(head):
        _cell_text(t.rows[0].cells[j], v, 6, True, C)
        _cell_text(t.rows[1].cells[j], f"7.{j + 1}", 6, True, C)
    for i, r in enumerate(rows, 2):
        vals = [dd(r["date"]), lei(r["income"]), lei(r["income_cum"]), str(r["months"]), lei(r["exemptions"]) if Decimal(r["exemptions"]) else "",
                lei(r["cnam_base_cum"]), lei(r["cnam_cum"]), lei(r["taxable_cum"]), lei(r["tax_cum"]), lei(r["tax"])]  # fmt: skip
        for j, v in enumerate(vals):
            _cell_text(t.rows[i].cells[j], v, 7, False, C if j in (0, 3) else R)
    if rows:
        last = rows[-1]
        vals = ["Total", lei(last["income_cum"]), "", "", lei(c["total_exemptions"]), "", lei(last["cnam_cum"]), lei(last["taxable_cum"]),
                lei(last["tax_cum"]), lei(last["tax_cum"])]  # fmt: skip
        for j, v in enumerate(vals):
            _cell_text(t.rows[-1].cells[j], v, 7, True, WD_ALIGN_PARAGRAPH.LEFT if j == 0 else R)
    _para(doc, space_after=10)
    _line(doc, ["Contabil-șef", ("", "(semnătura)"), "", "Data întocmirii", ("", "")], [3, 6, 2, 3, 5])


@router.get("/personal-card/{year}")
def personal_card_docx(year: int, person_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Fișa personală (Anexa nr. 8) în Word: a unui angajat sau a tuturor cu salariu calculat în an."""
    if person_id:
        cards = [printforms.personal_card(person_id, year, ctx=ctx, db=db)]
    else:
        ids = db.scalars(select(Person.id).where(Person.organization_id == ctx.organization_id).order_by(Person.full_name))
        cards = [c for c in (printforms.personal_card(i, year, ctx=ctx, db=db) for i in ids) if c["rows"]]
        if not cards:
            raise HTTPException(404, f"Nu sunt salarii calculate pe {year}.")
    doc = _new(landscape=True)
    s = doc.sections[0]
    s.left_margin = s.right_margin = Cm(1)
    s.top_margin = s.bottom_margin = Cm(1)
    for i, c in enumerate(cards):
        if i:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        _card_page(doc, c)
    name = cards[0]["employee"]["name"] if person_id else "toti"
    return _send(doc, f"fisa-personala-{name}-{year}")


# ───────────── tabelul de pontaj sumar ─────────────


@router.get("/timesheet-summary/{timesheet_id}")
def timesheet_summary_docx(timesheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Tabelul de evidență a timpului de lucru (toți angajații pe o foaie, luna în două rânduri), ca tiparul sumar."""
    ts = timesheet.get_timesheet(timesheet_id, False, ctx=ctx, db=db)
    org = db.get(Organization, ctx.organization_id)
    doc = _new(landscape=True)
    s = doc.sections[0]
    s.left_margin = s.right_margin = Cm(1)
    s.top_margin = s.bottom_margin = Cm(1)
    days = ts["days"]
    half = (len(days) + 1) // 2
    parts = [days[:half], days[half:]]
    hd = doc.add_table(rows=1, cols=2)
    _no_borders(hd)
    _widths(hd, [15, 12.7])
    left = f"{org.name}\nCod fiscal {org.idno or ''}"
    if ts.get("grant_code"):
        left += f"\nProiectul: {ts['grant_code']} {ts.get('grant_title') or ''}"
    _cell_text(hd.rows[0].cells[0], left, 9, True)
    _cell_text(hd.rows[0].cells[1], f"Nr. {ts.get('doc_number') or ''} din {dd(ts['doc_date'])}", 9, False, WD_ALIGN_PARAGRAPH.RIGHT)
    _para(doc, "TABEL DE EVIDENȚĂ A TIMPULUI DE LUCRU", 12, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    per = f"pentru luna {MONTHS[ts['month'] - 1]} {ts['year']}" if ts["period_kind"] == "month" else f"pentru perioada {dd(ts['period_from'])} – {dd(ts['period_to'])}"
    _para(doc, per, 9, False, WD_ALIGN_PARAGRAPH.CENTER, 6)
    widths = [0.8, 4.6, 2.4] + [0.95] * half + [1.3, 1.4, 2.3]
    rows = ts["rows"]
    t = doc.add_table(rows=2 + 2 * len(rows), cols=len(widths))
    t.style = "Table Grid"
    _widths(t, widths)
    _tight(t, 0.03)
    C = WD_ALIGN_PARAGRAPH.CENTER
    nd = 3 + half
    for k in (0, 1, 2, nd, nd + 1, nd + 2):
        t.cell(0, k).merge(t.cell(1, k))
    for k, v in zip((0, 1, 2, nd, nd + 1, nd + 2), ("Nr.", "Numele, prenumele, funcția", "Proiectul / implicarea", "Zile lucrate", "Ore lucrate", "Alte zile (cod — zile)")):
        _cell_text(t.cell(0, k), v, 7, True, C)
    for i, part in enumerate(parts):
        for j, d in enumerate(part):
            c = t.cell(i, 3 + j)
            _cell_text(c, f"{d['day']}\n{d['weekday']}", 6, True, C)
            if d["rest"]:
                _shade(c, "D9D9D9")
    for n, r in enumerate(rows):
        a = 2 + 2 * n
        for k in (0, 1, 2, nd, nd + 1, nd + 2):
            t.cell(a, k).merge(t.cell(a + 1, k))
        share = Decimal(str(r["share"]))
        proj = (r.get("grant_code") or "—") + (f" ({share:g}%)" if share != 100 else "")
        _cell_text(t.cell(a, 0), str(n + 1), 7, False, C)
        _cell_text(t.cell(a, 1), r["person_name"] + (f"\n{r['position']}" if r.get("position") else ""), 7)
        _cell_text(t.cell(a, 2), proj, 6)
        _cell_text(t.cell(a, nd), str(r["totals"]["worked_days"]), 7, False, C)
        _cell_text(t.cell(a, nd + 1), _h(r["totals"]["worked_hours"]), 7, False, C)
        _cell_text(t.cell(a, nd + 2), "\n".join(f"{k} — {v}" for k, v in r["totals"]["by_code"].items()), 6)
        for i, part in enumerate(parts):
            for j, d in enumerate(part):
                x = r["cells"][d["day"] - 1]
                c = t.cell(a + i, 3 + j)
                _cell_text(c, _h(x["h"]) if x.get("h") else (x.get("c") or ""), 6, False, C)
                if d["rest"]:
                    _shade(c, "D9D9D9")
    p = _para(doc, space_after=10)
    _run(p, "Orele lucrate se indică în cifre; " + "; ".join(f"{c['code']} — {c['label']}" for c in ts["codes"]) + ".", 6)
    approver = (ts.get("approver_name") or "") + (f", {ts['approver_position']}" if ts.get("approver_position") else "")
    _line(doc, ["Persoana responsabilă de pontaj", ("", ""), "", f"Aprobat: {approver}", ("", ""), "", "Contabil-șef", ("", "")], [4.4, 3.6, 0.6, 6, 3.6, 0.6, 2.4, 3.6])
    return _send(doc, f"tabel-pontaj-{ts['month']:02d}-{ts['year']}-nr-{ts.get('doc_number') or ''}")


# ───────────── calculul salariului mediu ─────────────


@router.get("/average/{absence_id}")
def average_docx(absence_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """„Calculul salariului mediu” la concediu de odihnă / foaie de boală, ca tiparul din Absențe."""
    d = hrprints.average_note(absence_id, ctx=ctx, db=db)
    sick = d["kind"] == "sick"
    doc = _new()
    _line(doc, ["*Întreprinderea:", (d["org_name"], "")], [3.5, 13.9])
    _line(doc, ["*Codul fiscal:", (d["idno"] or "", "")], [3.5, 13.9])
    _para(doc, "Calcularea indemnizației pentru incapacitate temporară de muncă" if sick else "Calcularea concediului de odihnă", 12, True, WD_ALIGN_PARAGRAPH.CENTER, 2)
    p = _para(doc, "", 9, False, WD_ALIGN_PARAGRAPH.CENTER, 8)
    _run(p, "colaborator ")
    _run(p, d["person"], bold=True)
    p.add_run().add_break()
    _run(p, f"de la {long(d['doc_date'])}" + (f", nr. {d['number']}" if d["number"] else ""))
    p.add_run().add_break()
    _run(p, f"Perioada: {long(d['period_from'])} - {long(d['period_to'])}")
    ms = d["months"]
    tot = {"worked": sum(Decimal(m["worked"]) for m in ms), "norm": sum(Decimal(m["norm"]) for m in ms), "cal": sum(m["calendar"] for m in ms),
           "hol": sum(m["holidays"] for m in ms), "gross": sum(Decimal(m["gross"]) for m in ms)}  # fmt: skip
    rows = [[f"{MONTHS[m['month'] - 1]} {m['year']}", m["worked"], m["norm"], str(m["calendar"]), str(m["holidays"]), lei(m["gross"])] for m in ms]
    if not rows:
        rows = [["fără venituri calculate în ultimele 12 luni", "", "", "", "", ""]]
    all_rows = [["Perioada", "Zile lucrate", "Zile conform grafic", "Zile calendaristice", "Zilele de sărbătoare", "Salariu calculat"], *rows,
                ["Total", f"{tot['worked']:g}", f"{tot['norm']:g}", str(tot["cal"]), str(tot["hol"]), lei(str(tot["gross"]))]]  # fmt: skip
    t = doc.add_table(rows=len(all_rows), cols=6)
    t.style = "Table Grid"
    _widths(t, [4.4, 2.4, 2.6, 2.6, 2.6, 2.8])
    for i, r in enumerate(all_rows):
        for j, v in enumerate(r):
            head, last = i == 0, i == len(all_rows) - 1
            _cell_text(t.rows[i].cells[j], v, 8, head or last, WD_ALIGN_PARAGRAPH.CENTER if head else (WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.RIGHT))
    _para(doc, space_after=4)

    def formula(text: str, value: str):
        p = _para(doc, "", 9, space_after=4)
        _run(p, text)
        _run(p, value, bold=True)

    if d["source"] == "contract":
        formula(f"Fără venituri calculate în ultimele 12 luni: salariul din contract {lei(d['contract_gross'])} / {d['base_days']} zile calendaristice (fără sărbători) = ", lei(d["avg_daily"]))
    else:
        per_work = tot["gross"] / tot["worked"] if tot["worked"] else Decimal(0)
        formula(f"Salariul mediu p/u o zi de lucru: (Salariu calculat) / (zile lucrate) = {lei(str(tot['gross']))} / {tot['worked']:g} = ", lei(str(per_work)))
        formula(f"Salariu mediu p/u o zi calendaristică: (Salariu mediu p/u o zi de lucru) × (zile conform grafic) / (zile calendaristice − zile de sărbătoare) = "
                f"{lei(str(per_work))} × {tot['norm']:g} / ({tot['cal']} − {tot['hol']}) = ", lei(d["avg_daily"]))  # fmt: skip
    if sick:
        daily = Decimal(d["avg_daily"]) * Decimal(d["percent"]) / 100
        formula(f"Procentul indemnizației (după stagiul de cotizare): {d['percent']}%; indemnizația zilnică = {lei(d['avg_daily'])} × {d['percent']}% = ", lei(str(daily)))
        formula(f"Durata: {d['days']} zile calendaristice. Suma calculată: ", f"{lei(d['amount'])} lei")
        formula(f"din care angajatorul {lei(d['employer_amount'])}, CNAS {lei(d['cnas_amount'])}.", "")
    else:
        formula("Numărul zilelor de sărbătoare în perioada de concediu: ", str(d["holidays_in"]))
        formula("Durata concediului: ", f"{d['paid_days']} zile")
        if d.get("split_1c"):
            formula(f"Concediul calculat în 1C: {lei(d['split_1c']['avg'])} × {d['paid_days']} = {lei(d['split_1c']['total'])} lei, împărțit pe locurile "
                    "de muncă după venitul fiecăruia; partea acestui loc de muncă: ", f"{lei(d['amount'])} lei")  # fmt: skip
        else:
            formula(f"Suma calculată = (Salariu mediu p/u 1 zi calendaristică) × (Zile) = {lei(d['avg_daily'])} × {d['paid_days']} = ", f"{lei(d['amount'])} lei")
    _para(doc, space_after=14)
    _line(doc, ["Contabil", ("", "(semnătura)"), (d.get("chief_accountant") or "", "(numele, prenumele)")], [2.4, 5, 6])
    return _send(doc, f"calculul-mediei-{d['person']}-{d['period_from']}")


# ───────────── graficul de lucru ─────────────


@router.get("/schedule/{schedule_id}/{year}/{month}")
def schedule_docx(schedule_id: uuid.UUID, year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Graficul de lucru al lunii (orele fiecărei zile), ca tiparul din Grafice de lucru."""
    sm = schedule.schedule_month(schedule_id, year, month, ctx=ctx, db=db)
    org = db.get(Organization, ctx.organization_id)
    WD = ["Lu", "Ma", "Mi", "Jo", "Vi", "Sâ", "Du"]
    doc = _new(landscape=True)
    s = doc.sections[0]
    s.left_margin = s.right_margin = Cm(1)
    _para(doc, org.name, 10, True, space_after=8)
    _para(doc, f"GRAFICUL DE LUCRU „{sm['name']}”", 12, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, f"{MONTHS[month - 1]} {year} · {_h(sm['week_total'])} ore pe săptămână", 9, False, WD_ALIGN_PARAGRAPH.CENTER, 8)
    days = sm["days"]
    n = len(days)
    widths = [1.3] + [min(0.75, 23.2 / n)] * n + [1.2, 1.4]
    t = doc.add_table(rows=2, cols=len(widths))
    t.style = "Table Grid"
    _widths(t, widths)
    _tight(t, 0.02)
    C = WD_ALIGN_PARAGRAPH.CENTER
    _cell_text(t.rows[0].cells[0], "Ziua", 7, True)
    _cell_text(t.rows[1].cells[0], "Ore", 7, True)
    for j, d in enumerate(days, 1):
        rest = d["weekday"] >= 5 or d["holiday"]
        h = Decimal(d["hours"])
        _cell_text(t.rows[0].cells[j], f"{d['day']}\n{WD[d['weekday']]}", 6, True, C)
        _cell_text(t.rows[1].cells[j], _h(h) if h else ("Sn" if d["holiday"] else ""), 6, False, C)
        if rest:
            _shade(t.rows[0].cells[j], "D9D9D9")
            _shade(t.rows[1].cells[j], "D9D9D9")
    _cell_text(t.rows[0].cells[-2], "Zile", 7, True, C)
    _cell_text(t.rows[0].cells[-1], "Ore", 7, True, C)
    _cell_text(t.rows[1].cells[-2], str(sm["work_days"]), 7, True, C)
    _cell_text(t.rows[1].cells[-1], _h(sm["work_hours"]), 7, True, C)
    _para(doc, space_after=20)
    _line(doc, ["Conducătorul", ("", ""), "", "Am luat cunoștință (angajatul)", ("", "")], [3, 6, 2, 5.5, 6])
    return _send(doc, f"grafic-de-lucru-{sm['name']}-{month:02d}-{year}")
