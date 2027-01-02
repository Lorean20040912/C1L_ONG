"""Foaia raportului editată ca în Google Sheets: fiecare celulă știe de unde vine.

* Celula unei plăți (data, nr., documente, destinatar, descriere, MDL, curs) → se schimbă plata din raport, ca totalurile,
  mapele și sinteza să rămână la fel peste tot.
* Celula unui rând din tabelul de avansuri → se schimbă rândul din tabel.
* Orice altă celulă (antet, text, o cifră scrisă de mână, o formulă) → „corectura” se ține în raport și se pune peste
  fișierul completat de fiecare dată (previzualizare, descărcare, arhivă, raportul următor).

Corectura nu se leagă de numărul rândului din fișierul completat (se schimbă când se inserează plăți), ci de cel mai apropiat
rând cu text de deasupra (de ex. „SUBTOTAL PENTRU”, „1.1.1.”, „Perioada de raportare:”), al câtelea e și cât de jos e față de el.
"""

import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

ROW_FIELDS = {"pay_date", "pay_doc", "docs_text", "payee", "description", "amount_mdl", "rate"}
ADV_FIELDS = {"code", "pay_date", "pay_doc", "description", "payee", "opening", "paid", "recognized"}
_NUM = re.compile(r"^-?(\d{1,3}([ \u00a0.]\d{3})+|\d+)([.,]\d+)?$")
_DATE = re.compile(r"^(\d{1,2})[./](\d{1,2})[./](\d{4})$")


