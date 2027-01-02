"""Raportul ca tabel: structura comună a rapoartelor L7 (JSON pentru ecran, Excel, PDF).

Un rând poate avea `drill` (decriptarea: ce se deschide la click) și `cell_drill` pe coloană.
Coloanele `money` / `num` se însumează în ecran (sumarea automată) și se aliniază la dreapta.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core.xlsx import sheet_title

BOLD = Font(bold=True)
HEADER_FILL = PatternFill("solid", fgColor="DDE6F0")
SUB_FILL = PatternFill("solid", fgColor="F1F4F8")

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass
class Col:
    key: str
    label: str
    kind: str = "text"  # text | money | num | date | pct
    width: int = 14


@dataclass
class Row:
    cells: dict[str, Any]
    level: int = 0
    bold: bool = False
    drill: dict | None = None
    cell_drill: dict[str, dict] | None = None
    subtotal: bool = False  # rând de subtotal: nu intră în sumarea selecției / totaluri


@dataclass
class Table:
    code: str
    title: str
    subtitle: str = ""
    columns: list[Col] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    totals: dict[str, Any] | None = None
    checks: list[dict] = field(default_factory=list)  # {label, ok, expected, actual}
    notes: list[str] = field(default_factory=list)
    params: dict[str, str] = field(default_factory=dict)

    def to_json(self) -> dict:
        return {
            "code": self.code, "title": self.title, "subtitle": self.subtitle,
            "columns": [vars(c) for c in self.columns],
            "rows": [
                {"cells": {k: _j(v) for k, v in r.cells.items()}, "level": r.level, "bold": r.bold,
                 "drill": r.drill, "cell_drill": r.cell_drill, "subtotal": r.subtotal}  # fmt: skip
                for r in self.rows
            ],
            "totals": None if self.totals is None else {k: _j(v) for k, v in self.totals.items()},
            "checks": [{**c, "expected": _j(c.get("expected")), "actual": _j(c.get("actual"))} for c in self.checks],
            "notes": self.notes, "params": self.params,
        }  # fmt: skip


def _j(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, date):
        return v.isoformat()
    return v


def fmt_money(v: Any) -> str:
    """„1 234,56” ca în 1C."""
    if v is None or v == "":
        return ""
    n = Decimal(str(v))
    int_part, frac = f"{abs(n):.2f}".split(".")
    groups = f"{int(int_part):,}".replace(",", " ")
    return f"{'-' if n < 0 else ''}{groups},{frac}"


def fmt_cell(col: Col, v: Any) -> str:
    if v is None or v == "":
        return ""
    if col.kind == "money":
        return fmt_money(v)
    if col.kind == "date" and isinstance(v, date):
        return f"{v:%d.%m.%Y}"
    if col.kind == "num":
        d = Decimal(str(v))
        return f"{d.normalize():f}".replace(".", ",") if d == d.to_integral() or True else str(v)
    if isinstance(v, Decimal):
        return f"{v:f}"  # niciodată „2E+1”
    return str(v)


def plain(d: Decimal | None) -> Decimal | None:
    """Decimal fără zerouri inutile și fără notație științifică: 20.00 → 20, 8.50 → 8.5 (nu „2E+1”)."""
    return None if d is None else Decimal(f"{Decimal(d).normalize():f}")


def _xl(col: Col, v: Any) -> Any:
    if v is None or v == "":
        return None
    if col.kind in ("money", "num", "pct"):
        return float(Decimal(str(v)))
    if col.kind == "date" and isinstance(v, date):
        return f"{v:%d.%m.%Y}"
    return v


def to_xlsx(t: Table) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title(t.title).strip() or "Raport"
    ws.append([t.title])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append([t.subtitle])
    ws.append([])
    ws.append([c.label for c in t.columns])
    for cell in ws[ws.max_row]:
        cell.font, cell.fill = BOLD, HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for r in t.rows:
        ws.append([_xl(c, r.cells.get(c.key)) for c in t.columns])
        for cell in ws[ws.max_row]:
            if r.bold or r.subtotal:
                cell.font = BOLD
            if r.subtotal:
                cell.fill = SUB_FILL
        if r.level and t.columns:
            ws.cell(row=ws.max_row, column=1).alignment = Alignment(indent=r.level)
    for i, c in enumerate(t.columns, start=1):
        if c.kind in ("money", "num"):
            for row in ws.iter_rows(min_row=5, min_col=i, max_col=i):
                row[0].number_format = "#,##0.00" if c.kind == "money" else "General"
    if t.totals is not None:
        ws.append([_xl(c, t.totals.get(c.key)) if c.key in t.totals else None for c in t.columns])
        label_col = next((i for i, c in enumerate(t.columns) if c.kind == "text" and c.key not in t.totals), 0)
        if ws.cell(row=ws.max_row, column=label_col + 1).value is None:
            ws.cell(row=ws.max_row, column=label_col + 1).value = "Total"
        for cell in ws[ws.max_row]:
            cell.font, cell.fill = BOLD, HEADER_FILL
    if t.checks:
        ws.append([])
        ws.append(["Sume de control"])
        ws.cell(row=ws.max_row, column=1).font = BOLD
        for c in t.checks:
            ws.append([("OK — " if c["ok"] else "EROARE — ") + c["label"], c.get("expected"), c.get("actual")])
    for n in t.notes:
        ws.append([n])
    for i, c in enumerate(t.columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = c.width
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


_FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
_fonts_ready = False


def _register_fonts() -> tuple[str, str]:
    """DejaVu (diacritice românești) dacă e instalat; altfel Helvetica (fără ș / ț corecte)."""
    global _fonts_ready
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    regular, bold = _FONT_DIR / "DejaVuSans.ttf", _FONT_DIR / "DejaVuSans-Bold.ttf"
    if not (regular.exists() and bold.exists()):
        return "Helvetica", "Helvetica-Bold"
    if not _fonts_ready:
        pdfmetrics.registerFont(TTFont("DejaVu", str(regular)))
        pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(bold)))
        _fonts_ready = True
    return "DejaVu", "DejaVu-Bold"


def to_pdf(t: Table, org_name: str = "") -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, TableStyle
    from reportlab.platypus import Table as PdfTable

    font, bold = _register_fonts()
    small = ParagraphStyle("s", fontName=font, fontSize=7, leading=9)
    cell_style = ParagraphStyle("c", fontName=font, fontSize=7, leading=8.5)
    head_style = ParagraphStyle("h", fontName=bold, fontSize=7, leading=8.5)
    title_style = ParagraphStyle("t", fontName=bold, fontSize=12, leading=15)
    sub_style = ParagraphStyle("st", fontName=font, fontSize=8, leading=10, textColor=colors.HexColor("#444444"))

    n = len(t.columns)
    wide = n > 6 or sum(c.width for c in t.columns) > 90
    page = landscape(A4) if wide else A4
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=page, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=14 * mm, title=t.title)
    avail = page[0] - 24 * mm
    total_w = sum(c.width for c in t.columns) or 1
    widths = [avail * c.width / total_w for c in t.columns]

    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def para(text: str, col: Col, style: ParagraphStyle, right: bool) -> Paragraph:
        st = ParagraphStyle("x", parent=style, alignment=2 if right else 0)
        return Paragraph(esc(text), st)

    data = [[Paragraph(esc(c.label), ParagraphStyle("hh", parent=head_style, alignment=2 if c.kind in ("money", "num") else 0)) for c in t.columns]]
    styles: list[tuple] = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DDE6F0")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#7A8CA0")),
        ("GRID", (0, 1), (-1, -1), 0.25, colors.HexColor("#C8D0D8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
    for r in t.rows:
        row_cells = []
        for i, c in enumerate(t.columns):
            text = fmt_cell(c, r.cells.get(c.key))
            if i == 0 and r.level:
                text = " " * (2 * r.level) + text
            row_cells.append(para(text, c, ParagraphStyle("b", parent=cell_style, fontName=bold) if (r.bold or r.subtotal) else cell_style, c.kind in ("money", "num")))
        data.append(row_cells)
        if r.subtotal:
            styles.append(("BACKGROUND", (0, len(data) - 1), (-1, len(data) - 1), colors.HexColor("#F1F4F8")))
    if t.totals is not None:
        label_idx = next((i for i, c in enumerate(t.columns) if c.kind == "text" and c.key not in t.totals), 0)
        tot = []
        for i, c in enumerate(t.columns):
            if c.key in t.totals:
                tot.append(para(fmt_cell(c, t.totals[c.key]), c, ParagraphStyle("tb", parent=cell_style, fontName=bold), c.kind in ("money", "num")))
            elif i == label_idx:
                tot.append(Paragraph("Total", ParagraphStyle("tb2", parent=cell_style, fontName=bold)))
            else:
                tot.append("")
        data.append(tot)
        styles.append(("BACKGROUND", (0, len(data) - 1), (-1, len(data) - 1), colors.HexColor("#DDE6F0")))
    story = []
    if org_name:
        story.append(Paragraph(esc(org_name), small))
    story += [Paragraph(esc(t.title), title_style), Paragraph(esc(t.subtitle), sub_style), Spacer(1, 4 * mm)]
    table = PdfTable(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle(styles))
    story.append(table)
    if t.checks:
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph("Sume de control", ParagraphStyle("ck", parent=head_style, fontSize=8)))
        for c in t.checks:
            line = f"{'OK' if c['ok'] else 'EROARE'} — {c['label']}"
            if c.get("expected") is not None or c.get("actual") is not None:
                line += f" (așteptat {fmt_money(c.get('expected'))}, obținut {fmt_money(c.get('actual'))})"
            story.append(Paragraph(esc(line), small))
    for note in t.notes:
        story.append(Paragraph(esc(note), small))

    def footer(canvas, d):  # noqa: ANN001
        canvas.saveState()
        canvas.setFont(font, 7)
        canvas.drawString(12 * mm, 8 * mm, f"ContaHub · {t.title}")
        canvas.drawRightString(page[0] - 12 * mm, 8 * mm, f"Pagina {d.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
