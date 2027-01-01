"""RSF2 — situațiile financiare anuale ale asociației obștești (XML, formatul docs/exemple-fisc/rsf2.xml).

Valorile se iau din contabilitate: bilanțul din soldurile conturilor (`account_turnovers`) la 1 ianuarie și
31 decembrie, rezultatul financiar din înregistrările veniturilor (6) și cheltuielilor (7) ale anului, fără
înregistrările de închidere (33x). Sumele sunt în lei întregi (rotunjire comercială).

Elementele XML au numele formularului: `table1` = Anexa 3 (modificările surselor de finanțare; coloanele
c4 sold la început, c5 majorări, c6 diminuări, c7 sold la sfârșit), `table2` = Anexa 1 (bilanț; c4 = 01.01,
c5 = 31.12), `table3` = Anexa 2 (venituri și cheltuieli; c3 = anul precedent, c4 = anul raportat).
Numărul rândurilor și valorile au fost confirmate cu o declarație reală depusă pentru 2025; corespondența
cont → rând de mai jos este o ipoteză de lucru acolo unde declarația nu are sume (vezi DEZVOLTARE.md).

Două variante de completare (`variant`):
  `corrected` (implicită) — reproduce declarația corectată 2025 (docs/exemple-fisc/rsf2_2025_corectat_anonim.xml, cifrele
      verificate din balanța 2025): Anexa 3 are doar fondurile (r150 ← 341.2, r160 ← alte 341.x, fără 33x și rezultat),
      adică mijloacele cu destinație specială (537, 425) NU se mai trec în r030 / r110 — ele rămân în bilanț (r310 / r270);
      Anexa 2 rămâne necompletată (zero), iar excedentul anului apare doar în bilanț (r210);
  `classic` — completarea inițială (declarația înainte de corectare): granturile în r030, taxele de aderare în r110,
      excedentul anului în r160 și Anexa 2 completată din veniturile 6 și cheltuielile 7.
Cele două diferențe (Anexa 3 fără 537/425, Anexa 2 goală) sunt deduse din comparația celor două declarații pe aceeași
balanță, nu dintr-o regulă scrisă: de confirmat de contabilul-șef (docs/PUNCTE-DESCHISE.md).
Totalurile bilanțului se calculează din sumele nerotunjite și se rotunjesc o singură dată (452 949,35 → 452 949, nu
suma rândurilor rotunjite 452 950), altfel activul și pasivul nu mai coincid cu declarația.

  table1 (Anexa 3; soldul = creditul conturilor, majorări = rulaj creditor, diminuări = rulaj debitor)
    r030 Granturi ← 537 și 425 cu proiect; r060 = r010..r050;
    r110 Taxe de aderare și cotizații ← 425 fără proiect; r130 = r070..r120;
    r150 Fond de active imobilizate ← 341.2; r160 Fond de autofinanțare ← 341.1/341.3/341.4, 33x și rezultatul
    anului (excedentul anului majorează fondul înainte de închidere); r180 = r140..r170;
    r200 = r060 + r130 + r180. Celelalte rânduri rămân 0.
  table2 (Anexa 1, bilanț)
    r010 ← 11x net, r020 ← 12x net, r030 ← alte conturi din clasa 1, r100 = r010..r090;
    r110 ← 22x fără 225/226 (creanțe comerciale, avansuri acordate), r130 ← 226 (personal),
    r140 ← 225 și 23x (r141 = 234.4, creanțe privind mijloacele cu destinație specială), r150 ← 24x (numerar),
    r160 ← 21x și alte active circulante (25x..29x), r180 = r110..r170, r190 = r100 + r180;
    r200 ← 33x de la 1 ianuarie (rezultat reportat), r210 = rezultatul anului (= table3 r110),
    r220 ← restul clasei 3 (34x etc.), r260 = r200 + r210 + r220;
    r270 ← 425, r290 ← alte conturi 4xx, r300 = r270..r290;
    r310 ← 537 (mijloace cu destinație specială nefolosite), r320 ← 535, r330 ← 521..523, r340 ← 531,
    r350 ← 532/533, r360 ← 534, r370 ← 51x, r380 ← restul clasei 5, r390 = r310..r380,
    r400 = r260 + r300 + r390.
  table3 (Anexa 2; c3 = anul precedent, c4 = anul raportat)
    r010 ← venituri 616, r020 ← cheltuieli 716, r030 = r010 − r020, r040 ← alte venituri (restul clasei 6),
    r050 ← alte cheltuieli (restul clasei 7), r060 = r030 + r040 − r050, r070..r100 = 0 (impozit etc.),
    r110 = r060 − r070 − … − r100.
"""

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree as ET

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.catalogs.models import Account
from app.core import fisc_xml as fx
from app.posting.models import AccountTurnover, EntryLine
from app.regulated.sources import _class_filter, _lines

