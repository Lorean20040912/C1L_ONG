"""Facturi de test FICTIVE (furnizori cu IDNO 1099…, sume inventate) în mai multe machete moldovenești, ca PDF și ca
„poze” (rotite, în perspectivă, umbră, neclaritate, zgomot, JPEG), cu răspunsul corect alături (JSON).

Folosire:  python -m tools.facturi_test.generator --out /tmp/facturi --n 150 --seed 7
Nu reproduce formulare oficiale: machetele sunt simple, cu câmpurile uzuale ale unei facturi.
"""

import argparse
import io
import json
import math
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONTS = {
    "sans": ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    "serif": ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
    "lib": ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
}
for key, (reg, bold) in FONTS.items():
    pdfmetrics.registerFont(TTFont(key, reg))
    pdfmetrics.registerFont(TTFont(key + "-b", bold))

C = Decimal("0.01")

# denumire, u.m., preț minim, preț maxim (fără TVA), cota TVA, felul corect, (comerț?) — date inventate
CATALOG = {
    "office": [
        ("Hârtie A4 pentru imprimantă, 80 g/m², top 500 file", "top", 75, 95, 20, "material"),
        ("Cartuș toner HP 85A", "buc", 700, 1100, 20, "material"),
        ("Pixuri cu gel, set 10 buc", "set", 45, 90, 20, "material"),
        ("Dosare cu șină A4", "buc", 3, 8, 20, "material"),
        ("Biblioraft 75 mm", "buc", 30, 55, 20, "material"),
        ("Scaun ergonomic de birou", "buc", 1400, 3200, 20, "low_value_item"),
        ("Masă de birou 140×70", "buc", 1800, 4200, 20, "low_value_item"),
        ("Dulap pentru documente cu 2 uși", "buc", 2500, 5500, 20, "low_value_item"),
        ("Mouse optic fără fir Logitech", "buc", 180, 450, 20, "low_value_item"),
        ("Tastatură USB", "buc", 150, 400, 20, "low_value_item"),
        ("Monitor 24\" Dell P2422H", "buc", 2800, 4200, 20, "low_value_item"),
        ("Imprimantă multifuncțională Canon i-SENSYS MF453", "buc", 6500, 9800, 20, "low_value_item"),
        ("Laptop Lenovo ThinkPad E14 Gen 5", "buc", 12600, 19000, 20, "fixed_asset"),
        ("Server Dell PowerEdge T150", "buc", 28000, 45000, 20, "fixed_asset"),
        ("Copiator Kyocera TASKalfa 2554ci", "buc", 38000, 52000, 20, "fixed_asset"),
        ("Aparat de aer condiționat Gree 18000 BTU, cu montaj", "buc", 13500, 19000, 20, "fixed_asset"),
    ],
    "services": [
        ("Chiria oficiului, {luna}", "lună", 6000, 18000, 20, "service"),
        ("Servicii de internet 100 Mbps, {luna}", "lună", 200, 450, 20, "service"),
        ("Servicii de telefonie fixă, {luna}", "lună", 80, 300, 20, "service"),
        ("Energie electrică, {luna}", "kWh", 2.5, 3.6, 20, "service"),
        ("Servicii de pază, {luna}", "lună", 3000, 7000, 20, "service"),
        ("Servicii de curățenie a oficiului", "serv.", 1500, 3500, 20, "service"),
        ("Servicii de transport marfă Chișinău–Bălți", "cursă", 1200, 2600, 20, "service"),
        ("Reparația imprimantei (înlocuirea cuptorului)", "serv.", 450, 1200, 20, "service"),
        ("Deservirea tehnică a autoturismului", "serv.", 800, 2500, 20, "service"),
        ("Servicii de consultanță juridică", "ore", 400, 900, 20, "service"),
        ("Abonament program de contabilitate, {luna}", "lună", 350, 900, 20, "service"),
        ("Evacuarea deșeurilor menajere, {luna}", "lună", 150, 500, 20, "service"),
    ],
    "fuel": [
        ("Motorină Euro 5", "l", 19.5, 23.5, 20, "material"),
        ("Benzină A-95", "l", 21.0, 25.0, 20, "material"),
        ("Ulei de motor 5W-40, 4 l", "buc", 450, 750, 20, "material"),
        ("Filtru de ulei", "buc", 120, 260, 20, "material"),
        ("Anvelopă de iarnă 205/55 R16", "buc", 1200, 2100, 20, "material"),
        ("Lichid de parbriz -20°C, 5 l", "buc", 60, 120, 20, "material"),
    ],
    "building": [
        ("Ciment Portland M400, sac 40 kg", "sac", 85, 110, 20, "material"),
        ("Vopsea lavabilă albă, 10 l", "găl.", 420, 760, 20, "material"),
        ("Gips-carton 12,5 mm, 1200×2500", "foaie", 95, 140, 20, "material"),
        ("Șuruburi autofiletante 3,5×25, cutie 1000 buc", "cutie", 90, 160, 20, "material"),
        ("Cablu electric VVG 3×2,5", "m", 18, 32, 20, "material"),
        ("Bormașină Bosch GSB 13 RE", "buc", 1100, 1800, 20, "low_value_item"),
        ("Scară din aluminiu 3×7 trepte", "buc", 1600, 2900, 20, "low_value_item"),
        ("Generator electric Hyundai HHY 7020FE, 5,5 kW", "buc", 14500, 21000, 20, "fixed_asset"),
    ],
    "food": [  # pentru un magazin: mărfuri; cote reduse pentru unele alimente (date de test)
        ("Pâine albă feliată 500 g", "buc", 9, 14, 8, "goods"),
        ("Lapte 2,5% grăsime, 1 l", "buc", 15, 22, 8, "goods"),
        ("Brânză de vaci 5%, 400 g", "buc", 30, 48, 8, "goods"),
        ("Unt 72,5%, 200 g", "buc", 38, 55, 8, "goods"),
        ("Cafea boabe 1 kg", "buc", 220, 380, 20, "goods"),
        ("Ciocolată cu lapte 90 g", "buc", 14, 24, 20, "goods"),
        ("Apă minerală carbogazoasă 0,5 l", "buc", 5, 9, 20, "goods"),
        ("Suc de mere 1 l", "buc", 18, 30, 20, "goods"),
        ("Mazăre verde conservată 400 g (bax 12 buc)", "bax", 110, 160, 20, "goods"),
        ("Zahăr tos 1 kg", "kg", 14, 20, 20, "goods"),
        ("Ulei de floarea-soarelui 1 l", "buc", 28, 40, 20, "goods"),
        ("Biscuiți cu lapte 300 g", "buc", 16, 28, 20, "goods"),
    ],
    "ru": [
        ("Бумага офисная А4, 500 листов", "пачка", 75, 95, 20, "material"),
        ("Услуги по доставке груза", "усл.", 500, 1500, 20, "service"),
        ("Ремонт кондиционера", "усл.", 600, 1500, 20, "service"),
        ("Ноутбук HP 250 G9", "шт", 7500, 10500, 20, "low_value_item"),
        ("Стул офисный", "шт", 900, 1800, 20, "low_value_item"),
        ("Дизельное топливо", "л", 19.5, 23.5, 20, "material"),
    ],
}
CONTEXT = {"food": True}  # cumpărătorul e magazin (comerț) — mărfurile sunt corecte; altfel uz propriu

