"""TVA12 — declarația lunară cu privire la TVA (XML, formatul docs/exemple-fisc/tva12_2026-10_anonim.xml).

Sursa cifrelor sunt registrele TVA ale lotului L6 (`vat_invoices`, facturile fiscale înregistrate; proporția și
reglementarea din `vat.prepare` / `vat_settlements`). O factură intră în declarația lunii `tax_period` (dacă e
indicată) sau a lunii datei eliberării; o factură cu mai multe cote (mai multe rânduri de registru cu aceeași
serie și același număr) iese ca **un singur rând** în anexă, cu bazele și TVA însumate.

Structura (nu se adaugă câmpuri care nu apar în exemplu):

  table1   row2t  livrări cu cota 20% (ndsSum = baza, sum = TVA)          ← facturi emise, `vat_rate` = 20
           row4t  livrări cu cota 8%                                        ← facturi emise, `vat_rate` = 8
           row9t  total livrări (baza, TVA)                                 = totalul anexei dinamicTable1
           row11t total achiziții cu TVA dedusă (baza, TVA)                = totalul anexei dinamicTable
           row14t TVA reportată din luna precedentă (reglementarea lunii anterioare, `carry_out`)
           row15t = row14t + row11t(TVA) − TVA nedeductibilă (proporția)    (TVA deductibilă totală)
           row18t = row15t − row9t(TVA), când e pozitiv                      (TVA de reportat; verificat pe exemplu)
           row16t = row9t(TVA) − row15t, când e pozitiv (boxa 21 „TVA aferentă bugetului”, de plată)
           row5t..row8t, row10t, row12t, row13t, row17t, row19t: goale (operațiuni pe care registrul nu le distinge)
  dinamicTable   facturile primite: tinFurniz, dataEliberarii, seriaFact, nrFact, valFact (baza), sumTotFact (TVA)
  dinamicTable1  facturile eliberate: tinCump, ... ; `total`: totCol5 = Σ baza, summContr = Σ TVA
  NakladPrimit / NakladEliberat = numărul de rânduri ale anexelor.

Codificare windows-1251, sfârșit de rând CRLF, indentare cu tab, elemente goale `<x/>`, ca în exemplu.
"""

import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree as ET

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Counterparty
from app.l6 import vat
from app.l6.models import VatInvoice, VatSettlement
from app.month_close.depreciation import month_bounds
from app.service_admin.models import OrganizationProfile
from app.workspaces.models import Organization

CENT = Decimal("0.01")
ZERO = Decimal(0)
CLASS_DOHOD = "115"  # group3t/classDohodT, la fel ca în exemplu
COD_PARAG = "01"  # group3t/codParag
ANONYMOUS_BUYER = "000000000000001"  # tinCump al cumpărătorului fără IDNO (persoană fizică), ca în exemplu
RATE_ROWS = {Decimal(20): "2", Decimal(8): "4"}

# textele și numerele boxelor din formularul TVA12 (Ordinul SFS nr. 20 din 27.01.2023), ca în e-Cabinet
ROW_LABELS = {
    "row2t": "Livrări de mărfuri şi servicii (cota standard)", "row4t": "Livrări de mărfuri, servicii la cota redusă",
    "row9t": "Total livrări", "row11t": "Procurări de mărfuri, servicii",
    "row14t": "Trecerea în cont a TVA din perioada precedentă", "row15t": "Total TVA spre deducere",
    "row16t": "TVA aferentă bugetului", "row18t": "TVA destinată trecerii în cont în perioada ulterioară",
}
BOXES = {  # rândul XML → (boxa valorii fără TVA, boxa TVA)
    "row2t": ("1", "2"), "row4t": ("3", "4"), "row9t": ("12", "13"), "row11t": ("14", "15"),
    "row14t": (None, "19"), "row15t": (None, "20"), "row16t": (None, "21"), "row18t": (None, "23"),
}  # fmt: skip


@dataclass
class Row:
    """Un rând al anexei: o factură (toate cotele ei însumate)."""

    tin: str
    issue_date: date
    series: str
    number: str
    base: Decimal = ZERO
    vat: Decimal = ZERO