def parse(text):
    """Ce a scris omul în celulă → valoarea pentru Excel: „1 234,56” → număr, „05.11.2026” → dată, „=…” → formulă."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    if s.startswith("="):
        return s
    m = _DATE.match(s)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return s
    if _NUM.match(s) and not re.match(r"^\d+\.\d+\.\d", s):
        t = s.replace("\u00a0", " ")
        if "," in t:
            t = t.replace(" ", "").replace(".", "").replace(",", ".")
        elif re.search(r"[ ]\d{3}", t) or re.search(r"\.\d{3}\.", t):
            t = t.replace(" ", "").replace(".", "")
        try:
            v = Decimal(t)
            return int(v) if v == v.to_integral_value() and "." not in t else float(v)
        except InvalidOperation:
            return s
    return s


def _key(ws, r: int) -> str:
    for c in range(1, 10):
        v = ws.cell(r, c).value
        if isinstance(v, str) and v.strip() and not v.startswith("="):  # formulele au numere de rând: nu sunt etichete
            return re.sub(r"\s+", " ", v.strip())[:80]
    return ""


def anchors(ws) -> dict[int, tuple[str, int, int]]:
    """Rândul r → (textul celui mai apropiat rând cu text de deasupra, al câtelea rând cu acel text e, cât de jos e r)."""
    out: dict[int, tuple[str, int, int]] = {}
    seen: dict[str, int] = {}
    last, occ, off = "", 0, 0
    for r in range(1, ws.max_row + 1):
        k = _key(ws, r)
        if k:
            seen[k] = seen.get(k, 0) + 1
            last, occ, off = k, seen[k], 0
        else:
            off += 1
        out[r] = (last, occ, off)
    return out


def anchor_at(ws, r: int, cellmap: dict | None = None, table: dict | None = None) -> dict:
    """Unde se ține corectura de pe rândul r: rândul unei plăți / al unui avans → după plată; altfel după eticheta de deasupra."""
    src = (cellmap or {}).get((ws.title, r))
    if src:
        return {"row": src["row"]} if "row" in src else {"adv": src["adv"]}
    table = table if table is not None else anchors(ws)
    if r in table:
        k, occ, off = table[r]
    else:  # sub ultimul rând al foii
        k, occ, off = table.get(ws.max_row, ("", 0, ws.max_row))
        off += r - ws.max_row
    return {"k": k, "occ": occ, "off": off}


def same_anchor(a: dict, b: dict) -> bool:
    keys = ("row",) if "row" in a else ("adv",) if "adv" in a else ("k", "occ", "off")
    return all(a.get(k) == b.get(k) for k in keys) and ("row" in a) == ("row" in b) and ("adv" in a) == ("adv" in b)


def locate(ws, o: dict, cellmap: dict | None = None, labels: dict | None = None) -> int | None:
    """Rândul de acum al corecturii `o` (după plată sau după etichetă + distanță)."""
    if "row" in o or "adv" in o:
        want = ("row", o["row"]) if "row" in o else ("adv", o["adv"])
        for (sh, r), src in (cellmap or {}).items():
            if sh == ws.title and src.get(want[0]) == want[1]:
                return r
        return None
    if labels is None:
        labels = {}
        for r, (k, occ, off) in anchors(ws).items():
            if off == 0:
                labels[(k, occ)] = r
    k, occ = o.get("k", ""), int(o.get("occ", 0))
    base = labels.get((k, occ), 0 if k == "" else None)
    return None if base is None else base + int(o.get("off", 0))


def _top_left(ws, r: int, c: int) -> tuple[int, int]:
    for mr in ws.merged_cells.ranges:
        if mr.min_row <= r <= mr.max_row and mr.min_col <= c <= mr.max_col:
            return mr.min_row, mr.min_col
    return r, c


def apply_overrides(data: bytes, cells: list[dict], cellmap: dict | None = None) -> tuple[bytes, set[tuple[str, int, int]]]:
    """Corecturile de mână peste fișierul completat. Întoarce și celulele atinse (pentru semnul din previzualizare)."""
    if not cells:
        return data, set()
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data))
    done: set[tuple[str, int, int]] = set()
    index: dict[str, dict] = {}
    for o in cells:
        if o.get("sheet") not in wb.sheetnames:
            continue
        ws = wb[o["sheet"]]
        if ws.title not in index:  # etichetele din fișierul completat, înainte de corecturi
            index[ws.title] = {(k, occ): r for r, (k, occ, off) in anchors(ws).items() if off == 0}
        r = locate(ws, o, cellmap, index[ws.title])
        if r is None:
            continue
        r, c = _top_left(ws, r, int(o["c"]))
        v = parse(o.get("v"))
        cell = ws.cell(r, c)
        cell.value = v
        if isinstance(v, datetime):
            cell.number_format = "dd.mm.yyyy"
        done.add((ws.title, r, c))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), done


def as_text(v) -> str:
    """Valoarea din celulă, cum se scrie în bara de formule."""
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, float):
        return f"{v:.10g}".replace(".", ",")
    if isinstance(v, (int, Decimal)):
        return str(v).replace(".", ",")
    return str(v)


def field_value(field: str, text: str):
    """Textul din celulă → valoarea câmpului plății / rândului de avans (cu verificare)."""
    v = parse(text)
    if field in ("pay_date",):
        if v is None:
            return None
        if isinstance(v, datetime):
            return v.date()
        raise ValueError("Scrieți data ca zz.ll.aaaa")
    if field in ("amount_mdl", "rate", "opening", "paid", "recognized"):
        if v is None:
            return None if field == "rate" else Decimal(0)
        if isinstance(v, (int, float)):
            return Decimal(str(v))
        raise ValueError("Scrieți un număr (ex. 1 234,56)")
    return (str(text).strip() or None) if text is not None else None



def _norm(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float, Decimal)):
        return f"{float(v):.6f}"
    if isinstance(v, str) and v.startswith("="):
        return re.sub(r"\s|\$", "", v).upper()
    return as_text(v).strip()


def snapshot(data: bytes, sheets: list[str], max_rows: int = 600, max_cols: int = 60) -> dict:
    """Ce s-a trimis în foaia Google: textul fiecărei celule nevide (pentru a vedea apoi ce s-a schimbat acolo)."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data))
    out: dict = {}
    for name in sheets:
        if name not in wb.sheetnames:
            continue
        ws = wb[name]
        out[name] = {f"{r}:{c}": t for r in range(1, min(ws.max_row, max_rows) + 1) for c in range(1, min(ws.max_column, max_cols) + 1)
                     if (t := _norm(ws.cell(r, c).value))}  # fmt: skip
    return out


def _label(get, r: int) -> str:
    for c in range(1, 4):
        t = get(r, c)
        if t and not t.startswith("=") and not re.match(r"^-?[\d.,]+$", t) and len(t) > 2:
            return t
    return ""