SUPPLIER_NAMES = [
    "„Birotica Plus” SRL", "„Tehno-Office Grup” SRL", "„Lumina Nord” SRL", "„Transcargo Rapid” SRL", "„Agro-Fresh Distribuție” SRL",
    "„Construct-Mag Centru” SRL", "„Petrol-Sud Comerț” SRL", "„Servicii Integrate Est” SRL", "„Pâinea Casei” SRL", "„Lapte Bun” SRL",
    "„ОфисТорг Сервис” SRL", "„Clima-Service Vest” SRL", "„Info-Net Telecom” SRL", "„Paza Sigur” SRL", "ÎI „Rusu Electric”",
]  # fmt: skip
STREETS = ["str. Ștefan cel Mare 120", "bd. Dacia 47/2", "str. Industrială 14", "str. Calea Ieșilor 8", "str. Mihai Viteazul 3",
           "str. Alba Iulia 75", "str. Uzinelor 21", "bd. Moscova 15/1"]  # fmt: skip
CITIES = ["mun. Chișinău", "mun. Bălți", "or. Orhei", "or. Ungheni", "or. Cahul", "or. Ialoveni"]
MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie",
          "noiembrie", "decembrie"]  # fmt: skip


def _control(digits12: str) -> str:
    """Cifra de control a IDNO (ponderi 7, 3, 1) — doar pentru coduri fictive 1099…"""
    weights = (7, 3, 1)
    s = sum(int(d) * weights[i % 3] for i, d in enumerate(digits12))
    return digits12 + str(s % 10)


