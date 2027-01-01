"""Rapoartele deja depuse, citite din formularul finanțatorului completat (foile „#N Raport (transfer T)”).

Pentru proiectele începute înainte de program: plățile raportate, cursul, perioada și tabelul de avansuri și
angajamente devin rapoarte în program, ca raportul următor să pornească de la cifrele corecte (raportat anterior,
tranșe consumate, solduri inițiale). Se tolerează ce apare în formularele reale: celule unite pe rândurile de
impozite, sume scrise ca formule (`=100.5+20`), rânduri-șablon `zz.ll.aaaa` / `xx`, numerotări ca `(7.1.1.).1.`,
coduri `5.1.2..`, date scrise ca text (`4/17/2026`) și blocuri pentru mai multe linii (`7.1.2. – 7.1.4. 7.3.1.`).
"""

import io
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.donor_reports.budget_parse import codes_in, norm, norm_code
from app.donor_reports.export import NA, _blocks, _columns, _evaluator, _header_row, _resolve, _sheet_no

CENT = Decimal("0.01")
SECTIONS = (("plati", "unrecognized"), ("avansuri", "advance"), ("angajamente", "commitment"))
# cuvinte după care se ghicește linia într-un bloc cu mai multe linii (se verifică, rândul rămâne roșu)
HINTS = (("comision", ("comisio",)), ("toner", ("consumabil",)), ("cheii publice", ("semnatur",)), ("certificat", ("semnatur",)), ("telefon", ("comunica", "telefon")), ("abonament", ("comunica", "telefon")),
         ("internet", ("comunica", "internet")),
         ("hosting", ("hosting", "domen")), ("domen", ("hosting", "domen")), ("semnatur", ("semnatur",)),
         ("birotic", ("consumabil",)), ("consumabil", ("consumabil",)), ("hartie", ("consumabil",)),
         ("cartus", ("consumabil",)), ("cernea", ("consumabil",)), ("cafea", ("consumabil",)),
         ("chiri", ("chiri", "locatiun")), ("combustibil", ("transport",)), ("transport", ("transport",)))  # fmt: skip


def _date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        d, mo = (b, a) if "/" in s else (a, b)  # 4/17/2026 e lună/zi (scris de Excel în engleză)
        try:
            return date(y, mo, d)
        except ValueError:
            try:
                return date(y, d, mo)
            except ValueError:
                return None
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?", s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def _dates_in(text) -> list[date]:
    out = []
    for d, m, y in re.findall(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", str(text or "")):
        try:
            out.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    return out


def _money(v) -> Decimal | None:
    if v is None or v is NA or v == "" or isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v)).quantize(CENT, ROUND_HALF_UP)
    try:
        return Decimal(str(v).replace(" ", "").replace(",", ".")).quantize(CENT, ROUND_HALF_UP)
    except ArithmeticError:
        return None


def _text(v) -> str | None:
    if v is None or v is NA:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = re.sub(r"[ \t]+", " ", str(v)).strip()
    return s or None


def _placeholder(v) -> bool:
    t = norm(v)
    return t in ("", "x", "xx", "xxx", "zz.ll.aaaa", "n.p.") or "zz.ll" in t or t.startswith("xx")


def guess_line(codes: list[str], text: str, names: dict[str, str]) -> tuple[str | None, bool]:
    """Linia dintr-un bloc cu mai multe linii, după descriere și destinatar. Întoarce (cod, sigur)."""
    if len(codes) == 1:
        return codes[0], True
    t = norm(text)
    for c in codes:  # codul scris chiar în descriere: „Kit de joacă (2.3.4)”
        if re.search(rf"(?<![\d.]){re.escape(c)}(?![\d])", t):
            return c, True
    for word, wants in HINTS:
        if word in t:
            for c in codes:
                if any(w in norm(names.get(c, "")) for w in wants):
                    return c, False
    words = {w for w in re.findall(r"[a-z]{4,}", t)}
    best, score = None, 0
    for c in codes:
        n = len(words & set(re.findall(r"[a-z]{4,}", norm(names.get(c, "")))))
        if n > score:
            best, score = c, n
    return (best or (codes[0] if codes else None)), False


