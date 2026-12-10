"""Formularele de salarii în Excel (.xlsx): statul de plată, borderoul de calcul, tabelul de pontaj (sumar și pe
angajat) și fișa personală. Aceleași date ca formularele tipărite; totalurile sunt formule, ca să se poată verifica."""

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter as L
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext, get_org_context
from app.core import xlsx
from app.core.db import get_db
from app.l5 import borderou, reports
from app.payroll import printforms, timesheet
from app.payroll.hrdocx import MONTHS, dd
from app.payroll.models import Person
from app.workspaces.models import Organization

HOURS = "0.00;-0.00;;@"  # zero nu se afișează (zilele libere rămân goale)
router = APIRouter(prefix="/organizations/{organization_id}/print/xlsx", tags=["formulare tipărite"])


def _org(db: Session, ctx: OrgContext) -> Organization:
    return db.get(Organization, ctx.organization_id)


@router.get("/borderou-calcul/{year}/{month}")
def borderou_xlsx(year: int, month: int, nr: int | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Borderoul de calcul: Salariu total · CAS 24% · brut · CNAM 9% · impozit 12% · net, cu formule."""
    return xlsx.send_bytes(borderou.to_xlsx(borderou.build(db, ctx.organization_id, year, month, nr)), f"borderou-calcul-{month:02d}-{year}")


@router.get("/statement/{year}/{month}")
def statement_xlsx(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Statul de plată al lunii: pe angajat calculat, reținut, net, plătit, datorie, CNAS angajator; total cu =SUM."""
    s = reports.statement(db, ctx.organization_id, year, month)
    org = _org(db, ctx)
    cols = [("gross", "Calculat (brut)"), ("cnam", "CNAM reținut"), ("income_tax", "Impozit pe venit"), ("net", "Net de plată"),
            ("paid", "Plătit"), ("garnishment", "Popriri"), ("balance", "Datorie"), ("cnas_employer", "CNAS angajator")]  # fmt: skip
    head = ["Nr.", "Numele, prenumele", "Subdiviziunea", *[c[1] for c in cols], "Semnătura"]
    wb = Workbook()
    ws = wb.active
    ws.title = f"{month:02d}.{year}"
    hr = xlsx.header(ws, org.name, org.idno, "STAT DE PLATĂ (BORDEROU DE CALCUL) A SALARIULUI", f"pentru luna {MONTHS[month - 1]} {year}", len(head))
    body = [[i, r["person_name"], r.get("department") or "", *[r[k] for k, _ in cols], ""] for i, r in enumerate(s["rows"], 1)]
    end = xlsx.table(ws, hr, head, body, money=set(range(3, 3 + len(cols))), total_label_col=1,
                     widths=[5, 30, 18, 13, 12, 12, 13, 12, 11, 12, 13, 16])  # fmt: skip
    if len(s["by_department"]) > 1:  # totalurile pe subdiviziuni, ca în stat
        ws.cell(row=end + 1, column=2, value="Pe subdiviziuni").font = xlsx.BOLD
        dept = [["", "", d["department"], *[d[k] for k, _ in cols], ""] for d in s["by_department"]]
        end = xlsx.table(ws, end + 2, head, dept, money=set(range(3, 3 + len(cols))), total=None)
    xlsx.signatures(ws, end + 2, ["Conducătorul", "Contabil-șef", "Casier / a plătit"])
    xlsx.page(ws, hr, f"C{hr + 1}")
    return xlsx.send(wb, f"stat-de-plata-{month:02d}-{year}")


# ───────────── pontajul ─────────────


def _cell(x: dict):
    """Ore ca număr (Excel le adună), codul zilei ca text."""
    return float(Decimal(str(x["h"]))) if x.get("h") else (x.get("c") or None)


def _period(ts: dict) -> str:
    if ts["period_kind"] == "month":
        return f"pentru luna {MONTHS[ts['month'] - 1]} {ts['year']}"
    return f"pentru perioada {dd(ts['period_from'])} – {dd(ts['period_to'])}"


def _shade_rest(ws, row: int, first_col: int, days: list[dict]):
    for j, d in enumerate(days):
        if d["rest"]:
            ws.cell(row=row, column=first_col + j).fill = xlsx.GREY


@router.get("/timesheet-summary/{timesheet_id}")
def timesheet_summary_xlsx(timesheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Tabelul de pontaj sumar: un rând pe angajat și proiect, zilele pe coloane, total ore și zile cu formule."""
    ts = timesheet.get_timesheet(timesheet_id, False, ctx=ctx, db=db)
    org = _org(db, ctx)
    days = ts["days"]
    n = len(days)
    head = ["Nr.", "Numele, prenumele", "Funcția", "Proiectul / implicarea", *[f"{d['day']}\n{d['weekday']}" for d in days],
            "Zile lucrate", "Ore lucrate", "Alte zile (cod — zile)"]  # fmt: skip
    wb = Workbook()
    ws = wb.active
    ws.title = f"Pontaj {ts['month']:02d}.{ts['year']}"
    hr = xlsx.header(ws, org.name, org.idno, "TABEL DE EVIDENȚĂ A TIMPULUI DE LUCRU", _period(ts) + (f" · nr. {ts['doc_number']} din {dd(ts['doc_date'])}" if ts.get("doc_number") else ""), len(head))
    body = []
    for i, r in enumerate(ts["rows"], 1):
        share = Decimal(str(r["share"]))
        proj = (r.get("grant_code") or "—") + (f" ({share:g}%)" if share != 100 else "")
        other = "; ".join(f"{k} — {v}" for k, v in r["totals"]["by_code"].items())
        body.append([i, r["person_name"], r.get("position") or "", proj, *[_cell(x) for x in r["cells"]], r["totals"]["worked_days"], None, other])
    end = xlsx.table(ws, hr, head, body, money=set(), total_label_col=1, sum_cols={4 + n, 5 + n} | set(range(4, 4 + n)),
                     widths=[5, 26, 18, 16, *[5.2] * n, 8, 9, 18])  # fmt: skip
    first, last = L(5), L(4 + n)
    for i in range(len(body)):  # orele lucrate = suma orelor din zile (codurile text nu se adună)
        r = hr + 1 + i
        c = ws.cell(row=r, column=6 + n, value=f"=SUM({first}{r}:{last}{r})")
        c.number_format = HOURS
    for r in range(hr, end):
        _shade_rest(ws, r, 5, days)
        for j in range(5, 5 + n):
            c = ws.cell(row=r, column=j)
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=r == hr)
            if r > hr:
                c.number_format = HOURS
                c.font = Font(size=8, bold=r == end - 1)
    ws.row_dimensions[hr].height = 30
    codes = "; ".join(f"{c['code']} — {c['label']}" for c in ts["codes"])
    ws.cell(row=end + 1, column=1, value=f"Orele lucrate se indică în cifre; {codes}.").font = Font(size=8)
    approver = (ts.get("approver_name") or "") + (f", {ts['approver_position']}" if ts.get("approver_position") else "")
    xlsx.signatures(ws, end + 3, ["Persoana responsabilă de pontaj", f"Aprobat: {approver}", "Contabil-șef"], step=12)
    xlsx.page(ws, hr, f"E{hr + 1}")
    return xlsx.send(wb, f"tabel-pontaj-{ts['month']:02d}-{ts['year']}-nr-{ts.get('doc_number') or ''}")


@router.get("/timesheet/{timesheet_id}")
def timesheet_xlsx(timesheet_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Time sheet pe angajat (modelul cerut de donatori): o foaie pe angajat, un rând pe proiect, total pe zi cu formule."""
    ts = timesheet.get_timesheet(timesheet_id, False, ctx=ctx, db=db)
    org = _org(db, ctx)
    days = ts["days"]
    n = len(days)
    people: dict = {}
    for r in ts["rows"]:
        people.setdefault(r["person_id"], {"name": r["person_name"], "rows": []})["rows"].append(r)
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    for p in people.values():
        title = xlsx.sheet_title(p["name"])
        k = 2
        while title in used:  # doi angajați cu același nume
            title = xlsx.sheet_title(f"{p['name'][:27]} ({k})")
            k += 1
        used.add(title)
        ws = wb.create_sheet(title)
        for r, (label, value) in enumerate(((org.name, ""), ("Cod fiscal", org.idno or ""), ("TIME SHEET", ""), ("Numele, Prenumele angajatului", p["name"]),
                                            ("Perioada", _period(ts).replace("pentru ", ""))), 1):  # fmt: skip
            ws.cell(row=r, column=1, value=label).font = xlsx.BOLD
            ws.cell(row=r, column=2, value=value)
        hr = 7
        head = ["Descrierea", "Număr total de ore lucrătoare", "Număr total de zile lucrătoare", *[str(d["day"]) for d in days],
                "Număr total de ore lucrate", "Număr total de zile lucrate"]  # fmt: skip
        rows = p["rows"]
        norm_h = float(Decimal(str(rows[0]["norm_hours"])))
        body = [[r.get("description") or "", norm_h, rows[0]["norm_days"], *[_cell(x) for x in r["cells"]], None, r["totals"]["worked_days"]] for r in rows]
        end = xlsx.table(ws, hr, head, body, total="Total per zi", sum_cols=set(range(3, 3 + n)) | {3 + n},
                         widths=[46, 10, 10, *[5.2] * n, 10, 10])  # fmt: skip
        for i in range(len(body)):
            r = hr + 1 + i
            ws.cell(row=r, column=4 + n, value=f"=SUM({L(4)}{r}:{L(3 + n)}{r})").number_format = HOURS
        ws.cell(row=end - 1, column=2, value=norm_h)
        ws.cell(row=end - 1, column=3, value=rows[0]["norm_days"])
        worked = {k for r in rows for k, x in enumerate(r["cells"]) if Decimal(str(x.get("h") or 0)) > 0 or x.get("c") in timesheet.WORKED_CODES}
        ws.cell(row=end - 1, column=5 + n, value=len(worked))
        for r in range(hr, end):
            _shade_rest(ws, r, 4, days)
            ws.cell(row=r, column=1).alignment = Alignment(wrap_text=True, vertical="top")
            for j in range(2, 6 + n):
                c = ws.cell(row=r, column=j)
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=r == hr)
                if r > hr and j >= 4:
                    c.number_format = HOURS
                    c.font = Font(size=8, bold=r == end - 1)
        ws.row_dimensions[hr].height = 62
        date = dd(ts["doc_date"])
        for k, line in enumerate((f"Semnătura angajatului: {p['name']}  ____________________", f"Data: {date}", "Aprobat:",
                                  f"Nume, Prenume: {ts.get('approver_name') or ''}  ____________________",
                                  f"Funcția: {ts.get('approver_position') or ''}", f"Data: {date}")):  # fmt: skip
            ws.cell(row=end + 1 + k, column=1, value=line).font = xlsx.BOLD
        xlsx.page(ws, hr, f"D{hr + 1}")
    if not people:
        raise HTTPException(404, "Pontajul nu are rânduri.")
    return xlsx.send(wb, f"time-sheet-{ts['month']:02d}-{ts['year']}-nr-{ts.get('doc_number') or ''}")


# ───────────── fișa personală ─────────────


@router.get("/personal-card/{year}")
def personal_card_xlsx(year: int, person_id: uuid.UUID | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Fișa personală (Anexa nr. 8): o foaie pe angajat, tabelul 7.1–7.10 pe luni."""
    if person_id:
        cards = [printforms.personal_card(person_id, year, ctx=ctx, db=db)]
    else:
        ids = db.scalars(select(Person.id).where(Person.organization_id == ctx.organization_id).order_by(Person.full_name))
        cards = [c for c in (printforms.personal_card(i, year, ctx=ctx, db=db) for i in ids) if c["rows"]]
        if not cards:
            raise HTTPException(404, f"Nu sunt salarii calculate pe {year}.")
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    for c in cards:
        e = c["employee"]
        title = xlsx.sheet_title(e["name"])
        while title in used:
            title = xlsx.sheet_title(title[:28] + "+")
        used.add(title)
        ws = wb.create_sheet(title)
        ws["A1"] = "FIȘA PERSONALĂ (Anexa nr. 8)"
        ws["A1"].font = Font(bold=True, size=13)
        ws["A2"] = f"de evidență a veniturilor sub formă de salariu și a impozitului pe venit reținut, pe anul {year}"
        info = [("1.1. Denumirea patronului", c["employer"]["name"]), ("1.2. Codul fiscal al patronului", c["employer"]["idno"] or ""),
                ("2.1. Numele și prenumele", e["name"]), ("2.2. Codul fiscal", e["idnp"] or ""), ("2.5. Data angajării", dd(e["hired"])),
                ("2.6. Data concedierii", dd(e["dismissed"]))]  # fmt: skip
        for k, (a, b) in enumerate(info, 4):
            ws.cell(row=k, column=1, value=a)
            ws.cell(row=k, column=3, value=b).font = xlsx.BOLD
        r = 4 + len(info) + 1
        ws.cell(row=r, column=1, value="4. Scutiri: " + ("; ".join(f"{dd(x['date'])} — {x['kind']}" + (f" ({x['dependents']} pers.)" if x["dependents"] else "") for x in c["claims"]) or "—"))
        r += 1
        ws.cell(row=r, column=1, value="5. Suma scutirilor pe luni").font = xlsx.BOLD
        months = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
        r = xlsx.table(ws, r + 1, ["Luna", *months, "Total"], [["Scutiri", *[xlsx.num(v) if v else None for v in c["monthly_exemptions"]], f"=SUM(B{r + 2}:M{r + 2})"]],
                       money=set(range(1, 14)), total=None)  # fmt: skip
        head = ["7.1 Data plății", "7.2 Venitul curent", "7.3 Venitul cumulativ", "7.4 Nr. de luni", "7.5 Scutiri",
                "7.6 Venit cumulativ pentru CNAM", "7.7 Prime CNAM", "7.8 Venitul impozabil", "7.9 Impozitul calculat", "7.10 Impozitul reținut (+/−)"]  # fmt: skip
        body = [[dd(x["date"]), x["income"], x["income_cum"], x["months"], x["exemptions"], x["cnam_base_cum"], x["cnam_cum"], x["taxable_cum"],
                 x["tax_cum"], x["tax"]] for x in c["rows"]]  # fmt: skip
        r = xlsx.table(ws, r + 1, head, body, money={1, 2, 4, 5, 6, 7, 8, 9}, sum_cols={1, 4, 9},
                       widths=[14, 14, 14, 8, 13, 16, 13, 14, 14, 14, 10, 10, 12, 12])  # fmt: skip
        xlsx.signatures(ws, r + 2, ["Contabil-șef", "Data întocmirii"], step=5)
        xlsx.page(ws)
    name = cards[0]["employee"]["name"] if person_id else "toti"
    return xlsx.send(wb, f"fisa-personala-{name}-{year}")
