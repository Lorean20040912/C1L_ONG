"""Exportul raportului în Excel.

Cu formularul finanțatorului încărcat: se completează o copie a lui — foile „#N Raport (transfer T)” pe
blocurile liniilor de buget (rândurile-șablon `zz.ll.aaaa` / `xx` se înlocuiesc; dacă nu ajung, se inserează
rânduri și formulele din tot fișierul se mută corect), cursul tranșei, antetul, coloana raportului din foaia
de sinteză. Fără formular: un fișier curat cu aceeași structură (sinteză + detalii pe linii cu subtotaluri).
"""

import io
import re
from collections import defaultdict
from copy import copy
from datetime import date
from decimal import Decimal

from app.donor_reports.budget_parse import codes_in, norm, norm_code

REF = re.compile(r"(?P<sheet>'(?:[^']|'')+'|[A-Za-z0-9_.#]+)?(?P<bang>!)?(?P<c1>\$?)(?P<col>[A-Z]{1,3})(?P<c2>\$?)(?P<row>\d+)(?![\d(A-Za-z_])")


def _sheet_name(raw: str | None) -> str | None:
    if not raw:
        return None
    return raw[1:-1].replace("''", "'") if raw.startswith("'") else raw


def shift_formulas(wb, target, at: int, n: int) -> None:
    """După inserarea a `n` rânduri în foaia `target` la rândul `at`: referințele la rândurile ≥ `at` cresc cu `n`."""

    def fix(formula: str, here) -> str:
        out, pos = [], 0
        in_str = False
        for m in REF.finditer(formula):
            seg = formula[pos:m.start()]
            in_str ^= seg.count('"') % 2 == 1
            out.append(seg)
            pos = m.end()
            token = m.group(0)
            if in_str:
                out.append(token)
                continue
            sheet = _sheet_name(m.group("sheet")) if m.group("bang") else None
            if m.group("sheet") and not m.group("bang"):
                out.append(token)  # nume de funcție sau text, nu referință
                continue
            refers = (sheet == target.title) if sheet else (here is target)
            row = int(m.group("row"))
            if refers and row >= at:
                row += n
            prefix = (m.group("sheet") + "!") if m.group("bang") else ""
            out.append(f"{prefix}{m.group('c1')}{m.group('col')}{m.group('c2')}{row}")
        out.append(formula[pos:])
        return "".join(out)

    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    c.value = fix(c.value, ws)


def insert_rows(wb, ws, at: int, n: int) -> None:
    merged = list(ws.merged_cells.ranges)
    for mr in merged:
        ws.merged_cells.remove(mr)
    heights = {i: ws.row_dimensions[i].height for i in range(at, ws.max_row + 1) if ws.row_dimensions[i].height}
    ws.insert_rows(at, n)
    shift_formulas(wb, ws, at, n)
    for i, h in sorted(heights.items(), reverse=True):
        ws.row_dimensions[i + n].height = h
    for mr in merged:
        if mr.min_row >= at:
            mr.shift(0, n)
        elif mr.max_row >= at:
            mr.expand(down=n)
        ws.merged_cells.add(mr)


def _resolve(wb, ws, value):
    """Valoarea unei celule-formulă simple `='Foaie'!A21` (fără calcul)."""
    if isinstance(value, str) and value.startswith("="):
        m = re.fullmatch(r"=\s*(?:('(?:[^']|'')+'|[A-Za-z0-9_.#]+)!)?\$?([A-Z]{1,3})\$?(\d+)\s*", value)
        if m:
            sh = wb[_sheet_name(m.group(1))] if m.group(1) and _sheet_name(m.group(1)) in wb.sheetnames else ws
            return sh, f"{m.group(2)}{m.group(3)}", sh[f"{m.group(2)}{m.group(3)}"].value
    return None, None, value


def _sheet_no(ws) -> tuple[int | None, int | None]:
    t = norm(ws.title)
    m = re.search(r"#\s*(\d+)", t)
    tm = re.search(r"transfer\s*(\d+)", t)
    return (int(m.group(1)) if m and "raport" in t else None), (int(tm.group(1)) if tm else None)