@dataclass
class Tva12:
    year: int
    month: int
    received: list[Row] = field(default_factory=list)
    issued: list[Row] = field(default_factory=list)
    rates: dict[str, tuple[Decimal, Decimal]] = field(default_factory=dict)  # rândul → (baza, TVA)
    nondeductible: Decimal = ZERO
    carry_in: Decimal = ZERO
    warnings: list[str] = field(default_factory=list)

    @property
    def issued_total(self) -> tuple[Decimal, Decimal]:
        return sum((r.base for r in self.issued), ZERO), sum((r.vat for r in self.issued), ZERO)

    @property
    def received_total(self) -> tuple[Decimal, Decimal]:
        return sum((r.base for r in self.received), ZERO), sum((r.vat for r in self.received), ZERO)

    @property
    def deductible(self) -> Decimal:  # row15t: report + TVA dedusă − nedeductibilă
        return self.carry_in + self.received_total[1] - self.nondeductible

    @property
    def carry_out(self) -> Decimal:  # row18t: TVA de reportat
        return max(self.deductible - self.issued_total[1], ZERO)

    @property
    def payable(self) -> Decimal:  # row16t (boxa 21): TVA aferentă bugetului
        return max(self.issued_total[1] - self.deductible, ZERO)


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def collect(db: Session, organization_id: uuid.UUID, year: int, month: int) -> Tva12:
    """Adună din registrul TVA facturile înregistrate ale lunii (cu `tax_period`) și calculează rândurile."""
    start, end = month_bounds(year, month)
    data = Tva12(year, month)
    rows = db.execute(
        select(VatInvoice, Counterparty.idno)
        .outerjoin(Counterparty, Counterparty.id == VatInvoice.counterparty_id)
        .where(VatInvoice.organization_id == organization_id, VatInvoice.status == "posted", vat.in_period(start, end))
        .order_by(VatInvoice.issue_date, VatInvoice.series, VatInvoice.number, VatInvoice.created_at)
    ).all()
    grouped: dict[tuple, Row] = {}
    skipped: dict[str, int] = {}
    rates: dict[str, list[Decimal]] = {}
    unknown_rates: set[Decimal] = set()
    no_tin = 0
    for inv, idno in rows:
        if inv.kind not in ("regular", "advance"):  # stingerea avansului și livrările neimpozabile: fără TVA în anexă
            skipped[f"{inv.direction}/{inv.kind}"] = skipped.get(f"{inv.direction}/{inv.kind}", 0) + 1
            continue
        amount = Decimal(inv.vat_amount)
        base = Decimal(inv.base) - (amount if inv.kind == "advance" else ZERO)  # la avans suma include TVA
        tin = (idno or "").strip()
        if not tin:
            if inv.direction == "issued":
                tin = ANONYMOUS_BUYER
            else:
                no_tin += 1
        key = (inv.direction, tin, inv.issue_date, inv.series or "", inv.number)
        row = grouped.setdefault(key, Row(tin, inv.issue_date, inv.series or "", inv.number))
        row.base += base
        row.vat += amount
        if inv.direction == "issued":
            code = RATE_ROWS.get(Decimal(inv.vat_rate).normalize() if inv.vat_rate is not None else ZERO)
            if code is None:
                unknown_rates.add(Decimal(inv.vat_rate))
            else:
                acc = rates.setdefault(f"row{code}t", [ZERO, ZERO])
                acc[0] += base
                acc[1] += amount
    order = lambda r: (r[1].issue_date, r[1].series, r[1].number)  # noqa: E731
    for (direction, *_), row in sorted(grouped.items(), key=order):
        (data.issued if direction == "issued" else data.received).append(row)
    data.rates = {k: (_money(v[0]), _money(v[1])) for k, v in rates.items()}
    for r in (*data.issued, *data.received):
        r.base, r.vat = _money(r.base), _money(r.vat)

    saved = db.scalar(select(VatSettlement).where(VatSettlement.organization_id == organization_id,
                      VatSettlement.year == year, VatSettlement.month == month))  # fmt: skip
    snapshot = saved.snapshot if saved else vat.prepare(db, organization_id, year, month)
    data.nondeductible = Decimal(snapshot.get("nondeductible", "0"))
    data.carry_in = Decimal(snapshot.get("carry_in", "0"))

    for kind, count in sorted(skipped.items()):
        data.warnings.append(f"{count} facturi „{kind}” nu au rând în anexe (fără TVA propriu): de verificat manual")
    if unknown_rates:
        rates_text = ", ".join(f"{r.normalize():f}%" for r in sorted(unknown_rates))
        data.warnings.append(f"Livrări cu cota {rates_text}: intră în total (boxa 12/13), dar nu au rând separat")
    if no_tin:
        data.warnings.append(f"{no_tin} facturi primite fără IDNO al furnizorului (tinFurniz rămâne gol)")
    if data.nondeductible:
        data.warnings.append(f"TVA nedeductibilă (proporția) {data.nondeductible}: scăzută din boxa 20")
    return data


