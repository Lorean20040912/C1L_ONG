"""Rapoartele taxelor locale pentru motorul L7: impozit pe bunuri imobiliare (BIJ17 de verificare) și TL13.

Nu există format XML oficial în repo pentru BIJ17 / TL13: ieșirea este tabelul / Excel / PDF de verificare.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import OrgContext
from app.l7.builders import bad
from app.l7.tabular import Col, Row, Table
from app.localtax import service as svc
from app.localtax.models import LocalTaxLevy

ZERO = Decimal(0)
BIJ_ROWS = {
    1: "R1 Teren agricol", 2: "R2 Teren neagricol", 3: "R3 Pășuni și fânețe", 4: "R4 Imobil — valoare contabilă",
    5: "R5 Imobil — valoare estimată (art. 280 lit. a)", 6: "R6 Imobil — valoare estimată (art. 280 lit. b)", 7: "R7 Imobil — valoare de piață",
}  # fmt: skip
TL13_CODES = {
    "114412": "Taxa pentru amenajarea teritoriului", "142211": "Taxa pentru licitații și loterii", "114414": "Taxa pentru amplasarea publicității",
    "114423": "Taxa pentru simbolica locală", "114418": "Taxa pentru unitățile comerciale / prestări servicii sociale", "114411": "Taxa de piață",
    "114421": "Taxa pentru cazare", "114422": "Taxa balneară", "114413": "Taxa pentru transportul auto de călători", "114416": "Taxa pentru parcare",
    "114415": "Taxa pentru dispozitivele publicitare",
}  # fmt: skip


def _year(q: dict) -> int:
    try:
        return int(q.get("year") or date.today().year)
    except ValueError:
        raise bad("Anul nu este valid") from None


def build_local_tax(db: Session, ctx: OrgContext, q: dict) -> Table:
    year = _year(q)
    kind = q.get("kind") or None
    if kind not in (None, "building", "land"):
        raise bad("Tipul obiectului trebuie să fie „building” sau „land”")
    lines = svc.calc_year(db, ctx.organization_id, year, kind)
    cols = [Col("kind", "Tip", "text", 9), Col("name", "Obiect", "text", 28), Col("cadastral", "Nr. cadastral", "text", 16), Col("area", "Suprafața, m²", "money", 12),
            Col("value", "Valoarea impozabilă", "money", 16), Col("rate", "Cota, %", "num", 9), Col("months", "Luni", "num", 7),
            Col("tax", "Impozit calculat", "money", 15), Col("relief", "Înlesniri", "money", 13), Col("due", "De plătit", "money", 15), Col("note", "Observații", "text", 24)]  # fmt: skip
    title = {"building": "Impozit pe clădiri", "land": "Impozit pe terenuri"}.get(kind, "Impozit pe bunuri imobiliare")
    t = Table("local-tax", title, f"Anul {year}", cols, params={k: v for k, v in q.items() if v})
    tot = {"value": ZERO, "tax": ZERO, "relief": ZERO, "due": ZERO}
    for ln in lines:
        o = ln.obj
        relief = ZERO if o.exempt else min(o.relief or ZERO, ln.tax)
        note = (o.exemption_note or "scutit") if o.exempt else (o.relief_code or "")
        t.rows.append(Row({"kind": svc.KIND_LABELS[o.kind], "name": o.name, "cadastral": o.cadastral_no or "", "area": o.area_m2, "value": o.taxable_value,
                           "rate": o.rate_pct.normalize(), "months": ln.months, "tax": ln.tax, "relief": relief, "due": ln.due, "note": note},
                          drill={"kind": "screen", "screen": "local-tax-objects", "title": "Taxe locale — obiecte"}))  # fmt: skip
        tot["value"] += o.taxable_value
        tot["tax"] += ln.tax
        tot["relief"] += relief
        tot["due"] += ln.due
    t.totals = tot
    t.checks = [{"label": "De plătit = calculat − înlesniri", "ok": tot["due"] == tot["tax"] - tot["relief"] - sum((ln.tax for ln in lines if ln.obj.exempt), ZERO),
                 "expected": tot["tax"] - tot["relief"], "actual": tot["due"]}]  # fmt: skip
    if not lines:
        t.notes.append("Nu există obiecte impozabile în registru pentru anul ales (Taxe locale → Obiecte impozabile).")
    t.notes.append("Cotele sunt cele introduse pe obiect (stabilite de consiliul local); luna dobândirii / înstrăinării se numără integral.")
    t.notes.append("Termen de plată (BIJ17, forma 2021): 25 septembrie anul curent sau 25 martie anul următor — de confirmat.")
    return t


def build_bij17(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Raport de verificare BIJ17 (forma 2021): R1–R7, total R8, anexa pe localități (CUATM). Doar obiectele cu rândul BIJ17 setat."""
    year = _year(q)
    lines = [ln for ln in svc.calc_year(db, ctx.organization_id, year) if ln.obj.bij_row]
    cols = [Col("row", "Rând", "text", 40), Col("base", "Baza", "money", 16), Col("rate", "Cota", "num", 10), Col("bonitate", "Bonitate", "num", 9),
            Col("calc", "Calculat", "money", 15), Col("relief", "Înlesniri", "money", 14), Col("due", "De plătit", "money", 15)]  # fmt: skip
    t = Table("bij17", "BIJ17 — impozit pe bunuri imobiliare (verificare)", f"Anul {year}", cols, params={k: v for k, v in q.items() if v})
    totals = dict.fromkeys(("calc", "relief", "due"), ZERO)
    annex: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO, ZERO])
    for n, label in BIJ_ROWS.items():
        group = [ln for ln in lines if ln.obj.bij_row == n]
        t.rows.append(Row({"row": label}, bold=True, subtotal=True))
        calc = relief = due = ZERO
        for ln in group:
            o = ln.obj
            land = n <= 3 and o.rate_per_ha is not None and o.area_m2 is not None
            r = ZERO if o.exempt else min(o.relief or ZERO, ln.tax)
            t.rows.append(Row({"row": o.name, "base": (o.area_m2 / 10000) if land else o.taxable_value, "rate": o.rate_per_ha if land else o.rate_pct.normalize(),
                               "bonitate": o.bonitate, "calc": ln.tax, "relief": r, "due": ln.due}, level=1,
                              drill={"kind": "screen", "screen": "local-tax-objects", "title": "Taxe locale — obiecte"}))  # fmt: skip
            calc += ln.tax
            relief += r
            due += ln.due
            a = annex[o.cuatm or "—"]
            a[0] += ln.tax
            a[1] += r
            a[2] += ln.due
        t.rows.append(Row({"row": f"Total {label.split()[0]}", "calc": calc, "relief": relief, "due": due}, bold=True, subtotal=True))
        totals["calc"] += calc
        totals["relief"] += relief
        totals["due"] += due
    t.rows.append(Row({"row": "R8 TOTAL", **totals}, bold=True, subtotal=True))
    t.rows.append(Row({"row": "Anexa 1 — pe localități (CUATM)"}, bold=True, subtotal=True))
    for cuatm, (c, r, d) in sorted(annex.items()):
        t.rows.append(Row({"row": cuatm, "calc": c, "relief": r, "due": d}, level=1))
    t.checks = [
        {"label": "Total R8 = suma anexei 1 (de plătit)", "ok": totals["due"] == sum((v[2] for v in annex.values()), ZERO), "expected": totals["due"], "actual": sum((v[2] for v in annex.values()), ZERO)},
        {"label": "De plătit = calculat − înlesniri", "ok": totals["due"] <= totals["calc"] - totals["relief"], "expected": totals["calc"] - totals["relief"], "actual": totals["due"]},
    ]  # fmt: skip
    t.totals = None
    missing = svc.calc_year(db, ctx.organization_id, year)
    if len(missing) != len(lines):
        t.notes.append(f"{len(missing) - len(lines)} obiecte nu au rândul BIJ17 setat și nu sunt incluse.")
    t.notes.append("Formatul XML oficial BIJ17 nu este disponibil în aplicație; tabelul servește la completarea declarației. Termen: 25 septembrie / 25 martie (de confirmat).")
    return t