def read_reports(data: bytes, line_names: dict[str, str] | None = None) -> list[dict]:
    """Rapoartele financiare din fișier (câte unul pe număr; un raport poate avea mai multe foi, câte una pe transfer)."""
    import openpyxl

    names = line_names or {}
    wb = openpyxl.load_workbook(io.BytesIO(data))
    calc = _evaluator(wb)

    def val(ws, r, c):
        cell = ws.cell(r, c)
        for mr in ws.merged_cells.ranges:  # celulă unită: valoarea e în colțul de sus
            if mr.min_row <= r <= mr.max_row and mr.min_col <= c <= mr.max_col and (r, c) != (mr.min_row, mr.min_col):
                return calc(ws, ws.cell(mr.min_row, mr.min_col).value)
        return calc(ws, cell.value)

    reports: dict[int, dict] = {}
    for ws in wb.worksheets:
        k, t = _sheet_no(ws)
        if k is None or ws.max_row <= 5:
            continue
        hr = _header_row(ws)
        if hr is None:
            continue
        cols = _columns(ws, hr)
        number, transfer, rate, rep_date, period = k, t, None, None, []
        for r in range(1, hr):
            label = norm(val(ws, r, 1))
            v = val(ws, r, 4)
            if label.startswith("nr. si data prezentarii"):
                m = re.search(r"nr\.?\s*(\d+)", norm(v))
                number = int(m.group(1)) if m else number
                ds = _dates_in(v)
                rep_date = ds[0] if ds else None
            elif label.startswith("perioada de raportare"):
                period = _dates_in(v)
            elif label.startswith("transferul"):
                m = re.search(r"(\d+)", str(v or ""))
                transfer = int(m.group(1)) if m else transfer
            elif label.startswith("cursul transei"):
                rate = _money(v) if v is not NA else None
                if isinstance(v, (int, float)):
                    rate = Decimal(str(v))
        rep = reports.setdefault(number, {"number": number, "period_start": None, "period_end": None, "report_date": rep_date,
                                          "sheets": [], "rows": [], "advances": [], "notes": []})  # fmt: skip
        if len(period) >= 2:
            rep["period_start"], rep["period_end"] = min(period), max(period)
        rep["report_date"] = rep["report_date"] or rep_date
        rep["sheets"].append({"name": ws.title, "transfer": transfer, "expense_no": k, "rate": str(rate) if rate else None})
        total_row = None
        for b in _blocks(wb, ws, hr):
            for ir in b["items"]:
                amount = _money(val(ws, ir, cols["mdl"]))
                raw_date = val(ws, ir, cols["date"])
                if not amount or _placeholder(raw_date) and not amount:
                    continue
                if _placeholder(raw_date) and _placeholder(val(ws, ir, cols["doc"])) and not amount:
                    continue
                desc = _text(val(ws, ir, cols["desc"]))
                payee = _text(val(ws, ir, cols["payee"]))
                own_code = norm_code(_text(ws.cell(ir, cols["code"]).value) or "")
                code, sure = guess_line(b["codes"], f"{desc or ''} {payee or ''}", names)
                row_rate = val(ws, ir, cols["rate"])
                rr = Decimal(str(row_rate)) if isinstance(row_rate, (int, float)) and row_rate else rate
                flags = []
                if not sure:
                    flags.append({"field": "budget_line_id", "msg": f"Blocul „{b['label'].strip()}” are mai multe linii — verificați linia aleasă"})
                if amount < 0:
                    flags.append({"field": "amount_mdl", "msg": "Sumă negativă (corectare) — verificați"})
                d = _date(raw_date)
                if d is None and not _placeholder(raw_date) and raw_date not in (None, ""):
                    flags.append({"field": "pay_date", "msg": f"Data „{raw_date}” nu s-a putut citi"})
                rep["rows"].append({
                    "code": code, "block": b["label"].strip(), "own_code": own_code, "pay_date": d.isoformat() if d else None,
                    "pay_doc": _text(val(ws, ir, cols["doc"])), "docs_text": _text(val(ws, ir, cols["docs"])), "payee": payee,
                    "description": desc, "amount_mdl": str(amount), "rate": str(rr) if rr else None, "tranche_no": transfer,
                    "sheet": ws.title, "excel_row": ir, "flags": flags,
                })  # fmt: skip
        for r in range(hr, ws.max_row + 1):
            for c in range(1, 8):
                if norm(ws.cell(r, c).value) == "total raport":
                    total_row = r
        if total_row:
            rep["sheets"][-1]["total_mdl"] = str(_money(val(ws, total_row, cols["mdl"])) or 0)
            e = val(ws, total_row, cols["eur"])
            rep["sheets"][-1]["total_eur"] = str(Decimal(str(e)).quantize(Decimal("0.001"))) if isinstance(e, (int, float)) else None
        rep["advances"] += [{**x, "tranche_no": transfer, "sheet": ws.title} for x in read_advances(ws, val)]
    if not reports:
        lists = read_expense_lists(wb, calc)
        for i, rep in enumerate(lists, start=1):
            reports[i] = {**rep, "number": i}
    out = sorted(reports.values(), key=lambda x: x["number"])
    for rep in out:
        rep["total_mdl"] = str(sum((Decimal(r["amount_mdl"]) for r in rep["rows"]), Decimal(0)))
        sheet_total = sum((Decimal(s.get("total_mdl") or 0) for s in rep["sheets"]), Decimal(0))
        if sheet_total and sheet_total != Decimal(rep["total_mdl"]):
            rep["notes"].append(f"Rândurile citite dau {rep['total_mdl']} lei, iar „TOTAL Raport” din fișier — {sheet_total} lei.")
        if not rep["period_start"]:
            rep["notes"].append("Perioada raportului nu s-a putut citi — completați-o.")
        for k in ("period_start", "period_end", "report_date"):
            rep[k] = rep[k].isoformat() if rep[k] else None
    return out