def preview(data: Tva12) -> dict:
    """Rândurile declarației și sumele de control (anexele față de table1), pentru ecran."""
    ib, iv = data.issued_total
    rb, rv = data.received_total
    rows = [{"code": c, "label": ROW_LABELS[c], "base": str(b), "vat": str(v)} for c, (b, v) in sorted(data.rates.items())]
    rows.append({"code": "row9t", "label": ROW_LABELS["row9t"], "base": str(ib), "vat": str(iv)})
    rows.append({"code": "row11t", "label": ROW_LABELS["row11t"], "base": str(rb), "vat": str(rv)})
    rows.append({"code": "row14t", "label": ROW_LABELS["row14t"], "base": None, "vat": str(data.carry_in)})
    rows.append({"code": "row15t", "label": ROW_LABELS["row15t"], "base": None, "vat": str(data.deductible)})
    rows.append({"code": "row16t", "label": ROW_LABELS["row16t"], "base": None, "vat": str(data.payable)})
    rows.append({"code": "row18t", "label": ROW_LABELS["row18t"], "base": None, "vat": str(data.carry_out)})
    for r in rows:
        r["box_base"], r["box_vat"] = BOXES.get(r["code"], (None, None))
    checks = []

    def check(message: str, expected: Decimal, actual: Decimal) -> None:
        checks.append({"message": message, "ok": expected == actual, "expected": str(expected), "actual": str(actual)})

    rated_base = sum((b for b, _ in data.rates.values()), ZERO)
    rated_vat = sum((v for _, v in data.rates.values()), ZERO)
    if not any("cota" in w for w in data.warnings):
        check("Livrările pe cote (row2t + row4t) = totalul livrărilor (row9t), baza", ib, rated_base)
        check("Livrările pe cote (row2t + row4t) = totalul livrărilor (row9t), TVA", iv, rated_vat)
    check("TVA deductibilă totală = report + TVA dedusă − nedeductibilă (row15t)", data.deductible, data.carry_in + rv - data.nondeductible)
    check("TVA de reportat − TVA de plată = row15t − row9t", data.carry_out - data.payable, data.deductible - iv)
    return {
        "year": data.year, "month": data.month, "rows": rows, "checks": checks, "warnings": data.warnings,
        "received": [_row_json(r) for r in data.received], "issued": [_row_json(r) for r in data.issued],
        "balanced": all(c["ok"] for c in checks),
    }  # fmt: skip


def _row_json(r: Row) -> dict:
    return {"tin": r.tin, "date": r.issue_date.isoformat(), "series": r.series, "number": r.number,
            "base": str(r.base), "vat": str(r.vat)}  # fmt: skip


def _sub(parent: ET.Element, tag: str, text: object = None) -> ET.Element:
    el = ET.SubElement(parent, tag)
    if text not in (None, ""):
        el.text = str(text)
    return el


def _amount(value: Decimal | None) -> str:
    """Suma cu două zecimale; zero = câmp gol, ca în exemplul fiscului."""
    return "" if value is None or value == 0 else f"{value:.2f}"


def _ascii(text: str | None) -> str:
    """Diacriticele românești lipsesc din windows-1251: se scriu fără semn (ca „Chisinau” în exemplu)."""
    text = (text or "").replace("ș", "s").replace("ş", "s").replace("Ș", "S").replace("Ş", "S")
    text = text.replace("ț", "t").replace("ţ", "t").replace("Ț", "T").replace("Ţ", "T")
    return unicodedata.normalize("NFC", "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn"))


