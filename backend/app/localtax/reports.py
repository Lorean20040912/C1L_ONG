"""Rapoartele taxelor locale (impozit pe bunuri imobiliare) pentru motorul L7: calcul pe an și grafic de plată.

Nu există format oficial de export în repo (nici exemplu, nici schemă): ieșirea este tabelul / Excel / PDF de verificare.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.auth.deps import OrgContext
from app.l7.builders import bad
from app.l7.tabular import Col, Row, Table, plain
from app.localtax import service as svc

ZERO = Decimal(0)


def build_local_tax(db: Session, ctx: OrgContext, q: dict) -> Table:
    try:
        year = int(q.get("year") or date.today().year)
    except ValueError:
        raise bad("Anul nu este valid") from None
    kind = q.get("kind") or None
    if kind not in (None, "building", "land"):
        raise bad("Tipul obiectului trebuie să fie „building” sau „land”")
    lines = svc.calc_year(db, ctx.organization_id, year, kind)
    cols = [Col("kind", "Tip", "text", 9), Col("name", "Obiect", "text", 28), Col("cadastral", "Nr. cadastral", "text", 16), Col("area", "Suprafața, m²", "money", 12),
            Col("value", "Valoarea impozabilă", "money", 16), Col("rate", "Cota, %", "num", 9), Col("months", "Luni", "num", 7),
            Col("annual", "Impozit anual", "money", 14), Col("tax", "Impozit calculat", "money", 15), Col("note", "Observații", "text", 24)]  # fmt: skip
    title = {"building": "Impozit pe clădiri", "land": "Impozit pe terenuri"}.get(kind, "Impozit pe bunuri imobiliare")
    t = Table("local-tax", title, f"Anul {year}", cols, params={k: v for k, v in q.items() if v})
    tot_value = tot_tax = ZERO
    for ln in lines:
        o = ln.obj
        note = (o.exemption_note or "scutit") if o.exempt else ""
        t.rows.append(Row({"kind": svc.KIND_LABELS[o.kind], "name": o.name, "cadastral": o.cadastral_no or "", "area": o.area_m2, "value": o.taxable_value,
                           "rate": plain(o.rate_pct), "months": ln.months, "annual": ln.annual_tax, "tax": ln.tax, "note": note},
                          drill={"kind": "screen", "screen": "local-tax-objects", "title": "Taxe locale — obiecte"}))  # fmt: skip
        tot_value += o.taxable_value
        tot_tax += ln.tax
    t.totals = {"value": tot_value, "tax": tot_tax}
    first, second = svc.installments(tot_tax)
    (m1, d1), (m2, d2) = svc.INSTALLMENT_DUE
    t.rows.append(Row({"name": f"Rata 1 — termen {date(year, m1, d1):%d.%m.%Y}", "tax": first}, bold=True, subtotal=True))
    t.rows.append(Row({"name": f"Rata 2 — termen {date(year, m2, d2):%d.%m.%Y}", "tax": second}, bold=True, subtotal=True))
    t.checks = [
        {"label": "Rata 1 + Rata 2 = impozit calculat", "ok": first + second == tot_tax, "expected": tot_tax, "actual": first + second},
        {"label": "Total = suma impozitelor pe obiect", "ok": tot_tax == sum((ln.tax for ln in lines), ZERO), "expected": tot_tax, "actual": sum((ln.tax for ln in lines), ZERO)},
    ]  # fmt: skip
    if not lines:
        t.notes.append("Nu există obiecte impozabile în registru pentru anul ales (Taxe locale → Obiecte impozabile).")
    t.notes.append("Cotele sunt cele introduse pe obiect (stabilite de consiliul local); luna dobândirii / înstrăinării se numără integral.")
    t.notes.append("Formatul oficial de declarație către primărie nu este disponibil în aplicație: tabelul / Excel / PDF servesc la completarea declarației.")
    return t
