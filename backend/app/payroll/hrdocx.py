"""Ordinele de personal în Word (.docx), ca varianta „(Word)” din 1C: aceleași date ca formularul tipărit
(T-1, T-5, T-6, T-8, ajutor material, T-11a), așezate cu tabele, ca să se poată modifica înainte de semnare."""

import io
import uuid

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.core.db import get_db
from app.core.xlsx import slug as xlsx_slug
from app.payroll import hrprints

router = APIRouter(prefix="/organizations/{organization_id}/print/hr-docx", tags=["formulare tipărite"])

MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]
FONT = "Verdana"


def dd(s: str | None) -> str:
    return ".".join(reversed(s.split("-"))) if s else ""


def long(s: str | None) -> str:
    if not s:
        return ""
    y, m, d = s.split("-")
    return f"{d} {MONTHS[int(m) - 1]} {y}"


def quoted(s: str | None) -> str:
    if not s:
        return "”____” _____________ 20___"
    y, m, d = s.split("-")
    return f"”{d}” {MONTHS[int(m) - 1]} {y}"


def lei(v: str) -> str:
    s = f"{float(v):,.2f}"
    return s.replace(",", " ").replace(".", ",").replace(" ", ".")


# ───────────── așezare ─────────────


def _underline(p):
    """Linia de completare sub valoare (bordura de jos a paragrafului), explicația rămâne dedesubt."""
    pPr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    el = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "4"), ("w:space", "1"), ("w:color", "000000")):
        el.set(qn(k), v)
    bdr.append(el)
    pPr.append(bdr)
    return p


def _no_borders(table):
    tblPr = table._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "nil")
        b.append(el)
    tblPr.append(b)


def _widths(table, widths: list[float]):
    """Lățimi fixe ale coloanelor (Word și LibreOffice le respectă doar cu layout fix și grilă completă)."""
    table.autofit = False
    tblPr = table._tbl.tblPr
    lay = OxmlElement("w:tblLayout")
    lay.set(qn("w:type"), "fixed")
    tblPr.append(lay)
    tw = OxmlElement("w:tblW")
    tw.set(qn("w:w"), str(int(sum(widths) * 567)))
    tw.set(qn("w:type"), "dxa")
    old = tblPr.find(qn("w:tblW"))
    if old is not None:
        tblPr.remove(old)
    tblPr.append(tw)
    for i, gc in enumerate(table._tbl.tblGrid.findall(qn("w:gridCol"))):
        gc.set(qn("w:w"), str(int(widths[i] * 567)))
    for row in table.rows:
        for i, c in enumerate(row.cells):
            c.width = Cm(widths[i])


def _run(p, text: str, size=9, bold=False, italic=False):
    r = p.add_run(text)
    r.font.name, r.font.size, r.bold, r.italic = FONT, Pt(size), bold, italic
    r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    return r


def _para(container, text="", size=9, bold=False, align=None, space_after=2):
    p = container.add_paragraph()
    p.paragraph_format.space_after, p.paragraph_format.space_before = Pt(space_after), Pt(0)
    if align:
        p.alignment = align
    if text:
        _run(p, text, size, bold)
    return p


def _cell_text(cell, text: str, size=9, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT):
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.alignment = align
    _run(p, text, size, bold)
    return p


def _line(doc, parts: list, widths: list[float]):
    """Un rând: etichete și câmpuri. Câmpul = (valoare, explicația mică de sub linie); eticheta = text simplu."""
    t = doc.add_table(rows=1, cols=len(parts))
    _no_borders(t)
    _widths(t, widths)
    for i, part in enumerate(parts):
        c = t.rows[0].cells[i]
        if isinstance(part, tuple):
            value, caption = part
            _underline(_cell_text(c, value or " ", 9, True, WD_ALIGN_PARAGRAPH.CENTER))
            if caption:
                cap = c.add_paragraph()
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                cap.paragraph_format.space_after = Pt(0)
                _run(cap, caption, 6)
        else:
            _cell_text(c, part, 9, part.startswith("*"))
            if part.startswith("*"):
                c.paragraphs[0].runs[0].text = part[1:]
    _para(doc, space_after=2)
    return t


