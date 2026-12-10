"""Piese comune pentru foile Excel tipărite: antet, tabel cu chenar, total cu formule, pagină A4 și numele fișierului."""

import io
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MONEY = "#,##0.00"
THIN = Side(style="thin")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
BOLD = Font(bold=True)
GREY = PatternFill("solid", fgColor="D9D9D9")
HEAD_FILL = PatternFill("solid", fgColor="F2F2F2")


def slug(name: str) -> str:
    """„Grafic 0,6 normă” → „Grafic-0-6-norma” (fără diacritice, ca numele fișierului să se citească peste tot)."""
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9.-]+", "-", ascii_).strip("-") or "document"


def send(wb: Workbook, name: str) -> Response:
    buf = io.BytesIO()
    wb.save(buf)
    return send_bytes(buf.getvalue(), name)


def send_bytes(data: bytes, name: str) -> Response:
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{slug(name)}.xlsx"'})


def sheet_title(text: str) -> str:
    """Numele foii: max. 31 de caractere, fără []:*?/\\."""
    return re.sub(r"[\[\]:*?/\\]", " ", text)[:31] or "Foaie"


def header(ws, org: str, idno: str | None, title: str, sub: str, ncols: int) -> int:
    """Organizația, codul fiscal, titlul și perioada; întoarce primul rând liber."""
    ws["A1"] = org
    ws["A1"].font = Font(bold=True, size=11)
    ws["A2"] = f"Cod fiscal {idno or ''}"
    last = get_column_letter(max(ncols, 1))
    for r, text, font in ((4, title, Font(bold=True, size=13)), (5, sub, Font(size=10))):
        ws.merge_cells(f"A{r}:{last}{r}")
        ws[f"A{r}"] = text
        ws[f"A{r}"].font = font
        ws[f"A{r}"].alignment = Alignment(horizontal="center")
    return 7


def num(v):
    """Text cu număr → număr (ca Excel să poată aduna); altfel textul neschimbat."""
    if isinstance(v, (int, float)) or v is None:
        return v
    if isinstance(v, Decimal):
        return float(v)
    try:
        return float(Decimal(str(v)))
    except (InvalidOperation, ValueError):
        return v


def table(ws, row: int, head: list[str], rows: list[list], money: set[int] = frozenset(), total: str | None = "Total",
          sum_cols: set[int] | None = None, widths: list[float] | None = None, total_label_col: int = 0) -> int:
    """Tabel cu chenar de la rândul `row`; coloanele `money` (indice de la 0) au format de bani, `sum_cols` (implicit
    `money`) primesc =SUM în rândul de total. Întoarce rândul de după tabel."""
    for j, h in enumerate(head, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font, c.border, c.fill = BOLD, BOX, HEAD_FILL
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    ws.row_dimensions[row].height = 30 if max((len(h) for h in head), default=0) < 30 else 45
    r0 = row + 1
    for i, values in enumerate(rows):
        for j, v in enumerate(values):
            c = ws.cell(row=r0 + i, column=j + 1, value=num(v) if j in money else v)
            c.border = BOX
            if j in money:
                c.number_format = MONEY
            c.alignment = Alignment(vertical="top", wrap_text=isinstance(v, str) and len(v) > 40)
    end = r0 + len(rows)
    if total is not None:
        cols = money if sum_cols is None else sum_cols
        for j in range(len(head)):
            c = ws.cell(row=end, column=j + 1)
            c.border, c.font = BOX, BOLD
            if j == total_label_col:
                c.value = total
            elif j in cols:
                col = get_column_letter(j + 1)
                c.value = f"=SUM({col}{r0}:{col}{end - 1})" if rows else 0
                c.number_format = MONEY if j in money else "General"
        end += 1
    for j, w in enumerate(widths or [], 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    return end


def page(ws, head_row: int | None = None, freeze: str | None = None, landscape: bool = True):
    """A4, încape pe lățime; antetul tabelului se repetă pe fiecare pagină."""
    ps = ws.page_setup
    ps.orientation, ps.paperSize = ("landscape" if landscape else "portrait"), ws.PAPERSIZE_A4
    ps.fitToWidth, ps.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    if head_row:
        ws.print_title_rows = f"{head_row}:{head_row}"
    if freeze:
        ws.freeze_panes = freeze


def signatures(ws, row: int, labels: list[str], step: int = 4):
    for k, label in enumerate(labels):
        ws.cell(row=row, column=2 + k * step, value=f"{label} ____________________")