# lista plăților din alte formulare de raport (o foaie „Lista de cheltuieli” / „List of Expenses” / „Bank statement”):
# antetul se recunoaște după cuvinte, în română sau engleză
LIST_COLUMNS = (
    ("date", ("date of payment", "payment date", "data platii", "data plății")),
    ("doc", ("payment proof", "nr. and date of invoice", "numarul si data", "ordinului de plata")),
    ("desc", ("description", "descrierea")),
    ("line", ("budget line", "linia de buget", "source of funding", "sursa de finantare")),
    ("mdl", ("amount (in currency of payment)", "amount in local currency", "suma in lei", "suma în moneda locala")),
    ("rate", ("exchange rate", "cursul de schimb")),
)
MONTHS_RO = {"ianuarie": 1, "februarie": 2, "martie": 3, "aprilie": 4, "mai": 5, "iunie": 6, "iulie": 7, "august": 8,
             "septembrie": 9, "octombrie": 10, "noiembrie": 11, "decembrie": 12}  # fmt: skip


def _worded_dates(text) -> list[date]:
    """„1 august 2025 - 28 februarie 2026” → datele."""
    out = []
    for d, m, y in re.findall(r"(\d{1,2})\s+([a-zăâîșțşţ]+)\s+(\d{4})", norm(text)):
        mo = MONTHS_RO.get(m.replace("ă", "a").replace("â", "a").replace("î", "i"))
        if mo:
            try:
                out.append(date(int(y), mo, int(d)))
            except ValueError:
                pass
    return out


def _list_header(ws) -> tuple[int, dict[str, int]] | None:
    for r in range(1, min(ws.max_row, 40) + 1):
        found = {}
        for c in range(1, min(ws.max_column, 30) + 1):
            t = norm(ws.cell(r, c).value)
            if not t:
                continue
            for key, words in LIST_COLUMNS:
                if key not in found and any(w in t for w in words):
                    found[key] = c
                    break
        if {"date", "desc", "mdl"} <= found.keys() and ("line" in found or "doc" in found):
            return r, found
    return None


def _pay_doc(text: str | None) -> str | None:
    """Numărul ordinului de plată din „Ordin de plată nr. 7 din 01.02.2026” / „FF000001, 12”."""
    t = str(text or "")
    m = re.search(r"nr\.?\s*([A-Z0-9]+)", t, re.I)
    if m:
        return m.group(1)
    nums = re.findall(r"\b\d{1,12}\b", t)
    return nums[-1] if nums else (t.strip() or None)