def _grid(doc, rows: list[list[str]], widths: list[float], bold_last=False, align=WD_ALIGN_PARAGRAPH.CENTER, header_rows=1, size=8):
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.RIGHT if len(rows[0]) <= 3 else WD_TABLE_ALIGNMENT.CENTER
    _widths(t, widths)
    for i, r in enumerate(rows):
        for j, v in enumerate(r):
            left = align == "names" and j == 0 and i >= header_rows
            _cell_text(t.rows[i].cells[j], v, size, bold_last and i == len(rows) - 1, WD_ALIGN_PARAGRAPH.LEFT if left else WD_ALIGN_PARAGRAPH.CENTER)
    return t


def _new(landscape=False) -> Document:
    doc = Document()
    s = doc.sections[0]
    if landscape:
        s.orientation, s.page_width, s.page_height = WD_ORIENT.LANDSCAPE, s.page_height, s.page_width
    s.left_margin = s.right_margin = Cm(1.8)
    s.top_margin = s.bottom_margin = Cm(1.5)
    st = doc.styles["Normal"]
    st.font.name, st.font.size = FONT, Pt(9)
    return doc


def _header(doc, d: dict, title: str, sub: str, width: float = 17.4):
    _line(doc, [(d["org_name"], "denumirea organizației"), ""], [width - 4, 4])
    _grid(doc, [["Cod fiscal"], [d["idno"]]], [4])
    _para(doc)
    _grid(doc, [["Numărul documentului", "Data întocmirii"], [d["number"], dd(d["doc_date"])]], [3.2, 3.2])
    _para(doc, title, 12, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, "(dispoziție)", 9, False, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, sub, 9, True, WD_ALIGN_PARAGRAPH.CENTER, 8)


def _person(doc, d: dict):
    _line(doc, [(d["person"], "numele, prenumele, patronimicul"), "", (d.get("tab_number", ""), "numărul tabelar")], [11.4, 1, 5])


def _footer(doc, d: dict):
    _para(doc, space_after=8)
    _line(doc, ["*Conducătorul organizaţiei", (d["director_position"], "funcţia"), ("", "semnătura personală"), (d["director_name"], "descifrarea semnăturii")], [4.2, 4.6, 4, 4.6])
    _para(doc, space_after=6)
    _line(doc, ["*Cu ordinul (dispoziția) angajatul a făcut cunoștință", ("", "semnătura personală"), (quoted(None), "")], [6, 5.4, 6])


def _salary(doc, m: dict, allowance: str, label="cu rata tarifară (salariu)"):
    _line(doc, [label, (f"{m['lei']} lei {m['bani']} bani", "cu cifre")], [5, 12.4])
    _line(doc, ["adaos", (allowance, "")], [5, 12.4])


# ───────────── formularele ─────────────


def t1(doc, d):
    _header(doc, d, "ORDIN", "privind angajarea salariatului la muncă")
    _line(doc, ["*Încadrare", ""], [4, 13.4])
    _grid(doc, [["", "Data"], ["cu", dd(d["start_date"])], ["până la", dd(d.get("end_date"))]], [2, 3])
    _person(doc, d)
    _line(doc, ["la", (d["department"], "subdiviziune structurală")], [1, 16.4])
    _line(doc, [(d["position"], "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")], [17.4])
    cond = d["conditions"] + (f"; acord adițional la contractul individual de muncă {d['parent_number']}" if d.get("parent_number") else "")
    _line(doc, [(cond, "condiții de angajare la muncă, natura lucrului")], [17.4])
    _salary(doc, d["salary"], d.get("allowance", ""))
    _line(doc, ["cu perioada de probă", (d.get("probation_months", ""), ""), "lună (luni)"], [4, 2, 11.4])
    _line(doc, ["*Motiv: Contractul de muncă de la", (quoted(d.get("contract_date")), ""), "Nr.", (d["contract_number"], "")], [5.6, 6.6, 1, 4.2])
    _footer(doc, d)