def _period_of(wb, ws) -> set[date]:
    """Datele din antetul foii (rezolvând formulele simple) — ca să recunoaștem perioada raportului."""
    found: set[date] = set()
    for r in range(1, min(ws.max_row, 16) + 1):
        for c in range(1, min(ws.max_column, 10) + 1):
            _, _, v = _resolve(wb, ws, ws.cell(r, c).value)
            for d, m, y in re.findall(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", str(v or "")):
                try:
                    found.add(date(int(y), int(m), int(d)))
                except ValueError:
                    pass
    return found


def _detail_sheets(wb, number: int, start: date | None = None) -> dict[int | None, object]:
    """Foile de completat pentru raport, pe tranșe. Un raport financiar poate avea mai multe „rapoarte de cheltuieli”
    (câte unul pe transfer) — se recunosc după perioada din antet; altfel după numărul din numele foii."""
    out: dict[int | None, object] = {}
    for ws in wb.worksheets:
        k, t = _sheet_no(ws)
        if k is None or ws.max_row <= 5:
            continue
        if start is not None and start in _period_of(wb, ws):
            out[t] = ws
    if out:
        return out
    for ws in wb.worksheets:
        k, t = _sheet_no(ws)
        if k == number:
            out[t] = ws
    return out


def _header_row(ws) -> int | None:
    for r in range(1, min(ws.max_row, 60) + 1):
        v = ws.cell(r, 1).value
        if isinstance(v, str) and "linia de buget" in norm(v):
            return r
    return None


def _columns(ws, hr: int) -> dict[str, int]:
    cols = {"code": 1, "date": 2, "doc": 3, "docs": 4, "payee": 5, "desc": 6, "mdl": 7, "eur": 8, "rate": 9}
    for r in (hr, hr + 1):
        for c in range(1, min(ws.max_column, 20) + 1):
            t = norm(ws.cell(r, c).value)
            if not t:
                continue
            if t.startswith("data"):
                cols["date"] = c
            elif "nr. doc" in t or "nr doc" in t:
                cols["doc"] = c
            elif "denumirea" in t:
                cols["docs"] = c
            elif "vinzatorul" in t or "vanzatorul" in t or "destinatarul" in t:
                cols["payee"] = c
            elif "descrierea" in t:
                cols["desc"] = c
            elif t == "mdl":
                cols["mdl"] = c
            elif t == "eur" or t == "usd":
                cols["eur"] = c
    return cols


def _blocks(wb, ws, hr: int) -> list[dict]:
    """Blocurile foii: antet (linia), rândurile de completat, rândul SUBTOTAL."""
    blocks, cur = [], None
    for r in range(hr + 2, ws.max_row + 1):
        a = ws.cell(r, 1).value
        ta = norm(a)
        if ta.startswith("subtotal pentru") or ta.startswith("total"):
            cur = None
            continue
        if ta.startswith("subtotal"):
            if cur is not None:
                cur["subtotal"] = r
                blocks.append(cur)
            cur = None
            continue
        if ta.startswith(("tabel", "administrator", "contabil")):
            break
        sh, ref, val = _resolve(wb, ws, a)
        if sh is not None and sh is not ws:
            cur = {"head": r, "codes": codes_in(val) or ([norm_code(val)] if norm_code(val) else []), "summary": (sh.title, ref),
                   "items": [], "label": str(val or "")}  # fmt: skip
            continue
        if cur is not None:
            cur["items"].append(r)
    return blocks


def _set(ws, r: int, c: int, v) -> None:
    from openpyxl.cell.cell import MergedCell

    cell = ws.cell(r, c)
    if not isinstance(cell, MergedCell):
        cell.value = v


def _covers(block_codes: list[str], code: str | None) -> bool:
    if not code:
        return False
    c = code.strip(".")
    return any(c == b or c.startswith(b + ".") for b in block_codes)


def fill_template(template: bytes, view: dict) -> tuple[bytes, list[str]]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(template))
    notes: list[str] = []
    rep = view["report"]
    number = int(rep["number"])
    rows = [r for r in view["rows"] if not r["excluded"]]
    by_tr: dict = defaultdict(list)
    for r in rows:
        by_tr[r["tranche_no"]].append(r)
    start = date.fromisoformat(rep["period_start"]) if rep.get("period_start") else None
    sheets = _detail_sheets(wb, number, start)
    usable = {k: ws for k, ws in sheets.items() if ws.max_row > 5}
    if not usable:
        src = None
        for ws in wb.worksheets:
            m = re.search(r"#\s*(\d+)", ws.title)
            if m and int(m.group(1)) < number and ws.max_row > 5 and _header_row(ws):
                src = ws
        if src is None:
            raise ValueError("În formular nu există nicio foaie „#N Raport” completabilă")
        for k, ws in sheets.items():
            wb.remove(ws)
        usable = {}
        for t in sorted({k for k in by_tr} or {None}, key=lambda x: x or 0):
            new = wb.copy_worksheet(src)
            new.title = f"#{number}Raport (transfer {t})" if t else f"#{number}Raport"
            usable[t] = new
            for b in _blocks(wb, new, _header_row(new)):
                for ir in b["items"]:
                    for c in range(1, 8):
                        _set(new, ir, c, None)
        notes.append(f"Foaia raportului #{number} lipsea în formular — am făcut-o după „{src.title}”.")
    # rândurile fiecărei tranșe merg pe foaia ei; tranșă fără foaie → prima foaie
    plan: dict = defaultdict(list)
    keys = sorted(usable, key=lambda x: x or 0)
    for t, rs in by_tr.items():
        plan[t if t in usable else keys[0]].extend(rs)
    summary_cells: dict = defaultdict(list)
    for t, ws in usable.items():
        hr = _header_row(ws)
        if hr is None:
            notes.append(f"Foaia „{ws.title}”: nu am găsit capul tabelului („Linia de buget”).")
            continue
        cols = _columns(ws, hr)
        rate = next((Decimal(r["rate"]) for r in plan.get(t, []) if r["rate"]), None)
        for r in range(1, hr):
            label = norm(ws.cell(r, 1).value)
            target = ws.cell(r, 4)
            if not label:
                continue
            if label.startswith("nr. si data prezentarii") and not str(target.value or "").startswith("="):
                target.value = f"Raport nr.{number} din {date.fromisoformat(rep['report_date']):%d.%m.%Y}" if rep["report_date"] else f"Raport nr.{number}"
            elif label.startswith("raportul de cheltuieli") and not str(target.value or "").startswith("="):
                target.value = f"#{number}"
            elif label.startswith("transferul") and t and not str(target.value or "").startswith("="):
                target.value = f"#{t}"
            elif label.startswith("cursul transei") and rate:
                sh, ref, _ = _resolve(wb, ws, target.value)
                (sh[ref] if sh is not None else target).value = float(rate)
        blocks = _blocks(wb, ws, hr)
        placed: set[str] = set()
        mine = sorted(plan.get(t, []), key=lambda r: (r["pay_date"] or "9999", r["pay_doc"] or ""))
        offset = 0
        for b in blocks:
            b = {**b, "head": b["head"] + offset, "subtotal": b["subtotal"] + offset, "items": [i + offset for i in b["items"]]}
            want = [r for r in mine if r["id"] not in placed and _covers(b["codes"], r["code"])]
            for r in want:
                placed.add(r["id"])
            items = list(b["items"])
            if len(want) > len(items):
                extra = len(want) - len(items)
                at = items[-1] if items else b["subtotal"]
                tmpl_row = at
                insert_rows(wb, ws, at, extra)
                offset += extra
                for k in range(extra):
                    nr = at + k
                    src_r = tmpl_row + extra
                    for c in range(1, ws.max_column + 1):
                        s, d = ws.cell(src_r, c), ws.cell(nr, c)
                        if s.has_style:
                            d._style = copy(s._style)
                        if isinstance(s.value, str) and s.value.startswith("="):
                            d.value = re.sub(rf"(?<![A-Z$])(\$?[A-Z]{{1,3}}){src_r}(?!\d)", rf"\g<1>{nr}", s.value)
                items = list(range(b["items"][0], b["items"][0] + len(want))) if items else list(range(at, at + extra))
                if not b["items"]:
                    st = b["subtotal"] + extra
                    for key in ("mdl", "eur"):
                        col = openpyxl.utils.get_column_letter(cols[key])
                        _set(ws, st, cols[key], f"=SUM({col}{items[0]}:{col}{items[-1]})")
                b["subtotal"] += extra
            if items:
                lo, hi = items[0], items[-1]
                for mr in list(ws.merged_cells.ranges):
                    if mr.min_row >= lo and mr.max_row <= hi and mr.max_col <= cols["mdl"]:
                        ws.unmerge_cells(str(mr))
            for ir in items:
                for key in ("code", "date", "doc", "docs", "payee", "desc", "mdl"):
                    _set(ws, ir, cols[key], None)
            single = len(b["codes"]) == 1
            for n, (ir, r) in enumerate(zip(items, want, strict=False), start=1):
                base = b["codes"][0] if single else (r["code"] or "")
                _set(ws, ir, cols["code"], f"{base}.{n}." if single else f"{base}.")
                _set(ws, ir, cols["date"], date.fromisoformat(r["pay_date"]) if r["pay_date"] else None)
                ws.cell(ir, cols["date"]).number_format = "dd.mm.yyyy"
                _set(ws, ir, cols["doc"], r["pay_doc"])
                _set(ws, ir, cols["docs"], r["docs_text"])
                _set(ws, ir, cols["payee"], r["payee"])
                _set(ws, ir, cols["desc"], r["description"])
                _set(ws, ir, cols["mdl"], float(r["amount_mdl"]))
                if r["rate"] and rate and Decimal(r["rate"]) != rate:
                    _set(ws, ir, cols["rate"], float(r["rate"]))
                eur_c = ws.cell(ir, cols["eur"])
                if not (isinstance(eur_c.value, str) and eur_c.value.startswith("=")) and r["amount_eur"]:
                    eur_c.value = float(r["amount_eur"])
            if b.get("summary"):
                summary_cells[b["summary"]].append((ws.title, b["subtotal"], cols, _sheet_no(ws)[0] or number))
        left = [r for r in mine if r["id"] not in placed]
        if left:
            codes = ", ".join(sorted({r["code"] or "fără linie" for r in left}))
            notes.append(f"Foaia „{ws.title}”: {len(left)} plăți nu au loc în niciun bloc (liniile {codes}) — sunt în foaia „Neplasate”.")
            extra_ws = wb["Neplasate"] if "Neplasate" in wb.sheetnames else wb.create_sheet("Neplasate")
            if extra_ws.max_row == 1 and extra_ws.cell(1, 1).value is None:
                extra_ws.append(["Linia", "Data", "Nr. doc. plată", "Documente", "Destinatar", "Descriere", "MDL", "Curs", "EUR"])
            for r in left:
                extra_ws.append([r["code"], r["pay_date"], r["pay_doc"], r["docs_text"], r["payee"], r["description"],
                                 float(r["amount_mdl"]), float(r["rate"]) if r["rate"] else None, float(r["amount_eur"]) if r["amount_eur"] else None])  # fmt: skip
    # foaia de sinteză: coloanele raportului #N trimit la subtotaluri
    for (sheet, ref), parts in summary_cells.items():
        sws = wb[sheet]
        m = re.match(r"([A-Z]+)(\d+)", ref)
        srow = int(m.group(2))
        by_no: dict = defaultdict(list)
        for t, st, cols, k in parts:
            by_no[k].append((t, st, cols))
        for k, group in by_no.items():
            col = None
            for r in range(1, min(sws.max_row, 40) + 1):
                for c in range(1, sws.max_column + 1):
                    if re.search(rf"raport de cheltuieli #\s*{k}(?!\d)", norm(sws.cell(r, c).value)):
                        col = c
                        break
                if col:
                    break
            if col is None:
                continue
            for j, key in enumerate(("mdl", "eur")):
                formula = "=" + "+".join(f"'{t}'!{openpyxl.utils.get_column_letter(cols[key])}{st}" for t, st, cols in group)
                _set(sws, srow, col + j, formula)
    for ws in wb.worksheets:
        bad = sum(1 for row in ws.iter_rows() for c in row if isinstance(c.value, str) and "#REF!" in c.value)
        if bad:
            notes.append(f"Foaia „{ws.title}” are {bad} formule stricate (#REF!) chiar în formular — verificați-le.")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), notes


