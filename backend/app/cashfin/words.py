"""Suma în litere, în română (pentru dispoziții de încasare / plată și ordine de plată)."""

from decimal import ROUND_HALF_UP, Decimal

_UNITS = ["zero", "unu", "doi", "trei", "patru", "cinci", "șase", "șapte", "opt", "nouă", "zece", "unsprezece",
          "douăsprezece", "treisprezece", "paisprezece", "cincisprezece", "șaisprezece", "șaptesprezece",
          "optsprezece", "nouăsprezece"]
_TENS = {2: "douăzeci", 3: "treizeci", 4: "patruzeci", 5: "cincizeci", 6: "șaizeci", 7: "șaptezeci", 8: "optzeci",
         9: "nouăzeci"}
CURRENCY_NAMES = {
    "MDL": ("leu", "lei", "ban", "bani"), "EUR": ("euro", "euro", "cent", "cenți"),
    "USD": ("dolar SUA", "dolari SUA", "cent", "cenți"), "RON": ("leu românesc", "lei românești", "ban", "bani"),
    "UAH": ("grivnă", "grivne", "copeică", "copeici"), "RUB": ("rublă rusească", "ruble rusești", "copeică", "copeici"),
    "GBP": ("liră sterlină", "lire sterline", "penny", "pence"),
}


def _below_100(n: int, feminine: bool = False) -> str:
    if n < 20:
        if feminine and n == 1:
            return "una"
        if feminine and n == 2:
            return "două"
        return _UNITS[n]
    tens, unit = divmod(n, 10)
    return _TENS[tens] + (f" și {_below_100(unit, feminine)}" if unit else "")


def _below_1000(n: int, feminine: bool = False) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append("o sută" if hundreds == 1 else f"{_below_100(hundreds, True)} sute")
    if rest:
        parts.append(_below_100(rest, feminine))
    return " ".join(parts)


def number_words(n: int) -> str:
    if n == 0:
        return "zero"
    groups = []
    for size, one, many in ((1_000_000_000, "un miliard", "miliarde"), (1_000_000, "un milion", "milioane"),
                            (1000, "o mie", "mii")):
        q, n = divmod(n, size)
        if q:
            de = " de" if q % 100 == 0 or q % 100 >= 20 else ""
            groups.append(one if q == 1 else f"{_below_1000(q, True)}{de} {many}")
    if n:
        groups.append(_below_1000(n))
    return " ".join(groups)


def amount_words(amount: Decimal, currency: str = "MDL") -> str:
    """„o mie două sute treizeci și patru lei 50 bani”."""
    amount = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole, cents = int(amount), int((amount - int(amount)) * 100)
    one, many, sub_one, sub_many = CURRENCY_NAMES.get(currency.upper(), (currency.upper(), currency.upper(), "sutime", "sutimi"))
    text = number_words(whole)
    unit = one if whole == 1 else many
    if whole >= 20 and (whole % 100 == 0 or whole % 100 >= 20):
        unit = f"de {many}"
    sub = sub_one if cents == 1 else sub_many
    return f"{text} {unit} {cents:02d} {sub}".strip()
