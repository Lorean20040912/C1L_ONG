"""Rapoartele de salarii în Excel: aceleași coloane ca pe ecran, totaluri cu formule; la „Analiza calculelor și
reținerilor” și foaia „Tabel în formă de șah” (1C „Шахматная ведомость”, șahmatka): angajații pe rânduri, tipurile de calcul pe coloane."""

import uuid

from openpyxl import Workbook
from sqlalchemy.orm import Session

from app.core import xlsx
from app.l5 import reports
from app.payroll.hrdocx import MONTHS
from app.workspaces.models import Organization

TITLES = {
    "statement": "Stat de plată", "contributions": "Contribuții CNAS / CNAM", "cost-by-project": "Salarii pe proiecte și linii bugetare",
    "unpaid": "Salarii neachitate", "leave-balance": "Concedii rămase", "hired-dismissed": "Angajați și concediați",
    "sick-register": "Registrul indemnizațiilor medicale", "exemptions": "Controlul utilizării scutirilor",
    "accruals": "Analiza calculelor și reținerilor", "labor-cost": "Analiza cheltuielilor pentru retribuirea muncii",
}  # fmt: skip
# (cheia, titlul, lățimea, e sumă de bani / număr de adunat)
COLS: dict[str, list[tuple[str, str, float, bool]]] = {
    "statement": [("department", "Subdiviziune", 18, False), ("person_name", "Angajat", 28, False), ("gross", "Brut", 13, True), ("cnam", "CNAM", 12, True),
                  ("income_tax", "Impozit", 12, True), ("net", "Net", 13, True), ("garnishment", "Poprire", 12, True), ("paid", "Plătit", 13, True),
                  ("balance", "Rest de plată", 13, True)],
    "contributions": [("person_name", "Angajat", 28, False), ("cpas", "CPAS", 10, False), ("cnas_base", "Baza CNAS", 14, True),
                      ("cnas_employer", "CNAS angajator", 14, True), ("cnam_employee", "CNAM angajat", 14, True), ("income_tax", "Impozit", 13, True)],
    "cost-by-project": [("grant", "Proiect", 26, False), ("budget_line", "Linie bugetară", 26, False), ("gross", "Salariu brut", 14, True),
                        ("cnas", "CNAS", 13, True), ("total", "Total", 14, True)],
    "unpaid": [("year", "An", 7, False), ("month", "Luna", 7, False), ("kind", "Tip", 16, False), ("person_name", "Angajat", 28, False),
               ("amount", "Suma", 14, True), ("status", "Stare", 14, False)],
    "leave-balance": [("person_name", "Angajat", 28, False), ("start_date", "Angajat din", 13, False), ("earned", "Zile cuvenite", 12, True),
                      ("used", "Zile folosite", 12, True), ("balance", "Zile rămase", 12, True)],
    "hired-dismissed": [("order_date", "Data", 12, False), ("kind", "Ordin", 14, False), ("number", "Nr.", 8, False), ("person_name", "Angajat", 28, False),
                        ("position", "Funcția", 24, False), ("reason", "Temei", 30, False)],
    "accruals": [("person_name", "Angajat", 28, False), ("group", "Grupa", 12, False), ("kind", "Tipul de calcul", 30, False), ("days", "Zile", 8, False),
                 ("amount", "Suma", 14, True)],
    "labor-cost": [("account", "Cont de cheltuieli", 14, False), ("department", "Subdiviziune", 20, False), ("person_name", "Angajat", 28, False),
                   ("gross", "Salariu calculat", 14, True), ("cnas", "Contribuția angajatorului", 14, True), ("total", "Total", 14, True)],
    "exemptions": [("person_name", "Angajat", 26, False), ("month", "Luna", 7, False), ("contract", "Contract", 14, False), ("claimed", "Scutiri declarate", 20, False),
                   ("dependents_count", "Nr. persoane întreținute", 11, False), ("personal", "Scutire personală (cumulat)", 14, True),
                   ("dependents", "Întreținuți (cumulat)", 14, True), ("taxable", "Baza impozabilă", 14, True), ("income_tax", "Impozit", 13, True),
                   ("warnings", "Avertismente", 40, False)],
    "sick-register": [("person_name", "Angajat", 26, False), ("number", "Nr. certificat", 14, False), ("start_date", "De la", 11, False),
                      ("end_date", "Până la", 11, False), ("calendar_days", "Zile", 7, True), ("percent", "%", 6, False),
                      ("employer_amount", "Angajator", 13, True), ("cnas_amount", "CNAS", 13, True), ("amount", "Total", 13, True)],
}  # fmt: skip
SHEETS = {"cost-by-project": "Salarii pe proiecte", "sick-register": "Indemnizații medicale", "exemptions": "Controlul scutirilor",
          "accruals": "Calcule și rețineri", "labor-cost": "Cheltuieli de retribuire"}  # numele foii: max. 31 de caractere
DAYS = {"earned", "used", "balance", "calendar_days"}  # numere, dar nu bani