def fake_idno(rnd: random.Random) -> str:
    return _control("1099" + "".join(str(rnd.randint(0, 9)) for _ in range(8)))


@dataclass
class Line:
    description: str
    unit: str
    quantity: Decimal
    unit_price: Decimal
    vat_rate: Decimal
    net: Decimal
    vat: Decimal
    gross: Decimal
    kind: str


@dataclass
class Invoice:
    key: str
    layout: str
    supplier_name: str
    supplier_idno: str
    supplier_vat: str | None
    series: str
    number: str
    doc_date: str
    currency: str
    buyer_trade: bool
    vat_payer: bool
    lines: list[Line] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((ln.gross for ln in self.lines), Decimal(0))

    @property
    def vat_total(self) -> Decimal:
        return sum((ln.vat for ln in self.lines), Decimal(0))

    def breakdown(self) -> dict[Decimal, tuple[Decimal, Decimal]]:
        out: dict[Decimal, list[Decimal]] = {}
        for ln in self.lines:
            b = out.setdefault(ln.vat_rate, [Decimal(0), Decimal(0)])
            b[0] += ln.net
            b[1] += ln.vat
        return {k: (v[0], v[1]) for k, v in sorted(out.items())}

    def truth(self) -> dict:
        d = asdict(self)
        d["total"], d["vat_total"] = str(self.total), str(self.vat_total)
        d["lines"] = [{k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(ln).items()} for ln in self.lines]
        return d


def money(v: Decimal, style: str) -> str:
    """1234.5 → „1 234,50” (stilul moldovenesc) sau „1234.50”."""
    q = v.quantize(C)
    if style == "dot":
        return f"{q:.2f}"
    whole, frac = f"{q:.2f}".split(".")
    sign = "-" if whole.startswith("-") else ""
    whole = whole.lstrip("-")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return sign + "\u00a0".join(groups) + "," + frac


def qty_str(q: Decimal) -> str:
    return f"{q.normalize():f}".replace(".", ",")


def make_invoice(rnd: random.Random, i: int) -> Invoice:
    cat = rnd.choice(list(CATALOG))
    pool = CATALOG[cat][:]
    if cat not in ("food", "ru") and rnd.random() < 0.35:  # facturi amestecate: birotică + servicii etc.
        pool += CATALOG[rnd.choice(["office", "services", "building", "fuel"])]
    layout = rnd.choice(["fiscala", "efactura", "simpla", "rusa", "lunga"] if cat != "ru" else ["rusa"])
    if cat == "ru":
        layout = "rusa"
    n_lines = rnd.randint(28, 42) if layout == "lunga" else rnd.choice([1, 1, 2, 3, 4, 5, 6, 8, 10, 12])
    vat_payer = layout != "simpla"
    d = date(2026, 1, 1) + timedelta(days=rnd.randint(0, 340))
    luna = f"{MONTHS[d.month - 1]} {d.year}"
    inv = Invoice(
        key=f"f{i:04d}", layout=layout, supplier_name=rnd.choice(SUPPLIER_NAMES), supplier_idno=fake_idno(rnd),
        supplier_vat=(f"0{rnd.randint(100000, 999999)}" if vat_payer else None), series=rnd.choice(["EAA", "EAB", "AA", "AB", "ACC"]),
        number=str(rnd.randint(1000000, 9999999)) if layout != "simpla" else str(rnd.randint(1, 999)).zfill(6),
        doc_date=d.isoformat(), currency="MDL", buyer_trade=CONTEXT.get(cat, False), vat_payer=vat_payer,
    )  # fmt: skip
    used = set()
    for _ in range(n_lines):
        name, unit, lo, hi, rate, kind = rnd.choice(pool)
        if name in used and len(used) < len(pool):
            continue
        used.add(name)
        name = name.replace("{luna}", luna)
        price = Decimal(str(round(rnd.uniform(lo, hi), 2)))
        if unit in ("l", "kWh", "m", "л"):
            q = Decimal(rnd.randint(20, 900))
        elif kind == "goods":
            q = Decimal(rnd.randint(5, 240))
        elif kind == "fixed_asset":
            q = Decimal(rnd.choice([1, 1, 1, 2]))
        elif kind == "service":
            q = Decimal(1) if unit in ("lună", "serv.") else Decimal(rnd.randint(1, 12))
        else:
            q = Decimal(rnd.randint(1, 20))
        rate = Decimal(rate if vat_payer else 0)
        net = (q * price).quantize(C, ROUND_HALF_UP)
        vat = (net * rate / 100).quantize(C, ROUND_HALF_UP)
        inv.lines.append(Line(name, unit, q, price, rate, net, vat, net + vat, kind))
    return inv


