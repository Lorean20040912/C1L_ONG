"""Citirea bugetului de proiect din Excel (forma finanțatorului): liniile, sumele, împărțirea pe perioade.

Nu există un format unic: capul tabelului se caută după cuvinte („Categoria”, „Unitate”, „Cost”, „Total”…),
codurile se normalizează (`3.4` ca număr, `5.1.2..`, `4.5.2`), subtotalurile nu devin linii — devin verificări.
Fiecare linie primește `flags`: câmpurile de care programul nu e sigur (se arată cu roșu la verificare).
"""

import io
import re
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ZERO = Decimal(0)
CENT = Decimal("0.01")

_CODE = re.compile(r"^\(?\s*(\d{1,2}(?:\s*\.\s*\d{1,3})*)\s*\.*\s*\)?\.?$")
_RANGE = re.compile(r"(\d{1,2}(?:\.\d{1,3})+)\.?\s*[-–—]\s*(\d{1,2}(?:\.\d{1,3})+)")
_DATE_RANGE = re.compile(r"(\d{1,2})[./](\d{1,2})[./](\d{4})\s*[-–—]\s*(\d{1,2})[./](\d{1,2})[./](\d{4})")


def norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


def norm_code(v) -> str | None:
    """`1.1.1.` → `1.1.1`; 3.4 (număr) → `3.4`; `5.1.2..` → `5.1.2`; textul fără cod → None."""
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if float(v) != float(v) or v < 0 or v > 99:
            return None
        s = f"{v:g}" if isinstance(v, float) else str(v)
    else:
        s = str(v).strip()
    m = _CODE.match(s)
    if not m:
        return None
    return re.sub(r"\s+", "", m.group(1)).strip(".")


def codes_in(text) -> list[str]:
    """Toate codurile dintr-o celulă de tipul `4.1.1. 4.3.1.` sau `4.7.1. - 4.7.4.` (intervalul se desface)."""
    s = str(text or "")
    out: list[str] = []
    for a, b in _RANGE.findall(s):
        pa, pb = a.split("."), b.split(".")
        if len(pa) == len(pb) and pa[:-1] == pb[:-1] and int(pb[-1]) >= int(pa[-1]) and int(pb[-1]) - int(pa[-1]) < 50:
            out += [".".join(pa[:-1] + [str(i)]) for i in range(int(pa[-1]), int(pb[-1]) + 1)]
    s = _RANGE.sub(" ", s)
    for tok in re.split(r"[\s,;]+", s):
        c = norm_code(tok)
        if c and "." in c or (c and tok.strip().endswith(".")):
            out.append(c)
    seen: list[str] = []
    for c in out:
        if c not in seen:
            seen.append(c)
    return seen


def num(v) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        try:
            return Decimal(str(v))
        except InvalidOperation:
            return None
    s = str(v).strip().replace("\xa0", "").replace(" ", "")
    if not s or s in {"-", "–", "—", "x", "X"}:
        return None
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def q2(v: Decimal | None) -> Decimal:
    return (v or ZERO).quantize(CENT, ROUND_HALF_UP)


# cheie → cuvinte din capul coloanei (fără diacritice); prima potrivire câștigă
HEAD = [
    ("spec", ("specific",)),
    ("unit", ("unitate de masura", "unitatea de masura", "u/m", "um")),
    ("qty", ("nr. de unitati", "nr de unitati", "numar de unitati", "nr. unitati", "cantitat")),
    ("unit_cost", ("cost unitate", "cost unitar", "costul unitar", "pret unitar")),
    ("donor", ("solicitat",)),
    ("own", ("contributia solicitantului", "contributia proprie", "contributie proprie", "cofinantare")),
    ("other", ("donator", "alti donatori", "alte surse")),
    ("total", ("total buget", "total")),
    ("just", ("justific",)),
    ("category", ("categoria", "denumire", "articol")),
]


def _header_map(row: list) -> dict[str, int]:
    out: dict[str, int] = {}
    for i, v in enumerate(row):
        t = norm(v)
        if not t:
            continue
        if _DATE_RANGE.search(t):
            out.setdefault("periods", [])  # type: ignore[arg-type]
            out["periods"].append(i)  # type: ignore[union-attr]
            continue
        if t in {"#", "nr", "nr.", "cod", "codul"}:
            out.setdefault("num", i)
            continue
        for key, words in HEAD:
            if key in out:
                continue
            if any(w == t or (len(w) > 3 and w in t) for w in words):
                out[key] = i
                break
    return out


def _score(m: dict) -> int:
    return sum(k in m for k in ("category", "unit", "qty", "unit_cost", "donor", "total", "spec")) + (2 if "periods" in m else 0)


def _period(text: str, no: int) -> dict | None:
    m = _DATE_RANGE.search(text or "")
    if not m:
        return None
    d1, m1, y1, d2, m2, y2 = map(int, m.groups())
    try:
        start, end = date(y1, m1, d1), date(y2, m2, d2)
    except ValueError:
        return None
    return {"no": no, "start": start.isoformat(), "end": end.isoformat(), "label": f"{start:%d.%m.%Y}–{end:%d.%m.%Y}"}