def own_workbook(view: dict) -> bytes:
    """Raportul fără formularul finanțatorului: sinteză + detalii pe linii, cu formule."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = openpyxl.Workbook()
    head_fill = PatternFill("solid", fgColor="E8EEF5")
    bold = Font(bold=True)
    thin = Side(style="thin", color="B8C2CC")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")
    rep, grant = view["report"], view["grant"]
    cur = grant["currency"]
    ws = wb.active
    ws.title = "Raport financiar"
    ws.append([f"Raport financiar nr. {rep['number']}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Proiectul: {grant['code']} {grant['title']}"])
    ws.append([f"Perioada: {date.fromisoformat(rep['period_start']):%d.%m.%Y} – {date.fromisoformat(rep['period_end']):%d.%m.%Y}"])
    ws.append([])
    hdr = ["Cod", "Linia de buget", f"Buget, {cur}", f"Raportat anterior, {cur}", "Acest raport, MDL", f"Acest raport, {cur}",
           f"Total cheltuit, {cur}", f"Rest, {cur}", "% utilizare"]  # fmt: skip
    ws.append(hdr)
    for c in ws[5]:
        c.font, c.fill, c.border, c.alignment = bold, head_fill, box, wrap
    for s in view["summary"]:
        ws.append([s["code"], s["name"], float(s["planned"]), float(s["prev"]), float(s["this_mdl"]), float(s["this"]),
                   float(s["total"]), float(s["left"]), (s["percent"] or 0) / 100])  # fmt: skip
        row = ws.max_row
        for c in ws[row]:
            c.border = box
            if s["is_group"]:
                c.font = bold
        ws.cell(row, 9).number_format = "0%"
        for k in range(3, 9):
            ws.cell(row, k).number_format = "#,##0.00"
    m = view["money"]
    ws.append([])
    for label, v in (("Primit de la finanțator, MDL", m["received_mdl"]), ("Cheltuit în rapoartele anterioare, MDL", m["spent_before_mdl"]),
                     ("Cheltuit în acest raport, MDL", m["spent_mdl"]), ("Sold, MDL", m["balance_mdl"])):  # fmt: skip
        ws.append(["", label, float(v)])
        ws.cell(ws.max_row, 3).number_format = "#,##0.00"
    for col, w in zip("ABCDEFGHI", (10, 60, 14, 14, 14, 14, 14, 14, 10), strict=True):
        ws.column_dimensions[col].width = w

    names = {s["id"]: s for s in view["summary"]}
    by_tr: dict = defaultdict(list)
    for r in view["rows"]:
        if not r["excluded"]:
            by_tr[r["tranche_no"]].append(r)
    for t in sorted(by_tr, key=lambda x: x or 0):
        d = wb.create_sheet((f"#{rep['number']}Raport (transfer {t})" if t else f"#{rep['number']}Raport")[:31])
        rate = next((r["rate"] for r in by_tr[t] if r["rate"]), None)
        d.append([f"Raport despre cheltuieli nr. {rep['number']}" + (f", transferul #{t}" if t else "")])
        d["A1"].font = Font(bold=True, size=13)
        d.append([f"Cursul tranșei: {rate}" if rate else "Cursul tranșei: —"])
        d.append([])
        d.append(["Linia de buget", "Data plății", "Nr. doc. de plată", "Documente confirmative", "Destinatarul plății",
                  "Descrierea", "MDL", cur, "Curs"])  # fmt: skip
        for c in d[4]:
            c.font, c.fill, c.border, c.alignment = bold, head_fill, box, wrap
        groups: dict = defaultdict(list)
        for r in by_tr[t]:
            groups[r["budget_line_id"]].append(r)
        subtotals = []
        for lid in sorted(groups, key=lambda x: [int(p) if p.isdigit() else 0 for p in (names.get(x, {}).get("code") or "999").split(".")]):
            s = names.get(lid)
            d.append([s["code"] if s else "—", s["name"] if s else "Fără linie de buget"])
            d.cell(d.max_row, 1).font = d.cell(d.max_row, 2).font = bold
            first = d.max_row + 1
            for n, r in enumerate(groups[lid], start=1):
                d.append([f"{s['code']}.{n}." if s else "", date.fromisoformat(r["pay_date"]) if r["pay_date"] else None, r["pay_doc"],
                          r["docs_text"], r["payee"], r["description"], float(r["amount_mdl"]), None, float(r["rate"]) if r["rate"] else None])  # fmt: skip
                row = d.max_row
                d.cell(row, 8).value = f"=IF(I{row}>0,ROUND(G{row}/I{row},2),0)"
                d.cell(row, 2).number_format = "dd.mm.yyyy"
                for c in d[row]:
                    c.border, c.alignment = box, wrap
            last = d.max_row
            d.append(["SUBTOTAL", "", "", "", s["code"] if s else "", "", f"=SUM(G{first}:G{last})", f"=SUM(H{first}:H{last})"])
            subtotals.append(d.max_row)
            for c in d[d.max_row]:
                c.font = bold
        d.append(["", "", "", "", "TOTAL", "", "=" + "+".join(f"G{x}" for x in subtotals) if subtotals else 0,
                  "=" + "+".join(f"H{x}" for x in subtotals) if subtotals else 0])  # fmt: skip
        for c in d[d.max_row]:
            c.font = bold
        for col, w in zip("ABCDEFGHI", (12, 12, 16, 40, 24, 44, 12, 12, 8), strict=True):
            d.column_dimensions[col].width = w
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def analyze_template(template: bytes, view: dict) -> dict:
    """Ce a găsit programul în formular: foile raportului, blocurile și liniile fără bloc."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(template))
    number = int(view["report"]["number"])
    start = date.fromisoformat(view["report"]["period_start"]) if view["report"].get("period_start") else None
    sheets = _detail_sheets(wb, number, start)
    found = []
    codes_all: list[str] = []
    for ws in wb.worksheets:
        hr = _header_row(ws)
        if hr is None:
            continue
        bl = _blocks(wb, ws, hr)
        found.append({"sheet": ws.title, "blocks": len(bl), "slots": sum(len(b["items"]) for b in bl),
                      "for_this": ws in sheets.values() and ws.max_row > 5})  # fmt: skip
        codes_all += [c for b in bl for c in b["codes"]]
    line_codes = [s["code"] for s in view["summary"] if not s["is_group"]]
    missing = [c for c in line_codes if not _covers(codes_all, c)]
    return {"sheets": found, "this_report_sheet": any(f["for_this"] for f in found), "lines_without_block": missing}