# ───────────────────────── desenarea PDF ─────────────────────────


def draw_pdf(inv: Invoice, rnd: random.Random) -> bytes:
    buf = io.BytesIO()
    font = rnd.choice(list(FONTS))
    style = "dot" if rnd.random() < 0.25 else "md"
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    ru = inv.layout == "rusa"
    T = {
        "title": "СЧЕТ-ФАКТУРА" if ru else ("FACTURĂ" if inv.layout == "simpla" else "FACTURA FISCALĂ"),
        "seller": "Поставщик" if ru else rnd.choice(["Furnizor", "Vânzător", "Furnizorul"]),
        "buyer": "Покупатель" if ru else rnd.choice(["Cumpărător", "Beneficiar", "Cumpărătorul"]),
        "idno": "IDNO / фиск. код" if ru else rnd.choice(["IDNO", "Cod fiscal", "IDNO/Cod fiscal"]),
        "vat": "Код НДС" if ru else "Cod TVA",
    }
    def text(x, y, s, size=9, bold=False):
        c.setFont(font + ("-b" if bold else ""), size)
        c.drawString(x, y, s)

    def rtext(x, y, s, size=8, bold=False):
        c.setFont(font + ("-b" if bold else ""), size)
        c.drawRightString(x, y, s)

    def header(y):
        if inv.layout == "simpla":
            text(20 * mm, y, f"{T['title']} nr. {inv.number}", 15, True)
        else:
            ser = f"Серия {inv.series} № {inv.number}" if ru else f"Seria {inv.series} nr. {inv.number}"
            text(20 * mm, y, T["title"], 15, True)
            text(20 * mm, y - 7 * mm, ser, 11, True)
        dd = date.fromisoformat(inv.doc_date)
        dtxt = rnd.choice([dd.strftime("%d.%m.%Y"), f"{dd.day} {MONTHS[dd.month - 1]} {dd.year}", dd.strftime("%d/%m/%Y")])
        rtext(W - 20 * mm, y, ("Дата: " if ru else "Data: ") + (dd.strftime("%d.%m.%Y") if ru else dtxt), 10)
        y -= 16 * mm
        # furnizorul și cumpărătorul (cumpărătorul are și el IDNO — capcană pentru citire)
        buyer = ("„Magazinul Central” SRL" if inv.buyer_trade else "„Beneficiar Demo” SRL", _control("109900000555"))
        boxes = [(20 * mm, T["seller"], inv.supplier_name, inv.supplier_idno, inv.supplier_vat),
                 (110 * mm, T["buyer"], buyer[0], buyer[1], None)]  # fmt: skip
        if rnd.random() < 0.3:
            boxes.reverse()
            boxes[0], boxes[1] = (20 * mm, *boxes[0][1:]), (110 * mm, *boxes[1][1:])
        for x, label, name, idno, vat in boxes:
            text(x, y, label + ":", 8, True)
            text(x, y - 5 * mm, name, 9, True)
            text(x, y - 10 * mm, f"{T['idno']}: {idno}", 8)
            if vat:
                text(x, y - 14 * mm, f"{T['vat']}: {vat}", 8)
            text(x, y - 18 * mm, f"{rnd.choice(CITIES)}, {rnd.choice(STREETS)}", 7)
            if label == T["seller"]:
                text(x, y - 22 * mm, f"IBAN: MD{rnd.randint(10, 99)}AG0000000225{rnd.randint(10000000, 99999999)}", 7)
        return y - 30 * mm

    if inv.layout == "simpla":
        cols = [("Nr.", 10), ("Denumirea", 95), ("U.M.", 15), ("Cant.", 15), ("Preț", 20), ("Suma", 25)]
    elif ru:
        cols = [("№", 8), ("Наименование", 62), ("Ед.", 12), ("Кол-во", 15), ("Цена без НДС", 20), ("Сумма без НДС", 22),
                ("НДС %", 11), ("Сумма НДС", 18), ("Всего", 22)]  # fmt: skip
    elif inv.layout == "efactura":
        cols = [("Nr", 7), ("Denumirea mărfurilor / serviciilor", 60), ("UM", 11), ("Cantitate", 15), ("Preț unitar", 19),
                ("Valoare fără TVA", 22), ("TVA %", 11), ("Suma TVA", 18), ("Valoare cu TVA", 22)]  # fmt: skip
    else:
        cols = [("Nr.", 7), ("Denumirea", 58), ("U.M.", 11), ("Cantitatea", 16), ("Prețul fără TVA", 20), ("Valoarea fără TVA", 22),
                ("Cota TVA", 12), ("Suma TVA", 18), ("Valoarea cu TVA", 22)]  # fmt: skip
    scale = (W - 40 * mm) / (sum(w for _, w in cols) * mm)
    xs = [20 * mm]
    for _, w in cols:
        xs.append(xs[-1] + w * mm * scale)

    def table_header(y):
        c.setLineWidth(0.6)
        c.line(xs[0], y + 4 * mm, xs[-1], y + 4 * mm)
        for (name, _), x0, x1 in zip(cols, xs, xs[1:], strict=False):
            c.setFont(font + "-b", 6.5)
            words = name.split(" ")
            if len(name) > 12 and len(words) > 1:
                half = len(words) // 2
                c.drawCentredString((x0 + x1) / 2, y + 0.8 * mm, " ".join(words[:half]))
                c.drawCentredString((x0 + x1) / 2, y - 2 * mm, " ".join(words[half:]))
            else:
                c.drawCentredString((x0 + x1) / 2, y - 0.5 * mm, name)
        c.line(xs[0], y - 4 * mm, xs[-1], y - 4 * mm)
        return y - 9 * mm

    y = header(H - 22 * mm)
    y = table_header(y)
    for n, ln in enumerate(inv.lines, 1):
        if y < 45 * mm:
            c.setFont(font, 7)
            c.drawCentredString(W / 2, 12 * mm, f"Pagina {c.getPageNumber()} — continuare pe pagina următoare")
            c.showPage()
            y = table_header(H - 25 * mm)
        desc = ln.description
        cells = [str(n), desc, ln.unit, qty_str(ln.quantity), money(ln.unit_price, style)]
        if inv.layout == "simpla":
            cells += [money(ln.gross, style)]
        else:
            cells += [money(ln.net, style), f"{ln.vat_rate.normalize():f}%" if rnd.random() < 0.5 else f"{ln.vat_rate.normalize():f}",
                      money(ln.vat, style), money(ln.gross, style)]  # fmt: skip
        for k, (val, x0, x1) in enumerate(zip(cells, xs, xs[1:], strict=False)):
            c.setFont(font, 7)
            if k == 1:
                maxw = x1 - x0 - 2
                s = val
                while pdfmetrics.stringWidth(s, font, 7) > maxw and len(s) > 5:
                    s = s[:-1]
                if s != val:  # denumirea lungă pe două rânduri
                    rest = val[len(s):].strip()
                    c.drawString(x0 + 1, y + 1.6 * mm, s)
                    c.drawString(x0 + 1, y - 1.4 * mm, rest[:60])
                else:
                    c.drawString(x0 + 1, y, s)
            elif k in (0, 2):
                c.drawCentredString((x0 + x1) / 2, y, val)
            else:
                c.drawRightString(x1 - 1, y, val)
        c.setLineWidth(0.2)
        c.line(xs[0], y - 3.2 * mm, xs[-1], y - 3.2 * mm)
        y -= 7.5 * mm
    # totaluri
    y -= 4 * mm
    if y < 50 * mm:
        c.showPage()
        y = H - 30 * mm
    if inv.layout == "simpla":
        rtext(xs[-1], y, f"Total de plată: {money(inv.total, style)} lei", 10, True)
        text(20 * mm, y - 8 * mm, "Furnizorul nu este înregistrat ca plătitor de TVA.", 7)
    else:
        lab = ("Итого без НДС", "НДС", "Всего к оплате") if ru else ("Total fără TVA", "Total TVA", "Total de plată")
        net_total = sum((ln.net for ln in inv.lines), Decimal(0))
        rtext(xs[-1], y, f"{lab[0]}: {money(net_total, style)}", 9)
        rtext(xs[-1], y - 5 * mm, f"{lab[1]}: {money(inv.vat_total, style)}", 9)
        rtext(xs[-1], y - 11 * mm, f"{lab[2]}: {money(inv.total, style)} {'MDL' if rnd.random() < 0.5 else 'lei'}", 11, True)
        if len(inv.breakdown()) > 1 or rnd.random() < 0.4:
            yy = y
            for rate, (b, v) in inv.breakdown().items():
                text(20 * mm, yy, (f"НДС {rate.normalize():f}%: база {money(b, style)}, НДС {money(v, style)}" if ru else
                                   f"TVA {rate.normalize():f}%: baza {money(b, style)}, TVA {money(v, style)}"), 8)  # fmt: skip
                yy -= 5 * mm
    yb = y - 30 * mm
    text(20 * mm, yb, ("Отпустил" if ru else "A eliberat") + " ____________", 8)
    text(110 * mm, yb, ("Получил" if ru else "A primit") + " ____________", 8)
    c.save()
    return buf.getvalue()