CORRECTED, CLASSIC = "corrected", "classic"
VARIANTS = (CORRECTED, CLASSIC)
from app.workspaces.models import Organization

T1_ROWS = [f"{n:03d}" for n in range(10, 210, 10)]  # r010..r200 (Anexa 3)
T2_ROWS = [f"{n:03d}" for n in range(10, 410, 10)]  # r010..r400 (+ r141)
T3_ROWS = [f"{n:03d}" for n in range(10, 120, 10)]  # r010..r110


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _balances(db: Session, organization_id, before: date | None, until: date | None) -> dict[str, Decimal]:
    """Soldul (debit − credit) pe cod de cont, din rulajele lunare: înainte de `before` sau până la `until`."""
    query = (
        select(Account.code, AccountTurnover.debit, AccountTurnover.credit)
        .join(Account, Account.id == AccountTurnover.account_id)
        .where(AccountTurnover.organization_id == organization_id)
    )
    if before is not None:
        query = query.where(AccountTurnover.period < before)
    if until is not None:
        query = query.where(AccountTurnover.period <= until)
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for code, debit, credit in db.execute(query).all():
        totals[code] += debit - credit
    return totals


def _sum(bal: dict[str, Decimal], *prefixes: str, exclude: tuple[str, ...] = ()) -> Decimal:
    return sum(
        (v for k, v in bal.items() if k.startswith(prefixes) and not k.startswith(exclude)), Decimal(0)
    )


def _balance_sheet(bal: dict[str, Decimal], opening_equity: Decimal | None, result: Decimal | None) -> dict[str, int]:
    """Rândurile bilanțului la o dată (`bal` = solduri); `result` (nerotunjit) doar la sfârșitul anului.

    Totalurile se calculează din sumele nerotunjite și se rotunjesc o singură dată."""
    d: dict[str, Decimal] = {}
    d["010"] = _sum(bal, "11")
    d["020"] = _sum(bal, "12")
    d["030"] = _sum(bal, "1", exclude=("11", "12"))
    d["100"] = d["010"] + d["020"] + d["030"]
    d["110"] = _sum(bal, "22", exclude=("225", "226"))
    d["130"] = _sum(bal, "226")
    d["140"] = _sum(bal, "225", "23")
    d["141"] = _sum(bal, "234.4")
    d["150"] = _sum(bal, "24")
    d["160"] = _sum(bal, "21", "25", "26", "27", "28", "29")
    d["180"] = d["110"] + d["130"] + d["140"] + d["150"] + d["160"]
    d["190"] = d["100"] + d["180"]
    d["220"] = -_sum(bal, "3", exclude=("33",))
    d["200"] = -opening_equity if opening_equity is not None else Decimal(0)
    d["210"] = result or Decimal(0)
    d["260"] = d["200"] + d["210"] + d["220"]
    d["270"] = -_sum(bal, "425")
    d["290"] = -_sum(bal, "4", exclude=("425",))
    d["300"] = d["270"] + d["290"]
    d["310"] = -_sum(bal, "537")
    d["320"] = -_sum(bal, "535")
    d["330"] = -_sum(bal, "521", "522", "523")
    d["340"] = -_sum(bal, "531")
    d["350"] = -_sum(bal, "532", "533")
    d["360"] = -_sum(bal, "534")
    d["370"] = -_sum(bal, "51")
    d["380"] = -_sum(bal, "5", exclude=("51", "521", "522", "523", "531", "532", "533", "534", "535", "537"))
    d["390"] = sum((d[k] for k in ("310", "320", "330", "340", "350", "360", "370", "380")), Decimal(0))
    d["400"] = d["260"] + d["300"] + d["390"]
    return {k: _round(v) for k, v in d.items()}


