"""Declarația TL13 (taxe locale) în XML, structura exemplului oficial `docs/exemple-fisc/tl13_2026-S1_anonim.xml`.

Sumele pe rânduri se introduc manual (cotele taxelor le stabilește consiliul local — la primărie sau pe site-ul ei);
fiecare rând are codul său în formular (`r<cod>c7` = calculat, `r<cod>c10` = de plată). Denumirile rândurilor sunt
denumirile, clasificarea bugetară și unitățile sunt din formularul tipărit TL13."""

from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

# (eticheta elementului, codul rândului în formular, clasificarea bugetară, denumirea taxei, unitatea de măsură) — formularul TL13
ROWS = [("row", "12228", "114412", "Taxa pentru amenajarea teritoriului", "Numărul"),
        ("row1", "11556", "142211", "Taxa de organizare a licitațiilor și loteriilor pe teritoriul unității administrativ-teritoriale", "Lei"),
        ("row2", "11541", "114414", "Taxa de plasare (amplasare) a publicității (reclamei)", "Lei"),
        ("row3", "12232", "114423", "Taxa de aplicare a simbolicii locale", "Lei"),
        ("row4", "12230", "114418", "Taxa pentru unitățile comerciale și/sau de prestări servicii", "Numărul de unități"),
        ("row5", "12227", "114411", "Taxa de piață", "Numărul de m2"),
        ("row6", "12229", "114421", "Taxa pentru cazare", "Lei"),
        ("row7", "11542", "114422", "Taxa balneară", "Lei"),
        ("row8", "11539", "114413", "Taxa pentru prestarea serviciilor de transport auto de călători pe teritoriul municipiilor, orașelor și satelor (comunelor)", "Numărul de unități"),
        ("row9", "12234", "114416", "Taxa pentru parcare", "Numărul de m2"),
        ("row10", "12269", "114415", "Taxa pentru dispozitivele publicitare", "Numărul de m2")]  # fmt: skip
CODES = [r[1] for r in ROWS]


def catalog() -> list[dict]:
    return [{"code": c, "budget_class": k, "name": n, "unit": u} for _, c, k, n, u in ROWS]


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
    for tag, c, *_ in ROWS:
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