# ───────────────────────── „poza” ─────────────────────────


def photo(pdf: bytes, rnd: random.Random, quality: str) -> bytes:
    """Prima pagină ca fotografie de telefon: rotire, perspectivă, umbră, neclaritate, zgomot, JPEG."""
    import numpy as np
    import pypdfium2 as pdfium
    from PIL import Image, ImageEnhance, ImageFilter

    page = pdfium.PdfDocument(pdf)[0]
    img = page.render(scale=rnd.uniform(1.6, 2.4)).to_pil().convert("RGB")
    w, h = img.size
    hard = quality == "hard"
    # fundalul mesei și foaia ușor în perspectivă
    pad = int(w * 0.08)
    bg = Image.new("RGB", (w + 2 * pad, h + 2 * pad), tuple(rnd.randint(60, 140) for _ in range(3)))
    bg.paste(img, (pad, pad))
    img = bg
    W, H = img.size
    j = (0.035 if hard else 0.015) * W
    quad = [(rnd.uniform(0, j), rnd.uniform(0, j)), (rnd.uniform(0, j), H - rnd.uniform(0, j)),
            (W - rnd.uniform(0, j), H - rnd.uniform(0, j)), (W - rnd.uniform(0, j), rnd.uniform(0, j))]  # fmt: skip
    img = img.transform((W, H), Image.QUAD, [c for p in quad for c in p], resample=Image.BICUBIC)
    img = img.rotate(rnd.uniform(-4, 4) if hard else rnd.uniform(-1.5, 1.5), resample=Image.BICUBIC, expand=False,
                     fillcolor=(90, 90, 90))  # fmt: skip
    # umbră / lumină neuniformă
    a = np.asarray(img).astype(np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    ang = rnd.uniform(0, 2 * math.pi)
    grad = (np.cos(ang) * xx / W + np.sin(ang) * yy / H)
    grad = (grad - grad.min()) / (np.ptp(grad) or 1)
    a *= (1 - (0.35 if hard else 0.18) * grad)[..., None]
    a += np.random.default_rng(rnd.randint(0, 10**6)).normal(0, 9 if hard else 4, a.shape)
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    img = img.filter(ImageFilter.GaussianBlur(rnd.uniform(0.6, 1.3) if hard else rnd.uniform(0.2, 0.6)))
    img = ImageEnhance.Contrast(img).enhance(rnd.uniform(0.8, 1.1))
    if hard:
        img = img.resize((int(W * 0.7), int(H * 0.7)))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=rnd.randint(45, 65) if hard else rnd.randint(70, 88))
    return out.getvalue()


def generate(out: Path, n: int, seed: int) -> list[dict]:
    rnd = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    index = []
    for i in range(n):
        inv = make_invoice(rnd, i)
        pdf = draw_pdf(inv, rnd)
        kind = rnd.choice(["pdf", "pdf", "photo", "photo", "photo_hard"])
        if inv.layout == "lunga":
            kind = "pdf"  # mai multe pagini: PDF-ul întreg
        if kind == "pdf":
            path = out / f"{inv.key}.pdf"
            path.write_bytes(pdf)
            mime = "application/pdf"
        else:
            path = out / f"{inv.key}.jpg"
            path.write_bytes(photo(pdf, rnd, "hard" if kind == "photo_hard" else "easy"))
            mime = "image/jpeg"
        truth = inv.truth() | {"file": path.name, "mime": mime, "variant": kind}
        (out / f"{inv.key}.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1))
        index.append(truth)
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False))
    return index


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/facturi")
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    idx = generate(Path(a.out), a.n, a.seed)
    print(len(idx), "facturi în", a.out)