def _result(db: Session, organization_id, year: int) -> tuple[dict[str, int], Decimal]:
    """Rezultatul financiar al anului: rândurile table3 pentru `year` și excedentul nerotunjit (pentru bilanț).

    Înregistrările de închidere (33x, 351) nu se numără."""
    special_income = other_income = special_expense = other_expense = Decimal(0)
    for line in _lines(db, organization_id, date(year, 1, 1), date(year, 12, 31), _class_filter(("6", "7"), ("6", "7"))):
        for account, amount in line.incomes():
            if account.startswith("616"):
                special_income += amount
            else:
                other_income += amount
        for account, amount in line.expenses():
            if account.startswith("716"):
                special_expense += amount
            else:
                other_expense += amount
    raw = {"010": special_income, "020": special_expense, "030": special_income - special_expense,
           "040": other_income, "050": other_expense}  # fmt: skip
    raw["060"] = raw["030"] + raw["040"] - raw["050"]
    r = {k: _round(v) for k, v in raw.items()}
    for code in ("070", "080", "090", "100"):
        r[code] = 0
    r["110"] = r["060"]
    return r, raw["060"]


def _fund_row(code: str, has_grant: bool, variant: str = CORRECTED) -> str | None:
    """Rândul Anexei 3 al unui cont de finanțare/fond (None = nu face parte din Anexa 3).

    Varianta corectată păstrează doar fondurile (341.2); 537 / 425 rămân în bilanț (r310 / r270)."""
    if code.startswith("341.2"):
        return "150"
    if variant == CORRECTED:
        return None
    if code.startswith("537") or (code.startswith("425") and has_grant):
        return "030"
    if code.startswith("425"):
        return "110"
    return None


def _equity_group(code: str, variant: str = CORRECTED) -> bool:
    """Conturile fondului de autofinanțare: alte fonduri (341.x); în varianta clasică și rezultatul reportat (33x)
    și veniturile / cheltuielile anului (excedentul majorează fondul înainte de închidere)."""
    if code.startswith("341"):
        return not code.startswith("341.2")
    return variant == CLASSIC and code.startswith(("33", "6", "7"))


def _sources_of_financing(db: Session, organization_id, year: int, variant: str = CORRECTED) -> dict[str, tuple[int, int, int, int]]:
    """Anexa 3: rând → (sold început, majorări, diminuări, sold sfârșit), din înregistrările contabile."""
    start, end = date(year, 1, 1), date(year, 12, 31)
    debit, credit = aliased(Account), aliased(Account)
    query = (
        select(EntryLine.entry_date, EntryLine.amount, EntryLine.grant_id, debit.code, credit.code)
        .join(debit, debit.id == EntryLine.debit_account_id)
        .join(credit, credit.id == EntryLine.credit_account_id)
        .where(EntryLine.organization_id == organization_id, EntryLine.entry_date <= end)
    )
    opening: dict[str, Decimal] = defaultdict(Decimal)
    increase: dict[str, Decimal] = defaultdict(Decimal)
    decrease: dict[str, Decimal] = defaultdict(Decimal)
    equity_open = equity_end = Decimal(0)
    for entry_date, amount, grant_id, debit_code, credit_code in db.execute(query).all():
        same_row = (r := _fund_row(debit_code, grant_id is not None, variant)) is not None and r == _fund_row(credit_code, grant_id is not None, variant)
        for code, sign in ((credit_code, 1), (debit_code, -1)):
            # trecerea între subconturile aceluiași rând (ex. 537.3 → 537.1) nu majorează / diminuează sursa
            if not same_row and (row := _fund_row(code, grant_id is not None, variant)) is not None:
                if entry_date < start:
                    opening[row] += sign * amount
                elif sign > 0:
                    increase[row] += amount
                else:
                    decrease[row] += amount
            if _equity_group(code, variant):
                equity_end += sign * amount
                if entry_date < start:
                    equity_open += sign * amount
    rows: dict[str, tuple[int, int, int, int]] = {}
    for row in ("030", "110", "150"):
        o, i, d = _round(opening[row]), _round(increase[row]), _round(decrease[row])
        rows[row] = (o, i, d, o + i - d)
    # fondul de autofinanțare: soldul crește cu excedentul anului chiar înainte de închiderea lui în 33x
    o, e = _round(equity_open), _round(equity_end)
    change = e - o
    rows["160"] = (o, max(change, 0), max(-change, 0), e)
    return rows


