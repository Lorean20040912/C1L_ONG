"""Subconturile de gradul II (Planul general de conturi): formulele merg pe subcont, nu pe contul sintetic.

Unde subcontul rezultă fără echivoc din date, formula trecută pe contul sintetic se mută pe subcontul lui
(dacă organizația îl are în plan): 242 → 242.1, 241 → 241.1 sau 241.2 (după valută) etc. Așa, calculul
și achitarea aceleiași datorii ajung mereu pe același subcont. Soldurile se citesc pe cont + subconturi.
"""

import uuid
from typing import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account

# subcontul implicit al contului sintetic (Planul general de conturi, cap. II)
DEFAULT_SUB: dict[str, str] = {
    "241": "241.1",  # Casa în monedă națională
    "242": "242.1",  # Numerar la conturi nelegat
    "243": "243.1",  # Numerar la conturi în țară (valută)
    "221": "221.1",  # Creanțe comerciale din țară
    "521": "521.1",  # Datorii comerciale în țară
    "531": "531.1",  # Datorii salariale
    "226": "226.1",  # Creanțe ale titularilor de avans
    "216": "216.1",  # Produse finite
    "217": "217.1",  # Bunuri procurate în vederea revânzării
}
# după contul corespondent: costul vânzărilor mărfurilor / produselor; contribuțiile din costuri (CNAS)
COUNTER_SUB: dict[tuple[str, str], str] = {
    ("711", "217"): "711.2",  # Valoarea contabilă a mărfurilor vândute
    ("711", "216"): "711.1",  # Valoarea contabilă a produselor vândute
    ("533", "81"): "533.1",
    ("533", "82"): "533.1",
    ("533", "71"): "533.1",
}
# în valută străină: casa în valută
FX_SUB: dict[str, str] = {"241": "241.2"}


def family_ids(db: Session, organization_id: uuid.UUID, code: str) -> list[uuid.UUID]:
    """Contul și subconturile lui (soldul contului sintetic = suma subconturilor)."""
    return list(db.scalars(select(Account.id).where(
        Account.organization_id == organization_id, or_(Account.code == code, Account.code.like(f"{code}.%")))))  # fmt: skip


def family_of(db: Session, account_id: uuid.UUID | None) -> list[uuid.UUID]:
    """Contul dat prin id și subconturile lui."""
    if account_id is None:
        return []
    acc = db.get(Account, account_id)
    return family_ids(db, acc.organization_id, acc.code) if acc else [account_id]


class SubResolver:
    """Mută rândurile de pe contul sintetic pe subcontul lui (o singură citire a planului pe document)."""

    def __init__(self, db: Session, organization_id: uuid.UUID):
        self.db, self.org = db, organization_id
        self._by_id: dict[uuid.UUID, str] | None = None
        self._by_code: dict[str, uuid.UUID] = {}

    def _load(self) -> None:
        rows = self.db.execute(select(Account.id, Account.code).where(Account.organization_id == self.org)).all()
        self._by_id = {i: c for i, c in rows}
        self._by_code = {c: i for i, c in rows}

    def target(self, code: str, other: str = "", currency: str | None = None) -> str:
        """Subcontul pentru contul `code` (cu contul corespondent `other`), dacă organizația îl are."""
        if self._by_id is None:
            self._load()
        root = other.split(".")[0]
        wanted = [sub for (c, prefix), sub in COUNTER_SUB.items() if c == code and root.startswith(prefix)]
        if currency and currency != "MDL" and code in FX_SUB:
            wanted.append(FX_SUB[code])
        if code in DEFAULT_SUB:
            wanted.append(DEFAULT_SUB[code])
        return next((w for w in wanted if w in self._by_code), code)

    def pair(self, debit: uuid.UUID, credit: uuid.UUID, currency: str | None = None) -> tuple[uuid.UUID, uuid.UUID]:
        if self._by_id is None:
            self._load()
        dc, kc = self._by_id.get(debit, ""), self._by_id.get(credit, "")  # type: ignore[union-attr]
        d2 = self.target(dc, kc, currency) if dc else dc
        k2 = self.target(kc, dc, currency) if kc else kc
        return self._by_code.get(d2, debit), self._by_code.get(k2, credit)


def resolve_lines(db: Session, organization_id: uuid.UUID, lines: Iterable) -> None:
    """Rândurile de înregistrare (LineInput) trec pe subconturi, pe loc."""
    r = SubResolver(db, organization_id)
    for line in lines:
        line.debit_account_id, line.credit_account_id = r.pair(line.debit_account_id, line.credit_account_id, line.currency)
