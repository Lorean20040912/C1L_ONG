"""Rândurile facturii primite din câmpurile citite de AI: sume cu TVA exacte, felul fiecărui rând (MF / OMVSD /
materiale / mărfuri / servicii) și, la cerere, un rând pe cotă de TVA („7 000 cu TVA 8% și 5 000 cu TVA 20%”).

Suma rândului în aplicație este cu TVA (TVA deductibilă se scoate la înregistrare, după cota rândului).
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.ai.classify import GOODS, KINDS, LABELS, MATERIAL, SERVICE, Decision, classify, unit_net_price

CENT = Decimal("0.01")
RATES = (Decimal(0), Decimal(6), Decimal(8), Decimal(12), Decimal(20))


@dataclass
class PlannedLine:
    description: str
    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None  # fără TVA, ca pe factură
    vat_rate: Decimal | None
    amount: Decimal  # cu TVA
    kind: str
    reason: str
    confidence: str
    src: int | None = None  # indicele rândului citit de AI (pentru alegerea felului la pasul 1)
    chosen: bool = False  # felul ales de contabil: are întâietate față de nomenclator și reguli


@dataclass
class Plan:
    lines: list[PlannedLine]
    warnings: list[str] = field(default_factory=list)


def dec(v) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v).replace(" ", "").replace(",", ".")) if isinstance(v, str) else Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def snap_rate(v) -> Decimal | None:
    """Cota citită (ex. 19.99 sau „20%”) → cota legală cea mai apropiată, dacă diferența e sub un punct."""
    d = dec(str(v).rstrip("%").strip()) if isinstance(v, str) else dec(v)
    if d is None:
        return None
    best = min(RATES, key=lambda r: abs(r - d))
    return best if abs(best - d) < 1 else d


def _net_gross(r: dict, rate: Decimal | None) -> tuple[Decimal | None, Decimal | None]:
    """Suma fără TVA și cu TVA a rândului, din ce a citit modelul (una din ele se calculează din cealaltă)."""
    k = 1 + (rate or Decimal(0)) / 100
    net, gross = dec(r.get("net_amount")), dec(r.get("gross_amount"))
    if net is None and gross is None:
        amount = dec(r.get("amount"))
        if amount is None:
            q, p = dec(r.get("quantity")), dec(r.get("unit_price"))
            amount = (q * p).quantize(CENT) if q is not None and p is not None else None
        return amount, None  # ambiguă: se hotărăște după totalul facturii
    if net is None and gross is not None:
        net = (gross / k).quantize(CENT, ROUND_HALF_UP)
    if gross is None and net is not None:
        gross = (net * k).quantize(CENT, ROUND_HALF_UP)
    return net, gross


def _fix_quantity(q, p, net, gross, payer, no, warnings) -> Decimal | None:
    """Cantitatea citită greșit (ex. o cifră scrisă de mână peste „4,000” → „364”): cantitate × preț trebuie să dea valoarea
    rândului; dacă nu dă, dar valoarea ÷ preț dă un număr curat, se ia acela și se avertizează."""
    if not q or not p or p <= 0:
        return q
    for value in (net, gross):  # prețul e de obicei fără TVA; la unele facturi e cu TVA
        if value is not None and abs(q * p - value) <= max(Decimal("0.05"), value * Decimal("0.005")):
            return q
    value = net if net is not None else gross
    if value is None:
        return q
    q2 = (value / p).quantize(Decimal("0.001"), ROUND_HALF_UP)
    digits_read, digits_new = re.sub(r"\D", "", f"{q.normalize():f}"), re.sub(r"\D", "", f"{q2.normalize():f}")
    # se înlocuiește doar o citire stricată vizibil (cifrele corecte se regăsesc în ce s-a citit: „364” ← „4”);
    # o reducere de preț (10 × 100 = 900) sau un preț citit greșit nu schimbă cantitatea
    if q2 > 0 and digits_new and digits_new != digits_read and digits_new in digits_read:
        warnings.append(f"Rândul {no}: cantitatea citită {q.normalize():f} nu se potrivește cu prețul și valoarea; "
                        f"s-a pus {q2.normalize():f} (valoare ÷ preț) — verificați.")  # fmt: skip
        return q2
    warnings.append(f"Rândul {no}: cantitatea × prețul ({(q * p).quantize(CENT)}) nu dă valoarea rândului ({value}) — "
                    "reducere sau citire greșită, verificați.")  # fmt: skip
    return q


def _unescape(text: str) -> str:
    return text.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\").strip()


def normalize_fields(fields: dict) -> dict:
    """Seria lipită de număr („EBX000123456” cu seria „EBX”): numărul fără serie, ca în e-Factura."""
    f = dict(fields)
    # ghilimelele scăpate din JSON („S.R.L. \\"A TEHNO\\"”) se curăță în denumiri
    for k in ("supplier_name", "buyer_name"):
        if isinstance(f.get(k), str):
            f[k] = _unescape(f[k])
    if isinstance(f.get("lines"), list):
        f["lines"] = [{**r, "name": _unescape(r["name"])} if isinstance(r, dict) and isinstance(r.get("name"), str) else r
                      for r in f["lines"]]  # fmt: skip
    # factura fiscală din e-Factura (seria EB…) sau furnizorul moldovenesc: valuta ruble/grivne/lei românești e o
    # ghicire a modelului pentru „lei”; EUR/USD rămân (contracte în valută)
    cur = str(f.get("currency") or "").upper()
    if cur in ("RUB", "UAH", "RON", "BYN", "KZT") and (
            re.fullmatch(r"EB[A-Z]", str(f.get("series") or "").strip().upper())
            or re.fullmatch(r"\d{13}", str(f.get("supplier_idno") or "").strip())):
        f["currency"] = "MDL"
    series = str(f.get("series") or "").strip().upper()
    number = str(f.get("doc_number") or "").replace(" ", "").strip()
    if series and number.upper().startswith(series) and len(number) > len(series):
        f["doc_number"] = number[len(series):].lstrip("-/№ ")
    return f


GROUPS = ("lines", "vat", "kind")


def build_plan(fields: dict, total: Decimal, *, payer: bool, threshold: Decimal, trade: bool, group_by_vat: bool = False,
               known: dict[str, str] | None = None, spread_transport: bool = False,
               has_rule=None, group: str | None = None, catering: bool = False) -> Plan:  # fmt: skip
    """`known` = denumirea normalizată din nomenclator → felul (după contul bunului).
    `group`: lines = pe poziții; vat = un rând pe cotă TVA (mărfurile cu materialele împreună); kind = pe fel și cotă TVA
    (mărfuri, materiale, OMVSD, MF, servicii separat — ca la firma cu magazin și fast-food)."""
    group = group if group in GROUPS else ("vat" if group_by_vat else "lines")
    from app.ai.classify import norm

    known = known or {}
    warnings: list[str] = []
    when = str(fields.get("doc_date") or "")
    if when[:4].isdigit() and not (date.today().year - 1 <= int(when[:4]) <= date.today().year):
        warnings.append(f"Data facturii {when} are un an neobișnuit — verificați anul.")
    raw = [r for r in (fields.get("lines") or []) if isinstance(r, dict)]
    rows = []
    for src, r in enumerate(raw):
        rate = snap_rate(r.get("vat_rate"))
        net, gross = _net_gross(r, rate)
        if net is None and gross is None:
            continue
        rows.append({"r": r, "rate": rate, "net": net, "gross": gross, "src": src})
    # rândurile cu o singură sumă (fără să se știe dacă e cu sau fără TVA): varianta care dă totalul facturii
    ambiguous = [x for x in rows if x["gross"] is None]
    if ambiguous:
        as_net = sum(((x["net"] * (1 + (x["rate"] or Decimal(0)) / 100)) if x["gross"] is None else x["gross"] for x in rows), Decimal(0))
        as_gross = sum((x["net"] if x["gross"] is None else x["gross"] for x in rows), Decimal(0))
        amounts_are_net = abs(as_net - total) <= abs(as_gross - total)
        for x in ambiguous:
            k = 1 + (x["rate"] or Decimal(0)) / 100
            if amounts_are_net:
                x["gross"] = (x["net"] * k).quantize(CENT, ROUND_HALF_UP)
            else:
                x["gross"], x["net"] = x["net"], (x["net"] / k).quantize(CENT, ROUND_HALF_UP)

    planned: list[PlannedLine] = []
    for no, x in enumerate(rows, 1):
        r = x["r"]
        q, p = dec(r.get("quantity")), dec(r.get("unit_price"))
        q = _fix_quantity(q, p, x["net"], x["gross"], payer, no, warnings)
        desc = str(r.get("description") or "Rând").strip()[:300] or "Rând"
        base = x["net"] if payer else x["gross"]  # neplătitorul de TVA: TVA intră în costul bunului
        unit_value = unit_net_price(base, q, None if not payer else p)
        if r.get("kind_set") in KINDS:  # felul ales de contabil la verificarea datelor
            d = Decision(r["kind_set"], f"Ales de contabil: {LABELS[r['kind_set']]}.", "high")
        else:
            d = classify(desc, unit_value, threshold=threshold, trade=trade, known_kind=known.get(norm(desc)),
                         ai_kind=r.get("kind"), has_quantity=bool(q), quantity=q, catering=catering)  # fmt: skip
        planned.append(PlannedLine(desc, q, (str(r["unit"])[:20] if r.get("unit") else None), p, x["rate"], x["gross"],
                                   d.kind, d.reason, d.confidence, x["src"], r.get("kind_set") in KINDS))  # fmt: skip

    if not planned:
        planned = _from_breakdown(fields, trade)
        if planned:
            warnings.append("Factura nu are rânduri citite: s-a făcut câte un rând pe cotă de TVA.")
    if not planned:
        planned = [PlannedLine(f"Factura {fields.get('doc_number') or ''}".strip(), None, None, None, None, total, SERVICE,
                               "Rândurile nu s-au citit: un singur rând pe toată suma — alegeți felul.", "low")]  # fmt: skip

    if spread_transport:
        planned = _spread_transport(planned, warnings, has_rule)
    if group != "lines":
        planned = _group(planned, trade, merge=group == "vat")

    # totalul facturii se păstrează exact: diferența de rotunjire (≤ 1 leu) merge pe rândul cel mai mare
    diff = total - sum((pl.amount for pl in planned), Decimal(0))
    if diff and abs(diff) <= Decimal("1.00"):
        big = max(planned, key=lambda pl: pl.amount)
        big.amount += diff
    elif diff:
        warnings.append(f"Suma rândurilor diferă de totalul facturii cu {diff} lei — verificați rândurile.")
    _check_vat(fields, planned, warnings)
    return Plan(planned, warnings)


TRANSPORT_RE = re.compile(r"\b(transport\w*|livrar\w*|deliver\w*|expedier\w*|delivery|shipping)\b", re.I)
# servicii combinate („Montaj și livrare”): nu sunt doar transport, rămân cum sunt
OTHER_WORK_RE = re.compile(r"\b(montaj\w*|instal\w*|asambl\w*|repar\w*|mentenan\w*|deservire|proiect\w*|consult\w*)", re.I)


def _spread_transport(lines: list[PlannedLine], warnings: list[str], has_rule=None) -> list[PlannedLine]:
    """Transportul facturat de furnizor odată cu bunurile intră în costul lor de achiziție (SNC „Stocuri”): se
    repartizează pe materialele / mărfurile cu aceeași cotă TVA, proporțional cu valoarea; TVA pe cote rămâne aceeași.
    Doar când toate celelalte rânduri sunt materiale sau mărfuri (nu MF / OMVSD) și furnizorul nu are o regulă proprie."""
    transport = [pl for pl in lines if pl.kind == SERVICE and TRANSPORT_RE.search(pl.description)
                 and not OTHER_WORK_RE.search(pl.description) and not (has_rule and has_rule(pl.description))]  # fmt: skip
    stock = [pl for pl in lines if pl.kind in (MATERIAL, GOODS)]
    if not transport or not stock:
        return lines
    others = [pl for pl in lines if pl not in transport and pl.kind != SERVICE]
    if any(pl.kind not in (MATERIAL, GOODS) for pl in others):
        warnings.append("Transportul de pe factură ține de costul bunurilor (SNC „Stocuri”); factura are și mijloace fixe / "
                        "OMVSD — repartizați transportul manual pe rândurile la care se referă.")  # fmt: skip
        return lines
    out = []
    for pl in lines:
        if pl not in transport:
            out.append(pl)
            continue
        same = [x for x in stock if (x.vat_rate or 0) == (pl.vat_rate or 0)]
        base = sum((x.amount for x in same), Decimal(0))
        if not same or base <= 0:
            warnings.append(f"„{pl.description}” {pl.amount} lei: transportul la achiziție intră în costul bunurilor "
                            "(SNC „Stocuri”), dar bunurile au altă cotă TVA — alegeți contul (de regulă 211 / 217).")  # fmt: skip
            out.append(pl)
            continue
        left = pl.amount
        for i, x in enumerate(same):
            part = left if i == len(same) - 1 else (pl.amount * x.amount / base).quantize(CENT, ROUND_HALF_UP)
            left -= part
            x.amount += part
            if x.quantity:
                k = 1 + (x.vat_rate or Decimal(0)) / 100
                x.unit_price = (x.amount / k / x.quantity).quantize(Decimal("0.0001"), ROUND_HALF_UP)
            x.reason = f"{x.reason} Include transportul repartizat: {part} lei."
        warnings.append(f"„{pl.description}” {pl.amount} lei a fost repartizat pe {len(same)} bunuri, proporțional cu "
                        "valoarea (costul de achiziție al stocurilor include transportul, SNC „Stocuri”). Dacă transportul "
                        "nu ține de aceste bunuri, corectați sumele rândurilor în factură.")  # fmt: skip
    return out


def _from_breakdown(fields: dict, trade: bool) -> list[PlannedLine]:
    out = []
    for b in fields.get("vat_breakdown") or []:
        if not isinstance(b, dict):
            continue
        rate, base, vat = snap_rate(b.get("rate")), dec(b.get("base")), dec(b.get("vat"))
        if base is None:
            continue
        if vat is None:
            vat = (base * (rate or Decimal(0)) / 100).quantize(CENT, ROUND_HALF_UP)
        kind = GOODS if trade else MATERIAL
        out.append(PlannedLine(f"{_cap(LABELS[kind])}, TVA {_pct(rate)}", None, None, None, rate, base + vat, kind,
                               "Doar totalurile pe cote: felul după activitatea firmei — verificați.", "low"))  # fmt: skip
    return out


def _pct(rate: Decimal | None) -> str:
    return f"{(rate or Decimal(0)).normalize():f}%"


def _cap(s: str) -> str:
    """Prima literă mare, restul neschimbat („OMVSD” rămâne „OMVSD”, nu „Omvsd”)."""
    return s[:1].upper() + s[1:]


def _group(lines: list[PlannedLine], trade: bool = False, merge: bool = True) -> list[PlannedLine]:
    """Un rând pe cotă TVA: „Mărfuri, TVA 8%” 7 000 + „Mărfuri, TVA 20%” 5 000. Pe aceeași cotă rămân separate doar
    felurile cu altă contabilitate: mijloacele fixe (fișa MF), OMVSD (213) și serviciile (cheltuieli); la firma de
    comerț materialele se adună cu mărfurile, altfel mărfurile cu materialele."""
    joined = ({MATERIAL: GOODS} if trade else {GOODS: MATERIAL}) if merge else {}
    groups: dict[tuple, list[PlannedLine]] = {}
    for pl in lines:
        groups.setdefault((pl.vat_rate, joined.get(pl.kind, pl.kind)), []).append(pl)
    out = []
    for (rate, kind), items in sorted(groups.items(), key=lambda g: (g[0][0] if g[0][0] is not None else Decimal(-1), g[0][1])):
        conf = "high" if all(i.confidence == "high" for i in items) else "medium"
        rate_txt = f"TVA {_pct(rate)}" if rate is not None else "fără TVA"
        out.append(PlannedLine(
            f"{_cap(LABELS[kind])}, {rate_txt} ({len(items)} poziții)" if len(items) > 1 else f"{_cap(LABELS[kind])}, {rate_txt}: {items[0].description}"[:300],
            None, None, None, rate, sum((i.amount for i in items), Decimal(0)), kind,
            f"Însumat ({rate_txt}): " + "; ".join(i.description for i in items[:5]) + ("…" if len(items) > 5 else ""), conf,
        ))  # fmt: skip
    return out


def _check_vat(fields: dict, lines: list[PlannedLine], warnings: list[str]) -> None:
    """TVA calculată din rânduri față de TVA de pe factură (pe cote), cu toleranță de rotunjire."""
    stated = dec(fields.get("vat_total"))
    if stated is None:
        return
    calc = sum(((pl.amount * (pl.vat_rate or Decimal(0)) / (100 + (pl.vat_rate or Decimal(0)))) for pl in lines), Decimal(0)).quantize(CENT)
    tol = max(Decimal("0.05") * len(lines), Decimal("0.10"))
    if abs(calc - stated) > tol:
        warnings.append(f"TVA din rânduri {calc} ≠ TVA de pe factură {stated} — verificați cotele.")