def _prior_year_corrections(db: Session, organization_id, start: date, end: date) -> Decimal:
    """Corecțiile anilor precedenți înregistrate în an (Dt/Kt 332 cu un cont din afara 33x, 6, 7): intră în r200 la sfârșit.
    Închiderea rezultatului (333/336 → 332) și rândurile 6/7 nu se numără — ele sunt deja în r210."""
    debit, credit = aliased(Account), aliased(Account)
    rows = db.execute(
        select(EntryLine.amount, debit.code, credit.code)
        .join(debit, debit.id == EntryLine.debit_account_id)
        .join(credit, credit.id == EntryLine.credit_account_id)
        .where(EntryLine.organization_id == organization_id, EntryLine.entry_date.between(start, end))
        .where((debit.code.startswith("332")) | (credit.code.startswith("332")))
    ).all()
    total = Decimal(0)
    for amount, d, c in rows:
        other = c if d.startswith("332") else d
        if other.startswith(("33", "6", "7")):
            continue
        total += amount if d.startswith("332") else -amount  # sold debitor (ca în `_balances`)
    return total


def compute(db: Session, org: Organization, year: int, variant: str = CORRECTED) -> dict:
    if variant not in VARIANTS:
        raise ValueError(f"Varianta RSF2 necunoscută: {variant}")
    start, end = date(year, 1, 1), date(year, 12, 31)
    opening = _balances(db, org.id, start, None)
    closing = _balances(db, org.id, None, end)
    result, result_raw = _result(db, org.id, year)
    previous, _ = _result(db, org.id, year - 1)
    table1: dict[str, tuple[int, int, int, int]] = {code: (0, 0, 0, 0) for code in T1_ROWS}
    table1.update(_sources_of_financing(db, org.id, year, variant))
    groups = {"060": ("010", "020", "030", "040", "050"), "130": ("070", "080", "090", "100", "110", "120"),
              "180": ("140", "150", "160", "170")}  # fmt: skip
    for total, members in groups.items():
        table1[total] = tuple(sum(table1[m][i] for m in members) for i in range(4))  # type: ignore[assignment]
    table1["200"] = tuple(sum(table1[k][i] for k in ("060", "130", "180")) for i in range(4))  # type: ignore[assignment]

    equity_start = _sum(opening, "33")
    equity_closing = equity_start + _prior_year_corrections(db, org.id, start, end)
    blank = dict.fromkeys(T3_ROWS, 0)
    return {
        "variant": variant,
        "table1": table1,
        "opening": _balance_sheet(opening, equity_start, None),
        "closing": _balance_sheet(closing, equity_closing, result_raw),
        # Anexa 2: în varianta corectată rămâne necompletată; excedentul anului (r210 din bilanț) se calculează oricum
        "result": result if variant == CLASSIC else blank,
        "previous": previous if variant == CLASSIC else blank,
        "year_result": result["110"],
    }