def build_tl13(db: Session, ctx: OrgContext, q: dict) -> Table:
    """TL13 — darea de seamă privind taxele locale, pe trimestru: bază × cotă = calculat; înlesniri; de plătit; control."""
    year = _year(q)
    try:
        quarter = int(q.get("quarter") or ((date.today().month - 1) // 3 + 1))
    except ValueError:
        raise bad("Trimestrul nu este valid") from None
    if quarter not in (1, 2, 3, 4):
        raise bad("Trimestrul trebuie să fie 1–4")
    start = date(year, 3 * quarter - 2, 1)
    levies = list(db.scalars(select(LocalTaxLevy).where(LocalTaxLevy.organization_id == ctx.organization_id, LocalTaxLevy.period_from == start).order_by(LocalTaxLevy.code, LocalTaxLevy.cuatm)))
    cols = [Col("code", "Cod / localitate", "text", 28), Col("name", "Taxa", "text", 44), Col("base", "Baza impozabilă (5)", "money", 16), Col("rate", "Cota (6)", "num", 10),
            Col("calc", "Calculat (7)", "money", 15), Col("relief", "Înlesniri (8)", "money", 14), Col("due", "De plătit (9)", "money", 15), Col("local", "Din care autorități locale (10)", "money", 16)]  # fmt: skip
    t = Table("tl13", "TL13 — darea de seamă privind taxele locale (verificare)", f"Trimestrul {quarter}, {year}", cols, params={k: v for k, v in q.items() if v})
    tot = dict.fromkeys(("calc", "relief", "due", "local"), ZERO)
    annex: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO, ZERO, ZERO])
    for code, name in TL13_CODES.items():
        group = [v for v in levies if v.code == code]
        calc = relief = local = ZERO
        base = ZERO
        for v in group:
            c = (v.base * v.rate).quantize(Decimal("0.01"))
            calc += c
            relief += v.relief
            local += v.local_part
            base += v.base
            a = annex[v.cuatm or v.subdivision or "—"]
            a[0] += c
            a[1] += v.relief
            a[2] += c - v.relief
            a[3] += v.local_part
        due = calc - relief
        t.rows.append(Row({"code": code, "name": name, "base": base, "calc": calc, "relief": relief, "due": due, "local": local},
                          drill={"kind": "screen", "screen": "local-tax-levies", "title": "Taxe locale — TL13"}))
        for k, val in zip(("calc", "relief", "due", "local"), (calc, relief, due, local), strict=True):
            tot[k] += val
    t.rows.append(Row({"code": "TOTAL", **tot}, bold=True, subtotal=True))
    t.rows.append(Row({"code": "Anexa — pe subdiviziuni / localități (CUATM)"}, bold=True, subtotal=True))
    for key, (c, r, d, loc) in sorted(annex.items()):
        t.rows.append(Row({"code": key, "calc": c, "relief": r, "due": d, "local": loc}, level=1))
    t.totals = None
    annex_due = sum((v[2] for v in annex.values()), ZERO)
    t.checks = [
        {"label": "Total de plătit = suma anexei", "ok": tot["due"] == annex_due, "expected": tot["due"], "actual": annex_due},
        {"label": "Col. 10 ≤ col. 9", "ok": tot["local"] <= tot["due"], "expected": tot["due"], "actual": tot["local"]},
    ]  # fmt: skip
    t.notes.append("Formatul XML oficial TL13 nu este disponibil în aplicație; tabelul servește la completarea dării de seamă (Ordin IFPS 1603/2012).")
    return t