def build_xml(db: Session, org: Organization, data: Tva12) -> bytes:
    profile = db.get(OrganizationProfile, org.id)
    director, accountant = _ascii(org.director_name), _ascii(org.chief_accountant_name)
    root = ET.Element("dec", {"TypeName": "TVA12"})
    _sub(root, "fiscal", org.idno)
    _sub(root, "regnumber", org.vat_code)
    _sub(root, "name", _ascii(org.name))
    _sub(root, "adres", _ascii(profile.legal_address if profile else None))
    _sub(_sub(root, "peroidnalog"), "datefisc", f"L/{data.month:02d}/{data.year}")
    group3 = _sub(root, "group3t")
    _sub(group3, "classDohodT", CLASS_DOHOD)
    _sub(group3, "codParag", COD_PARAG)
    _sub(root, "liberIs", 0)

    ib, iv = data.issued_total
    rb, rv = data.received_total
    t1 = _sub(root, "table1")
    for code in ("2", "4"):
        b, v = data.rates.get(f"row{code}t", (ZERO, ZERO))
        row = _sub(t1, f"row{code}t")
        _sub(row, f"ndsSum{code}t", _amount(b))
        _sub(row, f"sum{code}t", _amount(v))
    _sub(_sub(t1, "row5t"), "ndsSum5t")
    _sub(_sub(t1, "row6t"), "ndsSum6t")
    row = _sub(t1, "row7t")
    _sub(row, "ndsSum7t")
    _sub(row, "sum7t")
    _sub(_sub(t1, "row8t"), "sum8t")
    row = _sub(t1, "row9t")
    _sub(row, "ndsSum9t", _amount(ib))
    _sub(row, "sum9t", _amount(iv))
    _sub(row, "ndsSum9t_v4")
    _sub(row, "sum9t")
    _sub(_sub(t1, "row10t"), "sum10t")
    row = _sub(t1, "row11t")
    _sub(row, "ndsSum11t", _amount(rb))
    _sub(row, "sum11t", _amount(rv))
    row = _sub(t1, "row12t")
    _sub(row, "ndsSum12t")
    _sub(row, "sum12t")
    _sub(_sub(t1, "row13t"), "sum13t")
    _sub(_sub(t1, "row14t"), "sum14t", _amount(data.carry_in))
    _sub(_sub(t1, "row15t"), "sum15t", _amount(data.deductible))
    _sub(_sub(t1, "row16t"), "summContr", _amount(data.payable))
    _sub(_sub(t1, "row17t"), "sum17t")
    _sub(_sub(t1, "row18t"), "sum18t", _amount(data.carry_out))
    _sub(_sub(t1, "row19t"), "sum19t")

    _sub(_sub(root, "group4"), "directorT", director)
    _sub(_sub(root, "group5"), "contabilT", accountant)
    for director_group, accountant_group in (("group6", "group7"), ("group8", "group9")):
        _sub(_sub(root, director_group), "director", director)
        _sub(_sub(root, accountant_group), "contabil", accountant)

    def annex(name: str, tin_tag: str, rows: list[Row]) -> None:
        table = _sub(root, name)
        for n, r in enumerate(rows, 1):
            el = ET.SubElement(table, "row", {"line": str(n)})
            _sub(el, "number", n)
            _sub(el, tin_tag, r.tin)
            _sub(el, "dataEliberarii", r.issue_date.strftime("%d.%m.%Y"))
            _sub(el, "seriaFact", r.series)
            _sub(el, "nrFact", r.number)
            _sub(el, "valFact", f"{r.base:.2f}")
            _sub(el, "sumTotFact", f"{r.vat:.2f}")
        total = _sub(table, "total")
        _sub(total, "totCol5", f"{sum((r.base for r in rows), ZERO):.2f}")
        _sub(total, "summContr", f"{sum((r.vat for r in rows), ZERO):.2f}")

    _sub(root, "NakladPrimit", len(data.received))
    annex("dinamicTable", "tinFurniz", data.received)
    _sub(root, "NakladEliberat", len(data.issued))
    annex("dinamicTable1", "tinCump", data.issued)
    return serialize(root)


def serialize(root: ET.Element) -> bytes:
    """windows-1251, CRLF, indentare cu tab, `<x/>` pentru elementele goale (ca exportul fiscului)."""
    ET.indent(root, space="\t")
    body = ET.tostring(root, encoding="unicode").replace(" />", "/>").replace("\n", "\r\n")
    return ('<?xml version="1.0" encoding="windows-1251"?>\r\n' + body).encode("windows-1251", errors="xmlcharrefreplace")


def file_name(year: int, month: int) -> str:
    return f"tva12_{year}-{month:02d}"