LABELS = {
    "table1": {"030": "Granturi", "060": "Total mijloace cu destinație specială", "110": "Taxe de aderare și cotizații",
               "130": "Total", "150": "Fond de active imobilizate", "160": "Fond de autofinanțare",
               "180": "Total fonduri", "200": "Total surse de finanțare"},
    "table2": {"010": "Imobilizări necorporale", "020": "Imobilizări corporale", "030": "Alte active imobilizate",
               "100": "Total active imobilizate", "110": "Creanțe comerciale și avansuri acordate",
               "130": "Creanțe ale personalului", "140": "Alte creanțe curente",
               "141": "din care: creanțe privind mijloacele cu destinație specială", "150": "Numerar",
               "160": "Alte active circulante", "180": "Total active circulante", "190": "Total active",
               "200": "Corecții ale rezultatelor anilor precedenți", "210": "Excedent net al perioadei",
               "220": "Alte elemente de capital", "260": "Total capital propriu",
               "270": "Finanțări cu destinație specială pe termen lung", "290": "Alte datorii pe termen lung",
               "300": "Total datorii pe termen lung",
               "310": "Finanțări și încasări cu destinație specială curente", "320": "Venituri anticipate curente",
               "330": "Datorii comerciale și avansuri primite", "340": "Datorii față de personal",
               "350": "Datorii privind asigurările sociale și medicale", "360": "Datorii față de buget",
               "370": "Credite curente", "380": "Alte datorii curente", "390": "Total datorii curente",
               "400": "Total pasive"},
    "table3": {"010": "Venituri aferente mijloacelor cu destinație specială", "020": "Cheltuieli aferente",
               "030": "Excedent aferent mijloacelor cu destinație specială", "040": "Alte venituri",
               "050": "Alte cheltuieli", "060": "Rezultat înainte de impozitare", "110": "Excedent net al perioadei"},
}  # fmt: skip


def preview(data: dict) -> dict:
    """Rândurile cu valori diferite de 0, pe anexe, și sumele de control (suma rândurilor = total)."""
    t1 = data["table1"]
    sections = []
    rows1 = [{"code": c, "label": LABELS["table1"].get(c, ""), "values": list(v)} for c, v in t1.items() if any(v)]
    sections.append({"id": "table1", "title": "Anexa 3 — modificările surselor de finanțare",
                     "columns": ["Sold la început", "Majorări", "Diminuări", "Sold la sfârșit"], "rows": rows1})
    rows2 = [
        {"code": c, "label": LABELS["table2"].get(c, ""), "values": [data["opening"].get(c, 0), data["closing"].get(c, 0)]}
        for c in T2_ROWS + ["141"] if data["opening"].get(c, 0) or data["closing"].get(c, 0)
    ]
    rows2.sort(key=lambda r: r["code"])
    sections.append({"id": "table2", "title": "Anexa 1 — bilanț", "columns": ["La 1 ianuarie", "La 31 decembrie"], "rows": rows2})
    rows3 = [
        {"code": c, "label": LABELS["table3"].get(c, ""), "values": [data["previous"].get(c, 0), data["result"].get(c, 0)]}
        for c in T3_ROWS if data["previous"].get(c, 0) or data["result"].get(c, 0)
    ]
    sections.append({"id": "table3", "title": "Anexa 2 — venituri și cheltuieli",
                     "columns": ["Anul precedent", "Anul raportat"], "rows": rows3})  # fmt: skip

    checks: list[dict] = []

    def check(message: str, expected: int, actual: int, severity: str = "error", tolerance: int = 0) -> None:
        """`tolerance`: totalul bilanțului se rotunjește din sume nerotunjite, deci poate diferi cu câte 1 leu
        pe fiecare rând rotunjit de suma rândurilor."""
        checks.append({"message": message, "ok": abs(expected - actual) <= tolerance, "severity": severity,
                       "expected": expected, "actual": actual})  # fmt: skip

    for col, name in ((0, "început"), (3, "sfârșit")):
        check(f"Anexa 3: suma rândurilor = total surse (sold la {name})", sum(t1[c][col] for c in ("010", "020", "030", "040", "050", "070", "080", "090", "100", "110", "120", "140", "150", "160", "170")), t1["200"][col])
    for code, row in t1.items():
        check(f"Anexa 3, rând {code}: sold început + majorări − diminuări = sold sfârșit", row[0] + row[1] - row[2], row[3])
    for side, label in (("opening", "la 1 ianuarie"), ("closing", "la 31 decembrie")):
        b = data[side]
        check(f"Bilanț {label}: suma activelor = total activ", b["100"] + b["110"] + b["130"] + b["140"] + b["150"] + b["160"], b["190"], tolerance=6)
        check(f"Bilanț {label}: suma datoriilor curente = total", sum(b[c] for c in ("310", "320", "330", "340", "350", "360", "370", "380")), b["390"], tolerance=8)
        check(f"Bilanț {label}: activ = pasiv (bilanțul se închide)", b["190"], b["400"])
    if data.get("variant") == CLASSIC:
        check("Excedentul din Anexa 2 = rândul 210 din bilanț", data["result"]["110"], data["closing"]["210"])
    check("Total surse (Anexa 3) = mijloace cu destinație specială + fonduri", t1["060"][3] + t1["130"][3] + t1["180"][3], t1["200"][3])
    if data.get("variant") == CLASSIC:  # informativ: pot exista și alte finanțări
        check("Granturi nefolosite din Anexa 3 = rândul 310 din bilanț", t1["030"][3], data["closing"]["310"], "warning")
    return {"sections": sections, "checks": checks, "variant": data.get("variant", CLASSIC),
            "balanced": all(c["ok"] for c in checks if c["severity"] == "error")}  # fmt: skip