def t5(doc, d):
    _header(doc, d, "ORDINUL", "privind transferarea angajatului la un alt lucru")
    _line(doc, ["*Transfer la un alt loc de muncă", ""], [6, 11.4])
    _grid(doc, [["", "Data"], ["cu", dd(d["start_date"])]], [2, 3])
    _person(doc, d)
    _line(doc, [(d["kind_label"], "tipul de transfer (permanent, temporar)")], [17.4])
    _line(doc, ["Fostul loc de muncă", (d["old"]["department"], "subdiviziune structurală")], [4, 13.4])
    _line(doc, [(d["old"]["position"], "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")], [17.4])
    _line(doc, [(d.get("reason", ""), "motivul transferului")], [17.4])
    _line(doc, ["Un loc de muncă nou", (d["new"]["department"], "subdiviziune structurală")], [4, 13.4])
    _line(doc, [(d["new"]["position"], "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")], [17.4])
    _salary(doc, d["salary"], d.get("allowance", ""), "rata tarifară (salariu)")
    _line(doc, ["*Motiv:", ("", "cerere, certificat medical și etc.")], [2, 15.4])
    _line(doc, ["Modificarea la contractul de muncă din", (quoted(d["old"].get("contract_date")), ""), "Nr.", (d["old"]["contract_number"], "")], [6, 6.2, 1, 4.2])
    _footer(doc, d)


def t8(doc, d):
    _header(doc, d, "ORDINUL", "privind încetarea (desfacerea) contractului de muncă cu angajatul")
    _line(doc, ["*De a rezilia contractul de muncă de la", (quoted(d.get("contract_date")), ""), "nr.", (d["contract_number"], "")], [6.2, 6, 1, 4.2])
    _line(doc, ["*concediere", (quoted(d["dismissal_date"]), "(ștergeți ce este inutil)")], [3, 14.4])
    _person(doc, d)
    _line(doc, [(d["department"], "subdiviziune structurală")], [17.4])
    _line(doc, [(d["position"], "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")], [17.4])
    _line(doc, ["1.", (d.get("reason", ""), "motiv de încetare (reziliere) a contractului de muncă (concediere), articolul CM RM")], [1, 16.4])
    _para(doc, f"2. Soldul concediului neutilizat constituie {d['unused_leave_days']} zile.")
    _para(doc, "3. Calculul salariului va fi efectuat de către serviciul contabil în conformitate cu legislația în vigoare.")
    _para(doc, "4. Ordinul dat se aduce la cunoștință persoanei cointeresate.", space_after=6)
    _line(doc, ["*Motiv (document, număr, data):", ("", "cererea angajatului, nota de serviciu, certificat medical și etc.")], [5, 12.4])
    _footer(doc, d)


def t6(doc, d):
    _header(doc, d, "ORDINUL", "de acordare a concediului")
    _para(doc, "Pentru a oferi o concediu", 9, True)
    _person(doc, d)
    _line(doc, [(d["department"], "subdiviziune structurală")], [17.4])
    _line(doc, [(d["position"], "funcția (specialitatea, profesia)")], [17.4])
    _line(doc, ["pentru perioada de muncă din", (long(d["work_from"]), ""), "până la", (long(d["work_to"]), "")], [5, 5.4, 1.6, 5.4])

    def leave(lv):
        _line(doc, ["pe", (str(lv["days"]) if lv else "", ""), "zile calendaristice cu", (quoted(lv["from"]) if lv else "", ""), "până la", (quoted(lv["to"]) if lv else "", "")],
              [0.8, 1.4, 3.6, 5, 1.6, 5])  # fmt: skip

    main = d.get("main")
    _para(doc, f"A. {main['label'] if main else 'Concediu de odihnă anual plătit'}", 9, True)
    leave(main)
    _para(doc, "și (sau)")
    extra = d.get("extra")
    _line(doc, ["*B.", (extra["label"] if extra else "", "Concediu anual adaugator platit, de studii, fara pastrarea salariului si altele (specificatii)")], [1, 16.4])
    leave(extra)
    _para(doc, "V. Total concediu pe", 9, True)
    leave(d["total"])
    _line(doc, ["*Motiv:", (d.get("reason", ""), "")], [2, 15.4])
    _footer(doc, d)