def _data(db: Session, org: uuid.UUID, report: str, year: int, month: int):
    fn = {
        "statement": reports.statement, "contributions": reports.contributions, "cost-by-project": reports.cost_by_project,
        "leave-balance": reports.leave_balance, "hired-dismissed": reports.hired_dismissed, "sick-register": reports.sick_register,
        "exemptions": reports.exemptions_control, "accruals": reports.accruals_analysis, "labor-cost": reports.labor_cost_analysis,
    }  # fmt: skip
    if report == "unpaid":
        return reports.unpaid(db, org)
    return fn[report](db, org, year, month)


def _cell(v):
    if isinstance(v, list):
        return "; ".join(str(x) for x in v)
    return "" if v is None else v


def build(db: Session, org_id: uuid.UUID, report: str, year: int, month: int) -> Workbook:
    if report not in COLS:
        raise LookupError("Raport necunoscut")
    org = db.get(Organization, org_id)
    data = _data(db, org_id, report, year, month)
    rows = data if isinstance(data, list) else data.get("rows", [])
    cols = COLS[report]
    wb = Workbook()
    ws = wb.active
    ws.title = xlsx.sheet_title(SHEETS.get(report, TITLES[report]))
    sub = "la zi" if report == "unpaid" else f"pentru luna {MONTHS[month - 1]} {year}"
    hr = xlsx.header(ws, org.name, org.idno, TITLES[report].upper(), sub, len(cols))
    sums = {j for j, c in enumerate(cols) if c[3]}
    money = {j for j in sums if cols[j][0] not in DAYS}
    body = [[_cell(r.get(k)) if j not in sums else xlsx.num(r.get(k) or 0) for j, (k, *_rest) in enumerate(cols)] for r in rows]
    total = None if report in ("hired-dismissed", "accruals") else "Total"
    end = xlsx.table(ws, hr, [c[1] for c in cols], body, money=money, total=total, sum_cols=sums, widths=[c[2] for c in cols])
    if report == "accruals":  # totalul pe grupe (Calculat / Reținut / Plătit), cu formule
        first, last = hr + 1, end - 1
        for k, g in enumerate(("Calculat", "Reținut", "Plătit")):
            ws.cell(row=end + k, column=2, value=g).font = xlsx.BOLD
            c = ws.cell(row=end + k, column=5, value=f'=SUMIF(B{first}:B{last},"{g}",E{first}:E{last})')
            c.font, c.number_format, c.border = xlsx.BOLD, xlsx.MONEY, xlsx.BOX
        end += 3
        _chess(wb, org, rows, sub)
    if report == "hired-dismissed":
        t = data.get("totals", {})
        ws.cell(row=end + 1, column=1, value=f"Angajați: {t.get('hired', 0)}; concediați: {t.get('dismissed', 0)}").font = xlsx.BOLD
    xlsx.page(ws, hr, f"A{hr + 1}")
    return wb


def _chess(wb: Workbook, org, rows: list[dict], sub: str):
    """Tabel în formă de șah: un rând pe angajat, o coloană pe tipul de calcul (în ordinea grupelor), totaluri pe grupă și pe coloană."""
    ws = wb.create_sheet("Tabel în formă de șah")
    groups = ("Calculat", "Reținut", "Plătit")
    kinds = [(g, k) for g in groups for k in dict.fromkeys(r["kind"] for r in rows if r["group"] == g)]
    people = list(dict.fromkeys(r["person_name"] for r in rows))
    amount: dict = {}
    for r in rows:
        key = (r["person_name"], r["group"], r["kind"])
        amount[key] = amount.get(key, 0) + float(r["amount"])
    head = ["Angajat"]
    spans = []
    for g in groups:
        ks = [k for gg, k in kinds if gg == g]
        if ks:
            spans.append((g, len(head), len(head) + len(ks)))
            head += ks + [f"Total {g.lower()}"]
    hr = xlsx.header(ws, org.name, org.idno, "TABEL ÎN FORMĂ DE ȘAH (ȘAHMATKA): CALCULE ȘI REȚINERI PE ANGAJAȚI", sub, len(head))
    body = []
    for p in people:
        line = [p]
        for g, a, b in spans:
            line += [amount.get((p, g, k), None) for k in head[a:b]]
            line.append(None)  # formula se pune mai jos
        body.append(line)
    money = set(range(1, len(head)))
    end = xlsx.table(ws, hr, head, body, money=money, widths=[28] + [14] * (len(head) - 1))
    from openpyxl.utils import get_column_letter as L

    for i in range(len(people)):
        r = hr + 1 + i
        for _g, a, b in spans:
            c = ws.cell(row=r, column=b + 1, value=f"=SUM({L(a + 1)}{r}:{L(b)}{r})")
            c.number_format, c.font = xlsx.MONEY, xlsx.BOLD
    if people:
        ws.cell(row=end + 1, column=1, value="Rest de plată").font = xlsx.BOLD
        tot = {g: f"{L(b + 1)}{end - 1}" for g, _a, b in spans}
        f = "=" + "-".join(tot[g] for g in groups if g in tot) if "Calculat" in tot else "=0"
        c = ws.cell(row=end + 1, column=2, value=f)
        c.number_format, c.font = xlsx.MONEY, xlsx.BOLD
    xlsx.page(ws, hr, f"B{hr + 1}")