def _int(value: int) -> str:
    return str(value)


def build_xml(org: Organization, year: int, data: dict) -> bytes:
    """XML-ul declarației: aceleași elemente, în aceeași ordine ca în exemplul oficial."""
    root = ET.Element("dec", {"TypeName": "rsf2"})
    fisc = fx.sub(root, "fiscCod")
    fx.sub(fisc, "name", org.name)
    fx.sub(fisc, "postal", 0)
    fx.sub(fisc, "fisc", org.sfs_office, title="")
    fx.sub(fisc, "cuatm", org.cuatm, title="")
    fx.sub(fisc, "idno", org.idno)
    fx.sub(fisc, "cfp", org.cfp, title="")
    fx.sub(fisc, "cfoj", org.cfoj, title="")
    fx.sub(fisc, "caem", org.caem, title="")
    fx.sub(fisc, "fiscal", org.idno)
    fx.sub(fisc, "telefon", 0)
    fx.sub(fisc, "cuiio", org.cuiio)
    fx.sub(fisc, "web")
    fx.sub(fisc, "email")
    fx.sub(fx.sub(root, "group2"), "adres")
    fx.sub(fx.sub(root, "director"), "director", org.director_name)
    fx.sub(fx.sub(root, "peroidnalog"), "datefisc", fx.year_period(year))
    period = fx.sub(root, "period")
    fx.sub(period, "from", f"01.01.{year}")
    fx.sub(period, "to", f"31.12.{year}")
    fx.sub(fx.sub(root, "pers"), "respons")
    fx.sub(root, "lichidare", 0)
    fx.sub(fx.sub(fx.sub(root, "table"), "row"), "anexeint", org.chief_accountant_name)
    accountant = fx.sub(root, "contabil")
    fx.sub(accountant, "name", org.chief_accountant_name)
    fx.sub(accountant, "telefon", 0)

    row = fx.sub(fx.sub(root, "table1"), "row")
    fx.sub(row, "dela", f"01.01.{year}")
    fx.sub(row, "pinala", f"31.12.{year}")
    for code in T1_ROWS:
        for col, value in zip((4, 5, 6, 7), data["table1"][code], strict=True):
            fx.sub(row, f"r{code}c{col}", _int(value))

    row = fx.sub(fx.sub(root, "table2"), "row")
    for code in T2_ROWS:
        for col, side in ((4, "opening"), (5, "closing")):
            if code in ("200", "210") and col == 4:
                continue
            fx.sub(row, f"r{code}c{col}", _int(data[side].get(code, 0)))
        if code == "140":
            for col, side in ((4, "opening"), (5, "closing")):
                fx.sub(row, f"r141c{col}", _int(data[side]["141"]))
    fx.sub(row, "bilant", f"31.12.{year}")

    row = fx.sub(fx.sub(root, "table3"), "row")
    for code in T3_ROWS:
        for col, side in ((3, "previous"), (4, "result")):
            fx.sub(row, f"r{code}c{col}", _int(data[side].get(code, 0)))
    fx.sub(row, "dela", f"01.01.{year}")
    fx.sub(row, "pinala", f"31.12.{year}")

    attachments = fx.sub(root, "dinamicAttachments")
    first = fx.sub(attachments, "row", line="1")
    fx.sub(first, "index", 1)
    fx.sub(first, "file", hash="", url="")
    second = fx.sub(attachments, "row", line="2")
    fx.sub(second, "index", 2)
    fx.sub(second, "file")
    return fx.serialize(root)


def file_name(year: int) -> str:
    return f"rsf2_{year}"
