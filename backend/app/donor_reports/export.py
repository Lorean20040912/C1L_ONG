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


def _summary_ws(wb):
    for ws in wb.worksheets:
        for r in range(1, min(ws.max_row, 40) + 1):
            for c in range(1, min(ws.max_column, 60) + 1):
                if re.search(r"raport de cheltuieli #\s*\d", norm(ws.cell(r, c).value)):
                    return ws
    return None


def _span(ws, r: int, c: int) -> tuple[int, int]:
    for mr in ws.merged_cells.ranges:
        if mr.min_row <= r <= mr.max_row and mr.min_col <= c <= mr.max_col:
            return mr.min_col, mr.max_col
    return c, c


def summary_plan(wb, number: int, start: date | None = None) -> dict | None:
    """Din foaia de sinteză: coloana perioadei raportului și rapoartele de cheltuieli din ea — [(nr. foii, transferul)].
    Un raport financiar (o perioadă) poate avea mai multe „rapoarte de cheltuieli”, câte unul pe transfer."""
    sws = _summary_ws(wb)
    if sws is None:
        return None
    groups = []
    for r in range(1, min(sws.max_row, 40) + 1):
        for c in range(1, sws.max_column + 1):
            v = sws.cell(r, c).value
            if norm(v).startswith("perioada raportata"):
                c1, c2 = _span(sws, r, c)
                ds = [date(int(y), int(m), int(d)) for d, m, y in re.findall(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", str(v))]
                groups.append({"row": r, "col": c, "c1": c1, "c2": c2, "dates": ds})
    if not groups:
        return None
    groups.sort(key=lambda g: g["c1"])
    pick = next((g for g in groups if start is not None and start in g["dates"]), None)
    if pick is None and 0 < number <= len(groups) and start is None:
        pick = groups[number - 1]
    if pick is None:
        return None
    expense = []
    for r in range(pick["row"], pick["row"] + 4):
        for c in range(pick["c1"], pick["c2"] + 1):
            t = norm(sws.cell(r, c).value)
            m = re.search(r"raport de cheltuieli #\s*(\d+)", t)
            if m:
                tm = re.search(r"transfer\s*#?\s*(\d+)", t)
                expense.append((int(m.group(1)), int(tm.group(1)) if tm else None, c))
    return {"summary": sws, "period_cell": f"{sws.cell(pick['row'], pick['col']).coordinate}", "expense": expense, "dates": pick["dates"]}


def _rate_cell(sws, transfer: int | None) -> str | None:
    """Celula cursului tranșei în sinteză: sub coloana „Acordat (transfer #t)”, pe rândul „Curs”."""
    if transfer is None:
        return None
    for r in range(1, min(sws.max_row, 40) + 1):
        for c in range(1, sws.max_column + 1):
            t = norm(sws.cell(r, c).value)
            if t.startswith("acordat") and re.search(rf"transfer\s*#?\s*{transfer}(?!\d)", t):
                for rr in range(r + 1, sws.max_row + 1):
                    if norm(sws.cell(rr, c).value) == "curs":
                        return sws.cell(rr, c + 1).coordinate
    return None


def _detail_sheets(wb, number: int, start: date | None = None) -> dict[int | None, object]:
    """Foile de completat pentru raport, pe tranșe. Un raport financiar poate avea mai multe „rapoarte de cheltuieli”
    (câte unul pe transfer) — se recunosc după perioada din antet, apoi după coloanele perioadei din foaia de sinteză
    (inclusiv foile încă goale sau lipsă — valoarea e atunci numele foii de făcut), apoi după numărul din numele foii."""
    out: dict[int | None, object] = {}
    for ws in wb.worksheets:
        k, t = _sheet_no(ws)
        if k is None or ws.max_row <= 5:
            continue
        if start is not None and start in _period_of(wb, ws):
            out[t] = ws
    if out:
        return out
    plan = summary_plan(wb, number, start)
    if plan and plan["expense"]:
        for k, t, _ in plan["expense"]:
            ws = next((w for w in wb.worksheets if _sheet_no(w)[0] == k), None)
            out[t] = ws if ws is not None else f"#{k}Raport (transfer {t})" if t else f"#{k}Raport"
        return out
    if plan is not None:  # perioada există în sinteză, dar fără rapoarte de cheltuieli — nu scriem peste alte foi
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


def _shift_merges(ws, at: int, delta: int, drop_from: int | None = None, drop_to: int | None = None) -> None:
    for mr in list(ws.merged_cells.ranges):
        if drop_from is not None and mr.min_row >= drop_from and mr.max_row <= drop_to:
            ws.merged_cells.remove(mr)
        elif mr.min_row >= at:
            ws.merged_cells.remove(mr)
            mr.shift(0, delta)
            ws.merged_cells.add(mr)


def _total_row(ws, hr: int) -> int | None:
    for r in range(hr, ws.max_row + 1):
        for c in range(1, 8):
            if norm(ws.cell(r, c).value).startswith("total raport"):
                return r
    return None


def build_sheet(wb, src, title: str, index: int, rows: list[dict], plan: dict, k: int, t: int | None) -> object:
    """Foaia „#k Raport (transfer t)” lipsă sau goală, făcută după o foaie completată: același cap, aceleași stiluri,
    câte un bloc (antet → rânduri goale → SUBTOTAL) pentru fiecare linie cu plăți, grupat pe categorii, cu
    „SUBTOTAL PENTRU” și „TOTAL Raport”. Rândurile se completează apoi ca în orice foaie a formularului."""
    from openpyxl.utils import get_column_letter

    sws = plan["summary"]
    new = wb.copy_worksheet(src)
    new.title = title[:31]
    wb.move_sheet(new, offset=index - wb.index(new))
    hr = _header_row(new)
    cols = _columns(new, hr)
    total = _total_row(new, hr)
    # rândurile-model din foaia sursă
    kinds: dict[str, int] = {}
    for r in range(hr + 2, total):
        a = new.cell(r, 1).value
        ta = norm(a)
        sh, ref, val = _resolve(wb, new, a)
        if sh is not None and sh is not new:
            key = "cat" if "." not in (norm_code(val) or "") else "line"
            kinds.setdefault(key, r)
        elif ta.startswith("subtotal pentru"):
            kinds.setdefault("catsub", r)
        elif ta.startswith("subtotal"):
            kinds.setdefault("sub", r)
        elif "line" in kinds:
            kinds.setdefault("item", r)
    kinds.setdefault("cat", kinds.get("line", hr + 2))
    kinds.setdefault("item", kinds.get("line", hr + 2) + 1)
    kinds.setdefault("catsub", kinds.get("sub", total))
    width = max(new.max_column, 9)
    styles = {kk: ([copy(new.cell(r, c)._style) for c in range(1, width + 1)], new.row_dimensions[r].height) for kk, r in kinds.items()}
    rate_ref = None
    for r in (hr, hr + 1):
        v = new.cell(r, cols["rate"]).value
        if isinstance(v, str) and v.startswith("="):
            rate_ref = f"${get_column_letter(cols['rate'])}${r}"
    # structura nouă: categorii → linii cu plăți
    srows = []
    for r in range(1, sws.max_row + 1):
        code = sws.cell(r, 1).value
        if norm(sws.cell(r, 2).value).startswith("total"):
            break
        cs = codes_in(code) or ([norm_code(code)] if norm_code(code) else [])
        if cs and isinstance(sws.cell(r, 2).value, str):
            srows.append((r, cs, "." not in cs[0] and len(cs) == 1))
    plan_rows: list[tuple[str, int | None, int]] = []  # (fel, rândul din sinteză, câte rânduri de plăți)
    cat = None
    pending: list = []

    def flush():
        if cat is not None and pending:
            plan_rows.append(("cat", cat, 0))
            for x in pending:
                plan_rows.append(x)
            plan_rows.append(("catsub", cat, 0))

    for r, cs, is_cat in srows:
        if is_cat:
            flush()
            cat, pending = r, []
            continue
        n = sum(1 for x in rows if _covers(cs, x["code"]))
        if n:
            pending.append(("line", r, n))
    flush()
    out_len = sum(1 + n + 1 if kind == "line" else 1 for kind, _, n in plan_rows)
    old_len = total - (hr + 2)
    delta = out_len - old_len
    if delta > 0:
        new.insert_rows(hr + 2, delta)
    elif delta < 0:
        new.delete_rows(hr + 2, -delta)
    _shift_merges(new, hr + 2 + max(old_len, 0), delta, drop_from=hr + 2, drop_to=hr + 1 + old_len)
    heights = {i: new.row_dimensions[i].height for i in range(total, new.max_row + 1)}
    for i, h in sorted(heights.items(), reverse=delta > 0):
        new.row_dimensions[i + delta].height = h

    def styled(r, kind):
        st, h = styles[kind]
        for c in range(1, width + 1):
            cell = new.cell(r, c)
            cell.value = None
            cell._style = copy(st[c - 1])
        new.row_dimensions[r].height = h

    ref = f"'{sws.title}'!"
    cur = hr + 2
    cat_head = None
    line_subs: list[int] = []
    cat_subs: list[int] = []
    for kind, sr, n in plan_rows:
        if kind == "cat":
            styled(cur, "cat")
            new.cell(cur, 1).value, new.cell(cur, 2).value = f"={ref}A{sr}", f"={ref}B{sr}"
            cat_head, line_subs = cur, []
            cur += 1
        elif kind == "line":
            styled(cur, "line")
            new.cell(cur, 1).value, new.cell(cur, 2).value = f"={ref}A{sr}", f"={ref}B{sr}"
            head = cur
            cur += 1
            first = cur
            for _ in range(n):
                styled(cur, "item")
                new.cell(cur, cols["eur"]).value = f"=G{cur}/I{cur}".replace("G", get_column_letter(cols["mdl"]), 1).replace(
                    "I", get_column_letter(cols["rate"]), 1)
                if rate_ref:
                    new.cell(cur, cols["rate"]).value = f"={rate_ref}"
                cur += 1
            last = cur - 1
            styled(cur, "sub")
            m, e, rt = (get_column_letter(cols[x]) for x in ("mdl", "eur", "rate"))
            new.cell(cur, 1).value = "SUBTOTAL"
            new.cell(cur, cols["payee"]).value = f"=A{head}"
            new.cell(cur, cols["mdl"]).value = f"=SUM({m}{first}:{m}{last})"
            new.cell(cur, cols["eur"]).value = f"=SUM({e}{first}:{e}{last})"
            new.cell(cur, cols["rate"]).value = f"=IFERROR({m}{cur}/{e}{cur},0)"
            line_subs.append(cur)
            cur += 1
        else:
            styled(cur, "catsub")
            m, e, rt = (get_column_letter(cols[x]) for x in ("mdl", "eur", "rate"))
            new.cell(cur, 1).value = "SUBTOTAL PENTRU"
            new.cell(cur, cols["payee"]).value = f"=A{cat_head}"
            new.cell(cur, cols["desc"]).value = f"=B{cat_head}"
            new.cell(cur, cols["mdl"]).value = "=" + "+".join(f"{m}{x}" for x in line_subs)
            new.cell(cur, cols["eur"]).value = "=" + "+".join(f"{e}{x}" for x in line_subs)
            new.cell(cur, cols["rate"]).value = f"=IFERROR({m}{cur}/{e}{cur},0)"
            cat_subs.append(cur)
            cur += 1
    total = cur
    m, e = get_column_letter(cols["mdl"]), get_column_letter(cols["eur"])
    new.cell(total, cols["mdl"]).value = "=" + "+".join(f"{m}{x}" for x in cat_subs) if cat_subs else 0
    new.cell(total, cols["eur"]).value = "=" + "+".join(f"{e}{x}" for x in cat_subs) if cat_subs else 0
    new.cell(total, cols["rate"]).value = f"=IFERROR({m}{total}/{e}{total},0)"
    # capul foii: numărul, transferul, perioada și cursul din sinteză
    rc = _rate_cell(sws, t)
    for r in range(1, hr):
        label = norm(_resolve(wb, new, new.cell(r, 1).value)[2])
        target = new.cell(r, 4)
        if label.startswith("raportul de cheltuieli"):
            target.value = f"#{k}"
        elif label.startswith("transferul") and t:
            target.value = f"#{t}"
        elif label.startswith("perioada de raportare"):
            target.value = f"={ref}{plan['period_cell']}"
        elif label.startswith("cursul transei") and rc:
            target.value = f"={ref}{rc}"
    return new


ADV_SECTIONS = ("unrecognized", "advance", "commitment")


def _adv_layout(ws) -> tuple[int, list[int]] | None:
    """Capul tabelului de avansuri și rândurile „Total …” ale celor trei secțiuni."""
    head = None
    for r in range(1, ws.max_row + 1):
        if norm(ws.cell(r, 1).value).startswith("tabel de avansuri"):
            head = r + 1
            break
    if head is None:
        return None
    totals = []
    for r in range(head + 1, ws.max_row + 1):
        a = norm(ws.cell(r, 1).value)
        if a.startswith("total"):
            totals.append(r)
            if len(totals) == 3:
                break
        elif a.startswith(("administrator", "contabil")):
            break
    return (head, totals) if len(totals) == 3 else None


ADV_COLS = {1: "code", 2: "pay_date", 3: "pay_doc", 4: "description", 5: "payee", 6: "opening", 7: "paid", 8: "recognized"}


def fill_advances(wb, ws, entries: list[dict], cellmap: dict | None = None) -> bool:
    """Tabelul de avansuri acordate și angajamente: rândurile fiecărei secțiuni, sold final = sold inițial + plăți −
    recunoaștere (formulă), totalurile pe secțiuni. Rândurile lipsă se inserează, cele în plus se golesc."""
    lay = _adv_layout(ws)
    if lay is None:
        return False
    for i, sec in enumerate(ADV_SECTIONS):
        head, totals = _adv_layout(ws)
        first = head + 1 if i == 0 else totals[i - 1] + 1
        last = totals[i] - 1
        want = [e for e in entries if e.get("section") == sec]
        have = max(last - first + 1, 0)
        model = first if have else totals[i]
        if len(want) > have:
            extra = len(want) - have
            at = last if have else totals[i]
            insert_rows(wb, ws, at, extra)
            for nr in range(at, at + extra):
                for c in range(1, 10):
                    src = ws.cell(model if model < at else model + extra, c)
                    if src.has_style:
                        ws.cell(nr, c)._style = copy(src._style)
            last += extra
            totals = [x + extra for x in totals]
        for mr in list(ws.merged_cells.ranges):
            if mr.min_row >= first and mr.max_row <= last:
                ws.unmerge_cells(str(mr))
        for r in range(first, last + 1):
            for c in range(1, 10):
                _set(ws, r, c, None)
        for r, e in zip(range(first, last + 1), want, strict=False):
            _set(ws, r, 1, e.get("code"))
            _set(ws, r, 2, date.fromisoformat(e["pay_date"]) if e.get("pay_date") else "x")
            ws.cell(r, 2).number_format = "dd.mm.yyyy"
            _set(ws, r, 3, e.get("pay_doc") or "x")
            _set(ws, r, 4, e.get("description"))
            _set(ws, r, 5, e.get("payee"))
            for c, key in ((6, "opening"), (7, "paid"), (8, "recognized")):
                _set(ws, r, c, float(Decimal(e.get(key) or 0)))
            _set(ws, r, 9, f"=F{r}+G{r}-H{r}")
            if cellmap is not None and e.get("id"):
                cellmap[(ws.title, r)] = {"adv": e["id"], "cols": ADV_COLS}
        tr = totals[i]
        for c in "FGHI":
            _set(ws, tr, "FGHI".index(c) + 6, f"=SUM({c}{first}:{c}{last})")
    return True


def fill_template(template: bytes, view: dict, cellmap: dict | None = None) -> tuple[bytes, list[str]]:
    """`cellmap`: dacă e dat, se trece în el de unde vine fiecare rând scris — (foaia, rândul) → plata sau rândul de avans."""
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
    usable = {k: ws for k, ws in sheets.items() if not isinstance(ws, str) and ws.max_row > 5}
    empty = {k: ws for k, ws in sheets.items() if k not in usable}
    if empty or not sheets:
        src = None
        for ws in wb.worksheets:
            k_, _ = _sheet_no(ws)
            if k_ is not None and ws.max_row > 5 and _header_row(ws) and _total_row(ws, _header_row(ws)):
                src = ws  # ultima foaie completată, ca model
        plan = summary_plan(wb, number, start)
        if not sheets:
            if src is None or plan is None:
                if not usable and src is None:
                    raise ValueError("În formular nu există nicio foaie „#N Raport” completabilă")
            else:
                empty = {t: f"#{number}Raport (transfer {t})" if t else f"#{number}Raport" for t in (sorted(by_tr, key=lambda x: x or 0) or [None])}
        for t, ws in sorted(empty.items(), key=lambda x: x[0] or 0):
            if not by_tr.get(t):
                continue
            if src is None or plan is None:
                raise ValueError("În formular nu există nicio foaie „#N Raport” completabilă")
            title = ws if isinstance(ws, str) else ws.title
            index = len(wb.worksheets) if isinstance(ws, str) else wb.index(ws)
            if not isinstance(ws, str):
                wb.remove(ws)
            k_ = _sheet_no(type("S", (), {"title": title})())[0] or number
            usable[t] = build_sheet(wb, src, title, index, by_tr[t], plan, k_, t)
            notes.append(f"Foaia „{title}” era goală — am făcut-o după „{src.title}”, cu blocurile liniilor care au plăți.")
        if not usable and not rows and sheets:
            notes.append("Raportul nu are încă plăți — foile lui se completează când apar plățile.")
            out = io.BytesIO()
            wb.save(out)
            return out.getvalue(), notes
        if not usable:
            raise ValueError("În formular nu există nicio foaie „#N Raport” completabilă")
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
            label = norm(_resolve(wb, ws, ws.cell(r, 1).value)[2])
            target = ws.cell(r, 4)
            if not label:
                continue
            if label.startswith("nr. si data prezentarii") and not str(target.value or "").startswith("="):
                target.value = f"Raport nr.{number} din {date.fromisoformat(rep['report_date']):%d.%m.%Y}" if rep["report_date"] else f"Raport nr.{number}"
            elif label.startswith("raportul de cheltuieli") and not str(target.value or "").startswith("="):
                target.value = f"#{_sheet_no(ws)[0] or number}"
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
                if cellmap is not None:
                    cellmap[(ws.title, ir)] = {"row": r["id"], "cols": {cols["date"]: "pay_date", cols["doc"]: "pay_doc", cols["docs"]: "docs_text", cols["payee"]: "payee",
                                                 cols["desc"]: "description", cols["mdl"]: "amount_mdl", cols["rate"]: "rate"}}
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
    # tabelul de avansuri și angajamente, pe foaia fiecărui transfer
    adv = view.get("advances")
    if adv is not None and usable:
        # fiecare rând pe o singură foaie: a transferului lui; soldurile preluate → prima foaie, restul → ultima
        order = sorted(usable, key=lambda x: x or 0)
        per: dict = defaultdict(list)
        moved = 0
        for e in adv:
            t = e.get("tranche_no")
            if t in usable:
                per[t].append(e)
                continue
            if t is not None:
                moved += 1
            per[order[0] if Decimal(e.get("opening") or 0) != 0 else order[-1]].append(e)  # sold preluat → prima foaie
        if moved and len(usable) > 1:
            notes.append(f"{moved} rânduri din tabelul de avansuri aveau un transfer fără foaie în acest raport — le-am pus pe foaia "
                         f"„{usable[order[0]].title}” (soldurile preluate) sau „{usable[order[-1]].title}”.")  # fmt: skip
        for t in order:
            ws = usable[t]
            if not fill_advances(wb, ws, per.get(t, []), cellmap) and per.get(t):
                notes.append(f"Foaia „{ws.title}” nu are „Tabel de avansuri acordate” — avansurile sunt doar în program.")
    # antetul sintezei: numărul și data raportului
    sws0 = _summary_ws(wb)
    if sws0 is not None and rep.get("report_date"):
        for r in range(1, 20):
            if norm(sws0.cell(r, 1).value).startswith("nr. si data prezentarii") and not str(sws0.cell(r, 4).value or "").startswith("="):
                sws0.cell(r, 4).value = f"Raport nr.{number} din {date.fromisoformat(rep['report_date']):%d.%m.%Y}"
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
    from app.donor_reports.sheet import form_checks

    report_sheets = [x for x in [_summary_ws(wb), *usable.values()] if x is not None]
    notes.extend(f"Formular: {m}" for m in form_checks(wb, report_sheets))
    for ws in wb.worksheets:
        bad = sum(1 for row in ws.iter_rows() for c in row if isinstance(c.value, str) and "#REF!" in c.value)
        if bad:
            notes.append(f"Foaia „{ws.title}” are {bad} formule stricate (#REF!) chiar în formular — verificați-le.")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), notes


def own_workbook(view: dict, cellmap: dict | None = None) -> bytes:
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
                if cellmap is not None:
                    cellmap[(d.title, row)] = {"row": r["id"], "cols": {2: "pay_date", 3: "pay_doc", 4: "docs_text", 5: "payee",
                                                                        6: "description", 7: "amount_mdl", 9: "rate"}}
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
    adv = view.get("advances") or []
    if adv:
        a = wb.create_sheet("Avansuri și angajamente")
        a.append(["Tabel de avansuri acordate și angajamente (MDL)"])
        a["A1"].font = Font(bold=True, size=13)
        a.append(["Codul liniei de buget", "Data plății", "Nr. doc. de plată", "Descrierea", "Vânzătorul / destinatarul",
                  "Sold la începutul perioadei", "Plăți", "Recunoaștere", "Sold la finele perioadei"])  # fmt: skip
        for c in a[2]:
            c.font, c.fill, c.border, c.alignment = bold, head_fill, box, wrap
        titles = {"unrecognized": "Total PLĂȚI-CHELTUIELI nerecunoscute", "advance": "Total AVANSURI ACORDATE",
                  "commitment": "Total ANGAJAMENTE (datorii)"}  # fmt: skip
        for sec in ADV_SECTIONS:
            first = a.max_row + 1
            for e in (x for x in adv if x.get("section") == sec):
                a.append([e.get("code"), date.fromisoformat(e["pay_date"]) if e.get("pay_date") else "x", e.get("pay_doc") or "x",
                          e.get("description"), e.get("payee"), float(Decimal(e.get("opening") or 0)), float(Decimal(e.get("paid") or 0)),
                          float(Decimal(e.get("recognized") or 0))])  # fmt: skip
                r = a.max_row
                a.cell(r, 9).value = f"=F{r}+G{r}-H{r}"
                if cellmap is not None and e.get("id"):
                    cellmap[(a.title, r)] = {"adv": e["id"], "cols": ADV_COLS}
                a.cell(r, 2).number_format = "dd.mm.yyyy"
            last = a.max_row
            a.append([titles[sec], "", "", "x", "", *(f"=SUM({c}{first}:{c}{last})" if last >= first else 0 for c in "FGHI")])
            for c in a[a.max_row]:
                c.font = bold
        for col, w in zip("ABCDEFGHI", (14, 12, 14, 44, 26, 14, 14, 14, 14), strict=True):
            a.column_dimensions[col].width = w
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


class _NA:
    """O formulă pe care previzualizarea nu o poate calcula (Excel o calculează la deschidere)."""

    def __repr__(self):
        return "NA"


NA = _NA()
_TOK = re.compile(r"""\s*(?:(?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)|(?P<str>"(?:[^"]|"")*")"""
                  r"""|(?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z0-9_.#]+)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)(?![A-Za-z0-9_(])"""
                  r"""|(?P<fn>[A-Za-z][A-Za-z0-9.]*)\s*\(|(?P<op><=|>=|<>|[-+*/&(),=<>%^]))""")  # fmt: skip


def _evaluator(wb):
    """Calcul pentru previzualizare: referințe (și din alte foi), intervale, + − × ÷ &, comparații și funcțiile
    SUM, SUBTOTAL, ROUND, IFERROR, IF, ABS, MIN, MAX, AVERAGE, COUNT. Ce nu se poate calcula → NA, niciodată 0 inventat."""
    from openpyxl.utils import column_index_from_string, get_column_letter

    memo: dict = {}

    def sheet_of(raw, ws):
        if not raw:
            return ws
        name = _sheet_name(raw)
        return wb[name] if name in wb.sheetnames else None

    def cell(ws, col: str, row: int, depth: int):
        key = (ws.title, col, row)
        if key not in memo:
            memo[key] = NA  # ciclu → necalculabil
            memo[key] = value(ws, ws[f"{col}{row}"].value, depth + 1)
        return memo[key]

    def ref_value(tok: str, ws, depth: int):
        sheet, _, addr = tok.rpartition("!")
        sh = sheet_of(sheet, ws)
        if sh is None:
            return NA
        if ":" in addr:
            a, b = addr.replace("$", "").split(":")
            ma, mb = re.match(r"([A-Z]+)(\d+)", a), re.match(r"([A-Z]+)(\d+)", b)
            c1, c2 = sorted((column_index_from_string(ma.group(1)), column_index_from_string(mb.group(1))))
            r1, r2 = sorted((int(ma.group(2)), int(mb.group(2))))
            if (r2 - r1 + 1) * (c2 - c1 + 1) > 20000:
                return NA
            return [cell(sh, get_column_letter(c), r, depth) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
        m = re.match(r"\$?([A-Z]+)\$?(\d+)", addr)
        return cell(sh, m.group(1), int(m.group(2)), depth)

    def nums(args):
        out = []
        for a in args:
            for v in (a if isinstance(a, list) else [a]):
                if v is NA:
                    raise ValueError
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.append(float(v))
        return out

    def scalar(v):
        if isinstance(v, list):
            raise ValueError
        if v is NA:
            raise ValueError
        return v

    def number(v):
        v = scalar(v)
        if v is None or v == "":
            return 0.0
        if isinstance(v, bool):
            return float(v)
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, Decimal):
            return float(v)
        try:
            return float(str(v).replace(",", "."))
        except ValueError:
            raise ValueError from None

    def parse(tokens: list, ws, depth: int):
        pos = 0

        def peek():
            return tokens[pos] if pos < len(tokens) else (None, None)

        def take():
            nonlocal pos
            pos += 1
            return tokens[pos - 1]

        def comparison():
            left = concat()
            while peek()[1] in ("=", "<>", "<", ">", "<=", ">="):
                op = take()[1]
                right = concat()
                a, b = scalar(left), scalar(right)
                if isinstance(a, (int, float)) or isinstance(b, (int, float)):
                    a, b = number(a), number(b)
                else:
                    a, b = str(a or "").lower(), str(b or "").lower()
                left = {"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
            return left

        def concat():
            left = additive()
            while peek()[1] == "&":
                take()
                a, b = scalar(left), scalar(additive())
                left = f"{'' if a is None else (f'{a:g}' if isinstance(a, float) else a)}{'' if b is None else (f'{b:g}' if isinstance(b, float) else b)}"
            return left

        def additive():
            left = term()
            while peek()[1] in ("+", "-"):
                op = take()[1]
                right = term()
                left = number(left) + number(right) if op == "+" else number(left) - number(right)
            return left

        def term():
            left = unary()
            while peek()[1] in ("*", "/"):
                op = take()[1]
                right = unary()
                if op == "*":
                    left = number(left) * number(right)
                else:
                    d = number(right)
                    if d == 0:
                        raise ZeroDivisionError
                    left = number(left) / d
            return left

        def unary():
            if peek()[1] == "-":
                take()
                return -number(unary())
            if peek()[1] == "+":
                take()
                return number(unary())
            v = atom()
            if peek()[1] == "%":
                take()
                v = number(v) / 100
            return v

        def args():
            out = []
            if peek()[1] == ")":
                take()
                return out
            while True:
                out.append(comparison())
                t = take()[1]
                if t == ")":
                    return out
                if t != ",":
                    raise ValueError

        def atom():
            kind, tok = take()
            if kind == "num":
                return float(tok)
            if kind == "str":
                return tok[1:-1].replace('""', '"')
            if kind == "ref":
                return ref_value(tok, ws, depth)
            if kind == "op" and tok == "(":
                v = comparison()
                if take()[1] != ")":
                    raise ValueError
                return v
            if kind == "fn":
                name = tok.upper()
                if name == "IFERROR":
                    start = pos
                    try:
                        first = comparison()
                        scalar(first)
                        if take()[1] != ",":
                            raise ValueError
                        skip()
                        return first
                    except (ValueError, ArithmeticError):
                        jump(start)
                        skip_arg()
                        take()
                        rest = args()
                        return rest[0] if rest else None
                a = args()
                if name in ("SUM",):
                    return sum(nums(a))
                if name == "SUBTOTAL":
                    return sum(nums(a[1:]))
                if name == "ROUND":
                    return round(number(a[0]), int(number(a[1])) if len(a) > 1 else 0)
                if name == "ABS":
                    return abs(number(a[0]))
                if name in ("MIN", "MAX"):
                    n = nums(a)
                    return (min if name == "MIN" else max)(n) if n else 0.0
                if name == "AVERAGE":
                    n = nums(a)
                    return sum(n) / len(n) if n else NA
                if name == "COUNT":
                    return float(len(nums(a)))
                if name == "IF":
                    cond = scalar(a[0])
                    ok = bool(number(cond)) if not isinstance(cond, str) else bool(cond)
                    return a[1] if ok else (a[2] if len(a) > 2 else False)
                raise ValueError
            raise ValueError

        def jump(p):
            nonlocal pos
            pos = p

        def skip_arg():
            depth_ = 0
            while pos < len(tokens):
                t = tokens[pos][1]
                if tokens[pos][0] == "fn" or t == "(":
                    depth_ += 1
                elif t == ")":
                    if depth_ == 0:
                        return
                    depth_ -= 1
                elif t == "," and depth_ == 0:
                    return
                take()

        def skip():  # restul argumentelor până la „)” de închidere
            skip_arg()
            while peek()[1] == ",":
                take()
                skip_arg()
            take()

        v = comparison()
        if pos != len(tokens):
            raise ValueError
        return v

    def value(ws, v, depth: int = 0):
        if not (isinstance(v, str) and v.startswith("=")):
            return float(v) if isinstance(v, Decimal) else v
        if depth > 60:
            return NA
        text = v[1:]
        tokens, p = [], 0
        while p < len(text):
            if text[p:].strip() == "":
                break
            m = _TOK.match(text, p)
            if not m or m.end() == p:
                return NA
            kind = m.lastgroup
            tokens.append((kind, m.group(kind)))
            p = m.end()
        try:
            out = parse(tokens, ws, depth)
        except (ValueError, ArithmeticError, IndexError, KeyError, TypeError):
            return NA
        if isinstance(out, list):
            return out[0] if len(out) == 1 else NA
        return out

    return value


def _rgb(color) -> str | None:
    v = getattr(color, "rgb", None)
    if isinstance(v, str) and len(v) == 8 and v not in ("00000000", "FFFFFFFF"):
        return "#" + v[2:]
    return None


def preview(data: bytes, view: dict, max_rows: int = 400, max_cols: int = 40, cellmap: dict | None = None,
            touched: set | None = None) -> list[dict]:
    """Foile raportului din fișierul completat (sinteza + foile acestui raport), ca tabele de afișat și de editat:
    valoarea calculată, formula, de unde vine celula (plată / avans / corectură), aspectul din fișier (unite, lățimi, aldin, fundal)."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data))
    rep = view["report"]
    start = date.fromisoformat(rep["period_start"])
    sheets = [wb.worksheets[0]]
    for ws in _detail_sheets(wb, rep["number"], start).values():
        if not isinstance(ws, str) and ws not in sheets:
            sheets.append(ws)
    for extra in ("Neplasate", "Avansuri și angajamente"):
        if extra in wb.sheetnames and wb[extra] not in sheets:
            sheets.append(wb[extra])
    calc = _evaluator(wb)
    return [render_sheet(ws, calc, max_rows, max_cols, cellmap or {}, touched or set()) for ws in sheets]


def original_sheets(data: bytes, names: set[str], max_rows: int = 600, max_cols: int = 14) -> dict[str, dict]:
    """Foile raportului din formularul depus, ca să se compare rândurile citite cu originalul."""
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data))
    except Exception:  # noqa: BLE001
        return {}
    calc = _evaluator(wb)
    return {ws.title: render_sheet(ws, calc, max_rows, max_cols) for ws in wb.worksheets if ws.title in names}


def original_sheet(data: bytes, name: str | None, max_rows: int = 600, max_cols: int = 30) -> dict | None:
    """Foaia bugetului așa cum e în fișier (valorile calculate), ca să se compare cu liniile citite."""
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data))
    except Exception:  # noqa: BLE001 — .xls vechi sau fișier pe care openpyxl nu-l deschide: fără original
        return None
    ws = wb[name] if name in wb.sheetnames else wb.worksheets[0]
    return render_sheet(ws, _evaluator(wb), max_rows, max_cols)


def render_sheet(ws, calc, max_rows: int = 400, max_cols: int = 40, cellmap: dict | None = None, touched: set | None = None) -> dict:
    """O foaie ca tabel de afișat: valoarea calculată, formula, aspectul (unite, lățimi, aldin, fundal)."""
    from openpyxl.utils import get_column_letter

    from app.donor_reports.sheet import as_text

    cellmap = cellmap or {}
    touched = touched or set()
    nr, nc = min(ws.max_row, max_rows), min(ws.max_column, max_cols)
    covered: set[tuple[int, int]] = set()
    merges = []
    for mr in ws.merged_cells.ranges:
        if mr.min_row > nr or mr.min_col > nc:
            continue
        merges.append([mr.min_row, mr.min_col, min(mr.max_row, nr), min(mr.max_col, nc)])
        for r in range(mr.min_row, min(mr.max_row, nr) + 1):
            for c in range(mr.min_col, min(mr.max_col, nc) + 1):
                if (r, c) != (mr.min_row, mr.min_col):
                    covered.add((r, c))
    rows = []
    last = 0
    for r in range(1, nr + 1):
        src = cellmap.get((ws.title, r))
        line = []
        for c in range(1, nc + 1):
            if (r, c) in covered:
                line.append(None)
                continue
            cell = ws.cell(r, c)
            raw = cell.value
            v = calc(ws, raw)
            if v is NA:
                v = "(formulă)"
            if isinstance(v, (date,)):
                v = v.strftime("%d.%m.%Y")
            elif isinstance(v, float):
                v = round(v, 2)
            x: dict = {"v": v, "f": isinstance(raw, str) and raw.startswith("=")}
            if x["f"] or raw is not None:
                x["x"] = as_text(raw)
            if src and c in src["cols"]:
                x["s"] = ("row:" if "row" in src else "adv:") + f"{src.get('row') or src.get('adv')}:{src['cols'][c]}"
            if (ws.title, r, c) in touched:
                x["o"] = True
            font, fill = cell.font, cell.fill
            if font is not None and font.b:
                x["b"] = 1
            if fill is not None and fill.fill_type == "solid" and (bg := _rgb(fill.fgColor)):
                x["bg"] = bg
            if cell.alignment is not None and cell.alignment.wrap_text:
                x["w"] = 1
            if isinstance(cell.number_format, str) and "%" in cell.number_format and isinstance(v, (int, float)):
                x["p"] = 1
            if v is None and raw is None and len(x) <= 3 and "s" not in x and "o" not in x:
                line.append({k: x[k] for k in ("b", "bg") if k in x} or None)
                continue
            line.append(x)
        if any(x and x.get("v") not in (None, "") for x in line):
            last = len(rows) + 1
        rows.append(line)
    widths = {}
    for c in range(1, nc + 1):
        w = ws.column_dimensions[get_column_letter(c)].width
        if w:
            widths[c] = round(w * 7 + 5)
    return {"name": ws.title, "rows": rows[:last], "cut": ws.max_row > max_rows,
            "merges": [m for m in merges if m[0] <= last], "widths": widths}
