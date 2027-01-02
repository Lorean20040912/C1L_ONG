"""Jurnal de test echivalent cu balanța de verificare 2025 din docs/exemple-fisc/osv_2025_anonim.csv.

OSV-ul dă doar rulajele pe cont, nu perechile Dt/Kt. RSF2 depinde de perechi doar la conturile de rezultat (6, 7, 351),
fondul 341.2 și mijloacele cu destinație specială (537); acestea au aici perechile reale (derivate din cifre, vezi
FIXED), iar restul rulajelor se împerechează determinist. Fiecare cont frunză (fără subconturi în OSV) are exact
rulajul Dt / Kt din fișier, deci balanța de verificare a jurnalului reproduce OSV-ul.
"""

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

OSV = Path(__file__).resolve().parents[2] / "docs" / "exemple-fisc" / "osv_2025_anonim.csv"
CLOSING = date(2025, 12, 31)
MID = date(2025, 6, 30)

# (debit, credit, sumă, dată): perechile care contează pentru RSF2
FIXED = [
    ("234.4", "537.3", "793999.70", MID),  # grantul: creanța la semnare
    ("242.1", "234.4", "614182.58", MID),  # încasările
    ("537.3", "537.1", "304705.87", MID),  # trecerea pe subcontul de utilizare
    ("537.1", "616.1", "286046.39", MID),  # venit din grant = cheltuielile 716
    ("537.1", "341.2", "55829.00", MID),  # formarea fondului de active imobilizate
    ("341.2", "113.3", "35330.00", MID),  # amortizarea licenței din fond
    ("341.2", "124.3", "20499.00", MID),  # amortizarea mijlocului fix din fond
    ("716.1", "242.1", "286046.39", MID),  # cheltuielile din grant
    ("242.1", "617.1", "702.00", MID),  # cotizații / taxe de aderare
    ("717.1", "242.1", "464.18", MID),  # cheltuieli ale organizației
    # închiderea anului prin 351 (rezultat financiar), apoi 336 → 332
    ("616.1", "351.1", "286046.39", CLOSING),
    ("617.1", "351.1", "702.00", CLOSING),
    ("351.1", "716.1", "286046.39", CLOSING),
    ("351.1", "717.1", "464.18", CLOSING),
    ("351.1", "336.1", "237.82", CLOSING),
    ("336.1", "332.1", "237.82", CLOSING),
    ("211.9", "211.1", "25.00", MID),  # corectarea contului de stoc (211.9 → 211.1) și înapoi
    ("211.1", "211.9", "25.00", MID),
]


def read_osv() -> dict[str, dict[str, Decimal]]:
    rows = {}
    with OSV.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            rows[r["cont"]] = {k: Decimal(v) for k, v in r.items() if k != "cont"}
    return rows


def leaves(osv: dict[str, dict[str, Decimal]]) -> list[str]:
    return [c for c in osv if not any(o.startswith(c + ".") for o in osv)]


def journal() -> list[tuple[str, str, Decimal, date]]:
    """Perechile (debit, credit, sumă, data) care reproduc rulajele fiecărui cont frunză din OSV."""
    osv = read_osv()
    debit = {c: osv[c]["rulaj_debit"] for c in leaves(osv)}
    credit = {c: osv[c]["rulaj_credit"] for c in leaves(osv)}
    pairs = []
    for d, k, amount, when in FIXED:
        debit[d] -= Decimal(amount)
        credit[k] -= Decimal(amount)
        pairs.append((d, k, Decimal(amount), when))
    assert all(v >= 0 for v in (*debit.values(), *credit.values())), "perechile fixe depășesc rulajele"
    for code in ("341.2", "537.1", "537.3", "616.1", "617.1", "716.1", "717.1", "351.1", "336.1", "332.1"):
        assert debit[code] == 0 and credit[code] == 0, f"{code} nu e acoperit de perechile fixe"
    ds = {c: v for c, v in debit.items() if v}
    ks = {c: v for c, v in credit.items() if v}
    while ds:  # cel mai mare debit cu cel mai mare credit al altui cont
        d = max(ds, key=lambda c: (ds[c], c))
        k = max((c for c in ks if c != d), key=lambda c: (ks[c], c), default=None)
        assert k is not None, f"debitul și creditul total nu coincid ({d})"
        amount = min(ds[d], ks[k])
        pairs.append((d, k, amount, MID))
        ds[d] -= amount
        ks[k] -= amount
        ds = {c: v for c, v in ds.items() if v}
        ks = {c: v for c, v in ks.items() if v}
    assert not ks, "debitul și creditul total nu coincid"
    return pairs