def parse_budget(data: bytes, file_name: str = "buget.xlsx") -> dict:
    """Bugetul din primul tabel detaliat găsit. Întoarce `meta`, `periods`, `lines` (cu `flags`) și `checks`."""
    import openpyxl

    if not file_name.lower().endswith((".xlsx", ".xlsm")):
        raise ValueError("Bugetul se încarcă din Excel (.xlsx)")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=False)
    except Exception as exc:  # noqa: BLE001 — fișier stricat sau alt format
        raise ValueError(f"Fișierul Excel nu se poate citi: {exc.__class__.__name__}") from None

    best = None
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 1500), values_only=True)]
        for i, r in enumerate(rows[:400]):
            m = _header_map(r)
            sc = _score(m)
            if sc >= 4 and (best is None or sc > best[0] or (sc == best[0] and i > best[2] and best[3] is ws)):
                best = (sc, ws, i, ws, rows, m)
    if best is None:
        raise ValueError("Nu am găsit tabelul bugetului: lipsește capul cu „Categoria”, „Cost unitate”, „Total”…")
    _, ws, hi, _, rows, cols = best
    head = rows[hi]

    text_all = " ".join(norm(c) for r in rows[: hi + 1] for c in r if c)
    meta: dict = {"sheet": ws.title, "header_row": hi + 1, "currency": None, "title": None, "start": None, "end": None}
    for cur in ("eur", "usd", "mdl", "lei", "ron"):
        if re.search(rf"\b{cur}\b", text_all):
            meta["currency"] = "MDL" if cur == "lei" else cur.upper()
            break
    for r in rows[:hi]:
        cells = [c for c in r if c not in (None, "")]
        if len(cells) >= 2:
            label = norm(cells[0])
            val = str(cells[1]).strip()
            if "denumirea proiectului" in label or label.startswith("proiect"):
                meta["title"] = val.strip("”“\"' ")
            elif "durata" in label or "perioada" in label:
                p = _period(val, 0)
                if p:
                    meta["start"], meta["end"] = p["start"], p["end"]

    periods = []
    for n, ci in enumerate(cols.get("periods", []), start=1):
        p = _period(str(head[ci]), n)
        if p:
            p["col"] = ci
            periods.append(p)

    lines: list[dict] = []
    checks: list[dict] = []
    current_cat: str | None = None
    current_group: str | None = None
    letters = {"a", "b", "c", "d", "e", "f", "g"}

    def cell(r, key):
        i = cols.get(key)
        return r[i] if i is not None and i < len(r) else None

    first_money = min([cols[k] for k in ("unit", "qty", "unit_cost", "donor", "total") if k in cols] or [len(head)])
    spec_col = cols.get("spec", first_money)

    for ri in range(hi + 1, len(rows)):
        r = rows[ri] + [None] * max(0, len(head) - len(rows[ri]))
        vals = [v for v in r if v not in (None, "")]
        if not vals:
            continue
        if all(norm(v) in letters or norm(v) in {"h", "i", "j", "k", "l"} for v in vals):
            continue  # rândul cu literele coloanelor
        lead = [norm(v) for v in r[:first_money] if v not in (None, "")]
        joined = " ".join(lead)
        amounts = {k: num(cell(r, k)) for k in ("qty", "unit_cost", "donor", "own", "other", "total")}
        has_code = any(norm_code(v) for v in r[:first_money] if v not in (None, ""))
        if not lead and not cell(r, "spec"):
            continue  # doar sume, fără nume și cod: un subtotal nesemnat
        if any(t.startswith(("subtotal", "total", "sub-total")) for t in lead) or (not has_code and re.search(r"\b(sub)?total\b", joined)):
            got = amounts["total"] if amounts["total"] is not None else amounts["donor"]
            scope = None
            m = re.search(r"(\d+(?:\.\d+)*)\.?\s*$", joined)
            if "categoria" in joined and m:
                scope = m.group(1)
            elif m and "subtotal" in joined:
                scope = m.group(1)
            is_total = scope is None and "subtotal" not in joined
            checks.append({"row": ri + 1, "kind": "total" if is_total else "subtotal",
                           "scope": scope or current_cat, "total": got, "donor": amounts["donor"], "label": joined[:60]})  # fmt: skip
            if is_total:
                break  # după totalul general urmează note, semnături
            continue

        # codurile din primele coloane (A = categorie/grup, B = linie)
        codes = []
        names = []
        for ci in range(0, spec_col):
            v = r[ci]
            if v in (None, ""):
                continue
            c = norm_code(v)
            if c is not None and (isinstance(v, (int, float)) or str(v).strip().endswith(".") or "." in str(v)):
                codes.append(c)
            else:
                names.append(str(v).strip())
        has_money = any(amounts[k] is not None for k in ("donor", "total", "unit_cost"))
        name = re.sub(r"\s{2,}", " ", names[0]).strip() if names else ""
        code = codes[-1] if codes else None
        if not has_money:
            if code and code.count(".") == 0:
                current_cat, current_group = code, None
                lines.append({"code": code, "name": name, "level": 0, "kind": "category", "flags": [], "row": ri + 1})
            elif code:
                current_group = code
                lines.append({"code": code, "name": name, "level": 1, "kind": "group", "flags": [], "row": ri + 1})
            continue

        flags: list[dict] = []
        if not code:
            base = current_group or current_cat or "0"
            n = sum(1 for x in lines if x["kind"] == "line" and x["code"].startswith(base + ".")) + 1
            code = f"{base}.{n}"
            flags.append({"field": "code", "msg": "Codul liniei lipsește în fișier — l-am pus eu"})
        if not name:
            name = re.sub(r"\s+", " ", str(cell(r, "spec") or "")).strip()[:120]
            flags.append({"field": "name", "msg": "Denumirea lipsește — am luat începutul specificării"})
        elif len(name) > 160:
            flags.append({"field": "name", "msg": "Denumirea e foarte lungă — scurtați-o"})
        donor, own, other, total = (amounts[k] for k in ("donor", "own", "other", "total"))
        qty, ucost = amounts["qty"], amounts["unit_cost"]
        if total is None:
            total = sum((x or ZERO for x in (donor, own, other)), ZERO)
        if donor is None and own is None and other is None:
            donor = total
            flags.append({"field": "donor", "msg": "Nu e clar cât e de la finanțator — am pus totalul"})
        parts = sum((x or ZERO for x in (donor, own, other)), ZERO)
        if abs(parts - total) > Decimal("0.5"):
            flags.append({"field": "total", "msg": f"Surse {q2(parts)} ≠ total {q2(total)}"})
        if qty is not None and ucost is not None and abs(qty * ucost - total) > Decimal("0.5") and abs(qty * ucost - (donor or ZERO)) > Decimal("0.5"):
            flags.append({"field": "unit_cost", "msg": f"Cantitate × cost = {q2(qty * ucost)}, dar totalul e {q2(total)}"})
        per = [num(r[p["col"]]) if p["col"] < len(r) else None for p in periods]
        per_vals = [q2(x) for x in per]
        if periods and any(x is not None for x in per):
            s = sum(per_vals, ZERO)
            if abs(s - q2(donor)) > Decimal("0.5") and abs(s - q2(total)) > Decimal("0.5"):
                flags.append({"field": "periods", "msg": f"Pe perioade {s} ≠ de la finanțator {q2(donor)}"})
        elif periods and q2(donor) > 0:
            flags.append({"field": "periods", "msg": "Suma nu e împărțită pe perioade"})
        lines.append({
            "code": code, "name": name, "level": 2, "kind": "line", "parent": current_group or current_cat,
            "unit": (str(cell(r, "unit")).strip() if cell(r, "unit") not in (None, "") else None),
            "qty": str(qty) if qty is not None else None, "unit_cost": str(q2(ucost)) if ucost is not None else None,
            "donor": str(q2(donor)), "own": str(q2(own)), "other": str(q2(other)), "total": str(q2(total)),
            "periods": [str(x) for x in per_vals] if periods else [],
            "spec": (str(cell(r, "spec")).strip()[:2000] if cell(r, "spec") else None),
            "flags": flags, "row": ri + 1,
        })  # fmt: skip

    leaves = [x for x in lines if x["kind"] == "line"]
    seen: dict[str, int] = {}
    for x in leaves:
        seen[x["code"]] = seen.get(x["code"], 0) + 1
    for x in leaves:
        if seen[x["code"]] > 1:
            x["flags"].append({"field": "code", "msg": f"Codul {x['code']} apare de {seen[x['code']]} ori"})
    for x in lines:  # categoriile și grupurile: suma copiilor
        if x["kind"] != "line":
            kids = [y for y in leaves if y["code"].startswith(x["code"] + ".")]
            x["donor"] = str(sum((Decimal(y["donor"]) for y in kids), ZERO))
            x["total"] = str(sum((Decimal(y["total"]) for y in kids), ZERO))
    warnings: list[dict] = []
    for c in checks:
        got = c["total"] if c["total"] is not None else c["donor"]
        if got is None:
            continue
        kids = leaves if c["kind"] == "total" else [y for y in leaves if c["scope"] and (y["code"] == c["scope"] or y["code"].startswith(c["scope"] + "."))]
        if not kids:
            continue
        mine = sum((Decimal(y["total"]) for y in kids), ZERO) if c["total"] is not None else sum((Decimal(y["donor"]) for y in kids), ZERO)
        ok = abs(mine - got) <= Decimal("0.5")
        warnings.append({"ok": ok, "label": c["label"], "row": c["row"], "file": str(q2(got)), "lines": str(q2(mine)),
                         "msg": ("" if ok else f"Rândul {c['row']} „{c['label']}”: în fișier {q2(got)}, liniile dau {q2(mine)}")})  # fmt: skip
    totals = {k: str(sum((Decimal(y[k]) for y in leaves), ZERO)) for k in ("donor", "own", "other", "total")}
    for p in periods:
        p.pop("col", None)
    return {"meta": meta, "periods": periods, "lines": lines, "checks": warnings, "totals": totals,
            "unsure": sum(1 for x in leaves if x["flags"])}  # fmt: skip