# ───────────── previzualizarea fișierului completat ─────────────

CELL = re.compile(r"(?:('(?:[^']|'')+'|[A-Za-z0-9_.#]+)!)?\$?([A-Z]{1,3})\$?(\d+)")


def _evaluator(wb):
    """Calcul minim pentru previzualizare: referințe (și din alte foi), SUM/SUBTOTAL pe intervale, + − × ÷.
    Ce nu se poate calcula rămâne formulă (în Excel se calculează la deschidere)."""
    from openpyxl.utils import column_index_from_string

    memo: dict = {}

    def cell(ws, col: str, row: int, depth: int):
        key = (ws.title, col, row)
        if key not in memo:
            memo[key] = None  # ciclu → necalculabil
            memo[key] = value(ws, ws[f"{col}{row}"].value, depth + 1)
        return memo[key]

    def rng(ws, a: str, b: str, depth: int) -> float | None:
        ma, mb = CELL.fullmatch(a), CELL.fullmatch(b)
        if not (ma and mb):
            return None
        sh = wb[_sheet_name(ma.group(1))] if ma.group(1) and _sheet_name(ma.group(1)) in wb.sheetnames else ws
        c1, c2 = sorted((column_index_from_string(ma.group(2)), column_index_from_string(mb.group(2))))
        r1, r2 = sorted((int(ma.group(3)), int(mb.group(3))))
        if (r2 - r1 + 1) * (c2 - c1 + 1) > 5000:
            return None
        total = 0.0
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                v = cell(sh, sh.cell(r, c).column_letter, r, depth)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    total += v
        return total

    def value(ws, v, depth: int = 0):
        if not (isinstance(v, str) and v.startswith("=")):
            return float(v) if isinstance(v, Decimal) else v
        if depth > 40:
            return None
        expr = v[1:].strip()
        expr = re.sub(r"(?i)\b(?:SUM|SUBTOTAL\(\s*\d+\s*,)\s*\(?\s*([^():,]+):([^():,]+)\s*\)\)?",
                      lambda m: repr(rng(ws, m.group(1).strip(), m.group(2).strip(), depth) or 0.0), expr)  # fmt: skip

        def ref(m):
            sh = wb[_sheet_name(m.group(1))] if m.group(1) and _sheet_name(m.group(1)) in wb.sheetnames else ws
            got = cell(sh, m.group(2), int(m.group(3)), depth)
            if isinstance(got, (int, float)) and not isinstance(got, bool):
                return repr(float(got))
            if got is None:
                return "0.0"
            raise ValueError("text")

        try:
            expr = CELL.sub(ref, expr)
        except ValueError:
            m = CELL.fullmatch(v[1:].strip())  # o referință simplă la un text (ex. codul liniei din sinteză)
            if m:
                sh = wb[_sheet_name(m.group(1))] if m.group(1) and _sheet_name(m.group(1)) in wb.sheetnames else ws
                return cell(sh, m.group(2), int(m.group(3)), depth)
            return None
        if not re.fullmatch(r"[\d.\s+\-*/()e]+", expr):
            return None
        try:
            return float(eval(expr, {"__builtins__": {}}, {}))  # noqa: S307 — doar cifre și + − × ÷ (verificat mai sus)
        except (ArithmeticError, SyntaxError, ValueError):
            return None

    return value