def material_aid(doc, d):
    _para(doc, d["org_name"], 10, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, f"Cod fiscal {d['idno']}", 9, False, WD_ALIGN_PARAGRAPH.CENTER, 14)
    _para(doc, "ORDINUL", 12, True, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, f"Nr {d['number']} {long(d['doc_date'])}", 9, False, WD_ALIGN_PARAGRAPH.CENTER, 0)
    _para(doc, "privind plata ajutorului material", 9, True, WD_ALIGN_PARAGRAPH.CENTER, 14)
    who = " / ".join(x for x in (d["department"], d["position"]) if x)
    p = _para(doc, space_after=6)
    _run(p, "De a achita ajutorul material de singură dată ")
    _run(p, d["person"], bold=True)
    _run(p, (f" (nr. tabelar {d['tab_number']})" if d["tab_number"] else "") + (f" ({who})" if who else "") + " în suma de ")
    _run(p, lei(d["amount"]), bold=True)
    _run(p, f" lei ({d['amount_words']}).")
    _para(doc, f"Bază: {d['reason'] or '______________________________'}", space_after=10)
    _footer(doc, d)


def bonus(doc, d):
    _header(doc, d, "ORDINUL", "privind stimulentele angajaților", 25.6)
    _line(doc, [(d["motive"], "motiv de stimulare")], [25.6])
    _line(doc, [(d["kind_label"], "tip de recompensă (recunoștință, cadou valoros, primă etc. - specificați)")], [25.6])
    head = ["Numele, prenumele, patronimicul", "Numărul tabelar", "Subdiviziune structurală", "Funcția (specialitatea, profesia)", "Suma, lei",
            "Angajatul a făcut cunoștința cu ordinul (dispoziția). Semnătura personală a angajatului."]  # fmt: skip
    rows = [head, [str(i) for i in range(1, 7)]]
    rows += [[r["person"], r["tab_number"], r["department"], r["position"], lei(r["amount"]), ""] for r in d["rows"]]
    rows.append(["Total", "", "", "", lei(d["total"]), ""])
    _grid(doc, rows, [6, 2.4, 4.4, 5, 2.6, 5.2], bold_last=True, align="names", header_rows=2)
    _para(doc, space_after=6)
    _line(doc, ["*Motiv:", (d.get("reason", ""), "")], [2, 23.6])
    _para(doc, space_after=6)
    _line(doc, ["*Conducătorul organizaţiei", (d["director_position"], "funcţia"), ("", "semnătura personală"), (d["director_name"], "descifrarea semnăturii")], [5, 7, 6, 7.6])


FORMS = {
    # tip → (funcția de date din hrprints, cheia formularului, peisaj)
    "contract": (hrprints.hire_from_contract, None, False),
    "order": (hrprints.hr_order, None, False),
    "leave": (hrprints.leave_order, None, False),
    "material-aid": (hrprints.material_aid_order, "AM", False),
    "bonus": (hrprints.bonus_order, "T-11a", True),
}
BUILD = {"T-1": t1, "T-5": t5, "T-6": t6, "T-8": t8, "AM": material_aid, "T-11a": bonus}
NAMES = {"T-1": "ordin-angajare", "T-5": "ordin-transfer", "T-6": "ordin-concediu", "T-8": "ordin-concediere", "AM": "ordin-ajutor-material", "T-11a": "ordin-stimulare"}


def build(d: dict) -> bytes:
    form = d["form"]
    doc = _new(landscape=form == "T-11a")
    BUILD[form](doc, d)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@router.get("/{kind}/{item_id}")
def hr_docx(kind: str, item_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    if kind not in FORMS:
        raise HTTPException(404, "Formular necunoscut")
    data = FORMS[kind][0](item_id, ctx=ctx, db=db)
    slug = xlsx_slug(f"{NAMES[data['form']]}-{data.get('number') or ''}")
    return Response(
        build(data),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{slug}.docx"'},
    )
