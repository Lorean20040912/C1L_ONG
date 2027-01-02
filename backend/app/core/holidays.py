"""Sărbătorile nelucrătoare ale Republicii Moldova (art. 111 Codul muncii), calculate pentru orice an.

Datele fixe + Paștele ortodox (algoritmul Meeus pentru calendarul iulian, +13 zile până în 2099) și Paștele
Blajinilor (lunea după o săptămână). O sărbătoare căzută în weekend NU se mută; zilele mutate prin hotărâre de guvern
se adaugă în `holidays` (Administrare → Calendar). Lista coincide cu balanța timpului de muncă 2026–2027."""

from datetime import date, timedelta
from functools import lru_cache

FIXED = [
    (1, 1, "Anul Nou"), (1, 7, "Crăciunul pe stil vechi"), (1, 8, "Crăciunul pe stil vechi (a doua zi)"),
    (3, 8, "Ziua internațională a femeii"), (5, 1, "Ziua Muncii"), (5, 9, "Ziua Victoriei și a Europei"),
    (6, 1, "Ziua Ocrotirii Copilului"), (8, 27, "Ziua Independenței"), (8, 31, "Limba noastră"),
    (12, 25, "Crăciunul pe stil nou"),
]  # fmt: skip


def orthodox_easter(year: int) -> date:
    a, b, c = year % 4, year % 7, year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return date(year, month, day + 1) + timedelta(days=13)  # iulian → gregorian (1900–2099)


@lru_cache(maxsize=64)
def holidays(year: int) -> dict[date, str]:
    out = {date(year, m, d): n for m, d, n in FIXED}
    e = orthodox_easter(year)
    out[e], out[e + timedelta(1)], out[e + timedelta(8)] = "Paștele (ziua întâi)", "Paștele (ziua a doua)", "Paștele Blajinilor"
    return out


def is_holiday(d: date) -> bool:
    return d in holidays(d.year)


def working_days(start: date, end: date) -> int:
    n, d = 0, start
    while d <= end:
        n += d.weekday() < 5 and not is_holiday(d)
        d += timedelta(days=1)
    return n