def preview(data: bytes, view: dict, max_rows: int = 160, max_cols: int = 12) -> list[dict]:
    """Foile raportului din fișierul completat (sinteza + foile acestui raport), ca tabele de afișat."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data))
    rep = view["report"]
    start = date.fromisoformat(rep["period_start"])
    sheets = [wb.worksheets[0]]
    for ws in _detail_sheets(wb, rep["number"], start).values():
        if ws not in sheets:
            sheets.append(ws)
    if "Neplasate" in wb.sheetnames:
        sheets.append(wb["Neplasate"])
    calc = _evaluator(wb)
    out = []
    for ws in sheets:
        rows = []
        last = 0
        for r in range(1, min(ws.max_row, max_rows) + 1):
            line = []
            for c in range(1, min(ws.max_column, max_cols) + 1):
                raw = ws.cell(r, c).value
                v = calc(ws, raw)
                if isinstance(v, (date,)):
                    v = v.strftime("%d.%m.%Y")
                elif isinstance(v, float):
                    v = round(v, 2)
                line.append({"v": v, "f": isinstance(raw, str) and raw.startswith("=")} if v is not None or raw is not None else None)
            if any(x and x["v"] not in (None, "") for x in line):
                last = len(rows) + 1
            rows.append(line)
        out.append({"name": ws.title, "rows": rows[:last], "cut": ws.max_row > max_rows})
    return out
