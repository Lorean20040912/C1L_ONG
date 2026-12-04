"""Declarația TL13 (taxe locale) în XML, structura exemplului oficial `docs/exemple-fisc/tl13_2026-S1_anonim.xml`.

Sumele pe rânduri se introduc manual (cotele taxelor le stabilește consiliul local — la primărie sau pe site-ul ei);
fiecare rând are codul său în formular (`r<cod>c7` = calculat, `r<cod>c10` = de plată). Denumirile rândurilor sunt
de confirmat: exemplul conține doar codurile; ordinea e cea din fișier."""

from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

# (eticheta elementului, codul rândului în formular), în ordinea din exemplul oficial
ROWS = [("row", "12228"), ("row1", "11556"), ("row2", "11541"), ("row3", "12232"), ("row4", "12230"), ("row5", "12227"),
        ("row6", "12229"), ("row7", "11542"), ("row8", "11539"), ("row9", "12234"), ("row10", "12269")]  # fmt: skip
CODES = [c for _, c in ROWS]


def _amt(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def build_xml(*, fiscal: str, name: str, cuatm: str, cuatm_title: str, fisc: str, fisc_title: str, year: int, semester: int,
              amounts: dict[str, Decimal | str | float], director: str = "", accountant: str = "", caem: str = "") -> str:
    if semester not in (1, 2):
        raise ValueError("Semestrul trebuie să fie 1 sau 2")
    bad = set(amounts) - set(CODES)
    if bad:
        raise ValueError(f"Cod de rând necunoscut: {sorted(bad)[0]}")
    a = {c: _amt(amounts.get(c)) for c in CODES}
    e = lambda t: escape(t, {'"': "&quot;"})  # noqa: E731
    cell = lambda tag, v: f"<{tag}>{v:.2f}</{tag}>" if v else f"<{tag} />"  # noqa: E731
    out = ['<?xml version="1.0" encoding="UTF-8" ?>', f'<dec TypeName="tl13"><fiscCod><fiscal>{e(fiscal)}</fiscal><name>{e(name)}</name>'
           f'<cuatm title="{e(cuatm_title)}">{e(cuatm)}</cuatm><fisc title="{e(fisc_title)}">{e(fisc)}</fisc></fiscCod>'
           f"<peroidnalog><datefisc>S/{semester}/{year}</datefisc></peroidnalog><table>"]
    for tag, c in ROWS:
        v = a[c]
        out.append(f"<{tag}><r{c}c5 /><r{c}c6 />{cell(f'r{c}c7', v)}<r{c}c8 /><r{c}c9 />{cell(f'r{c}c10', v)}</{tag}>")
    total = sum(a.values(), Decimal(0))
    out.append(f"<row11>{cell('totalc7', total)}<totalc8 /><totalc9 />{cell('totalc10', total)}</row11></table>")
    out.append(f"<GroupsummContr>{cell('summContr', total)}</GroupsummContr>")
    out.append(f"<director><director>{e(director)}</director><contabil>{e(accountant)}</contabil></director>")
    for i, c in enumerate(CODES):
        n = i + 2
        row = (f'<row line="1"><r{c}c1>1</r{c}c1><r{c}c3 /><r{c}c4 title="" /><r{c}c7 /><r{c}c8 /><r{c}c9 /><r{c}c10 /><r{c}c11 /><r{c}c12 /></row>')
        tot = f"<total><r{c}c7 /><r{c}c9 /><r{c}c10 /><r{c}c11 /><r{c}c12 /></total>"
        if i == len(CODES) - 1:
            out.append(f"<table{n}>{row}<total><totalc9 /><totalc10 /><totalc11 /><totalc12 /></total></table{n}><table{n}{n}>{tot}</table{n}{n}>")
        else:
            out.append(f"<table{n}>{row}</table{n}><table{n}{n}>{tot}</table{n}{n}>")
    out.append(f"<group5><fiscal1>{e(fiscal)}</fiscal1><name1>{e(name)}</name1></group5><caem>{e(caem)}</caem></dec>")
    return out[0] + "\n" + "".join(out[1:])