def diff(base: dict, theirs: bytes, max_rows: int = 600, max_cols: int = 60) -> tuple[list[dict], list[str]]:
    """Ce s-a schimbat în foaia Google față de ce i s-a trimis, celulă cu celulă, pe foile raportului. Foile în care s-au
    inserat sau șters rânduri în Google (etichetele s-au mutat) nu se compară: acolo totul ar părea schimbat."""
    import openpyxl

    b = openpyxl.load_workbook(io.BytesIO(theirs))
    out: list[dict] = []
    shifted: list[str] = []
    for name, cells in base.items():
        if name not in b.sheetnames:
            continue
        ws = b[name]
        rows = max(ws.max_row, *(int(k.split(":")[0]) for k in cells)) if cells else ws.max_row
        rows = min(rows, max_rows)
        mine = {r: _label(lambda r_, c_: cells.get(f"{r_}:{c_}", ""), r) for r in range(1, rows + 1)}
        their = {r: _label(lambda r_, c_: _norm(ws.cell(r_, c_).value), r) for r in range(1, rows + 1)}
        moved = sum(1 for r, t in mine.items() if t and their.get(r) != t
                    and any(their.get(r + d) == t for d in (-5, -4, -3, -2, -1, 1, 2, 3, 4, 5)))  # fmt: skip
        if moved >= 2:
            shifted.append(name)
            continue
        for r in range(1, rows + 1):
            for c in range(1, min(ws.max_column, max_cols) + 1):
                y = ws.cell(r, c).value
                if _norm(y) != cells.get(f"{r}:{c}", ""):
                    out.append({"sheet": name, "r": r, "c": c, "before": cells.get(f"{r}:{c}", ""), "after": as_text(y)})
    return out, shifted


_REF = re.compile(r"(?<![A-Za-z_'!\d])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\d(])")


def _shape(f: str, r: int, c: int) -> tuple[str, bool]:
    """Formula cu referințele scrise față de celula ei (ca R1C1). Al doilea: toate referințele sunt în coloana ei."""
    from openpyxl.utils import column_index_from_string

    own = True

    def sub(m):
        nonlocal own
        dc = column_index_from_string(m.group(2)) - c
        own = own and dc == 0
        return f"R[{int(m.group(4)) - r}]C[{dc}]"

    return _REF.sub(sub, f.replace(" ", "").upper()), own


def _rows_of(f: str) -> str:
    return ",".join(m.group(4) for m in _REF.finditer(f.upper()))


def form_checks(wb, sheets: list | None = None, limit: int = 10) -> list[str]:
    """Greșeli de formulă din formular (nu le corectează programul, le spune): două coloane alăturate de totaluri care nu adună
    aceleași rânduri și o sumă scrisă de mână între formule la fel (de ex. soldul final)."""
    from openpyxl.utils import get_column_letter as L

    out: list[str] = []
    for ws in sheets or wb.worksheets:
        nr, nc = min(ws.max_row, 600), min(ws.max_column, 40)
        val = {(r, c): ws.cell(r, c).value for r in range(1, nr + 1) for c in range(1, nc + 1)}
        isf = lambda v: isinstance(v, str) and v.startswith("=")  # noqa: E731
        for (r, c), v in val.items():
            if not isf(v):
                continue
            right = val.get((r, c + 1))
            if isf(right) and "SUM" in v.upper() and "SUM" in right.upper() and "!" not in v + right and _REF.search(v):
                a, own_a = _shape(v, r, c)
                b, own_b = _shape(right, r, c + 1)
                if own_a and own_b and a != b:
                    out.append(f"„{ws.title}” {L(c)}{r} și {L(c + 1)}{r} nu adună aceleași rânduri ({_rows_of(v)} față de {_rows_of(right)})")
        for (r, c), v in val.items():
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            up, down = val.get((r - 1, c)), val.get((r + 1, c))
            if isf(up) and isf(down) and _shape(up, r - 1, c)[0] == _shape(down, r + 1, c)[0] and any(ch in up for ch in "+-*/"):
                out.append(f"„{ws.title}” {L(c)}{r}: sumă scrisă de mână între formule la fel ({up} deasupra) — poate trebuia formula")
    if len(out) > limit:
        out = out[:limit] + [f"… și încă {len(out) - limit} locuri de verificat în formular"]
    return out