def read_expense_lists(wb, calc) -> list[dict]:
    """Rapoartele în formularul „listă de cheltuieli” (o foaie cu toate plățile perioadei): data plății, documentul,
    descrierea, linia de buget (codul de la începutul textului: „7,2 Chirie” → 7.2) și suma în lei."""
    out = []
    for ws in wb.worksheets:
        head = _list_header(ws)
        if head is None:
            continue
        hr, cols = head
        period, rate = [], None
        for r in range(1, hr):
            for c in range(1, min(ws.max_column, 20) + 1):
                label = norm(ws.cell(r, c).value)
                if not label:
                    continue
                if "period" in label or "perioada" in label:
                    for cc in range(c, min(ws.max_column, 20) + 1):
                        v = calc(ws, ws.cell(r, cc).value)
                        period += _dates_in(v) + _worded_dates(v)
                if label.startswith("rate used") or label.startswith("cursul utilizat"):
                    for cc in range(c + 1, min(ws.max_column, 20) + 1):
                        v = calc(ws, ws.cell(r, cc).value)
                        if isinstance(v, (int, float)) and v:
                            rate = Decimal(str(v))
                            break
        rows = []
        for r in range(hr + 1, ws.max_row + 1):
            amount = _money(calc(ws, ws.cell(r, cols["mdl"]).value))
            desc = _text(calc(ws, ws.cell(r, cols["desc"]).value))
            if not amount or not desc or norm(desc).startswith("total"):
                continue
            d = _date(calc(ws, ws.cell(r, cols["date"]).value))
            line_text = _text(calc(ws, ws.cell(r, cols["line"]).value)) if "line" in cols else None
            lead = re.match(r"\s*(\d{1,2}(?:\s*[.,]\s*\d{1,3})*)[.,]?(?:\s|$)", line_text or "")
            code = norm_code(lead.group(1).replace(",", ".")) if lead else None
            doc_text = _text(calc(ws, ws.cell(r, cols["doc"]).value)) if "doc" in cols else None
            rr = calc(ws, ws.cell(r, cols["rate"]).value) if "rate" in cols else None
            flags = [] if d else [{"field": "pay_date", "msg": "Data plății lipsește — completați-o"}]
            rows.append({
                "code": code, "block": line_text or "", "own_code": code, "pay_date": d.isoformat() if d else None,
                "pay_doc": _pay_doc(doc_text), "docs_text": doc_text, "payee": None, "description": desc,
                "amount_mdl": str(amount), "rate": str(Decimal(str(rr))) if isinstance(rr, (int, float)) and rr else (str(rate) if rate else None),
                "tranche_no": None, "sheet": ws.title, "excel_row": r, "flags": flags,
            })  # fmt: skip
        if rows:
            out.append({"period_start": min(period) if period else None, "period_end": max(period) if period else None,
                        "report_date": None, "sheets": [{"name": ws.title, "transfer": None, "expense_no": None,
                                                         "rate": str(rate) if rate else None}],
                        "rows": rows, "advances": [], "notes": []})  # fmt: skip
    return out


def read_advances(ws, val) -> list[dict]:
    """Tabelul de avansuri acordate și angajamente: trei secțiuni, fiecare încheiată de un rând „Total …”."""
    start = None
    for r in range(1, ws.max_row + 1):
        if norm(ws.cell(r, 1).value).startswith("tabel de avansuri"):
            start = r
            break
    if start is None:
        return []
    out = []
    section = 0
    for r in range(start + 2, ws.max_row + 1):
        a = norm(ws.cell(r, 1).value)
        if a.startswith("total"):
            for i, (word, _) in enumerate(SECTIONS):
                if word in a:
                    section = i + 1
            if section >= len(SECTIONS):
                break
            continue
        if a.startswith(("administrator", "contabil")):
            break
        vals = [val(ws, r, c) for c in range(1, 10)]
        nums = [_money(v) for v in vals[5:9]]
        if not any(nums) and not any(_text(v) and not _placeholder(v) for v in vals[:5]):
            continue
        opening, paid, recognized, closing = (n or Decimal(0) for n in nums)
        flags = []
        if closing != opening + paid - recognized:
            flags.append({"field": "closing", "msg": f"În fișier soldul final e {closing}, dar sold + plăți − recunoaștere = {opening + paid - recognized}"})
        d = _date(vals[1])
        out.append({
            "section": SECTIONS[min(section, 2)][1], "code": norm_code(_text(vals[0]) or "") or _text(vals[0]),
            "pay_date": d.isoformat() if d else None, "pay_doc": None if _placeholder(vals[2]) else _text(vals[2]),
            "description": _text(vals[3]), "payee": None if _placeholder(vals[4]) else _text(vals[4]),
            "opening": str(opening), "paid": str(paid), "recognized": str(recognized), "flags": flags,
        })  # fmt: skip
    return out


def line_for(code: str | None, by_code: dict) -> object | None:
    """Linia de buget după cod (`1.1.1.` = `1.1.1`); codul de rând `1.1.1.5` → linia `1.1.1`."""
    if not code:
        return None
    c = code.strip(".")
    while c:
        if c in by_code:
            return by_code[c]
        if "." not in c:
            return None
        c = c.rsplit(".", 1)[0]
    return None


__all__ = ["read_reports", "read_advances", "guess_line", "line_for", "codes_in", "_resolve"]
