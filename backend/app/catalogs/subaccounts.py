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
    "616": "616.1",  # Venituri aferente mijloacelor cu destinație specială
    "617": "617.1",  # Alte venituri (cotizații etc.)
}
# după contul corespondent: costul vânzărilor mărfurilor / produselor; contribuțiile din costuri (CNAS)
COUNTER_SUB: dict[tuple[str, str], str] = {
    ("711", "217"): "711.2",  # Valoarea contabilă a mărfurilor vândute
    ("711", "216"): "711.1",  # Valoarea contabilă a produselor vândute
    ("533", "81"): "533.1",
    ("533", "82"): "533.1",
    ("533", "71"): "533.1",
    # finanțările pe proiecte (planul 1C pentru ONG): creanța / încasarea și recunoașterea venitului pe 537.3
    ("537", "234"): "537.3",
    ("537", "24"): "537.3",
    ("537", "616"): "537.3",
    ("537", "425"): "537.3",  # partea curentă a finanțării pe termen lung
}
# în valută străină: casa în valută
FX_SUB: dict[str, str] = {"241": "241.2"}
# partenerul din străinătate (nerezident / altă țară)
FOREIGN_SUB: dict[str, str] = {"221": "221.2", "521": "521.2"}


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

    def target(self, code: str, other: str = "", currency: str | None = None, foreign: bool = False) -> str:
        """Subcontul pentru contul `code` (cu contul corespondent `other`), dacă organizația îl are."""
        if self._by_id is None:
            self._load()
        root = other.split(".")[0]
        wanted = [sub for (c, prefix), sub in COUNTER_SUB.items() if c == code and root.startswith(prefix)]
        if foreign and code in FOREIGN_SUB:
            wanted.append(FOREIGN_SUB[code])
        if currency and currency != "MDL" and code in FX_SUB:
            wanted.append(FX_SUB[code])
        if code in DEFAULT_SUB:
            wanted.append(DEFAULT_SUB[code])
        return next((w for w in wanted if w in self._by_code), code)

    def pair(self, debit: uuid.UUID, credit: uuid.UUID, currency: str | None = None,
             foreign: bool = False) -> tuple[uuid.UUID, uuid.UUID]:
        if self._by_id is None:
            self._load()
        dc, kc = self._by_id.get(debit, ""), self._by_id.get(credit, "")  # type: ignore[union-attr]
        d2 = self.target(dc, kc, currency, foreign) if dc else dc
        k2 = self.target(kc, dc, currency, foreign) if kc else kc
        if currency and currency != "MDL":  # subcontul unui cont în valută rămâne cont în valută (reevaluare)
            for old, new in ((dc, d2), (kc, k2)):
                if new != old:
                    src = self.db.get(Account, self._by_code[old]) if old in self._by_code else None
                    dst = self.db.get(Account, self._by_code[new])
                    if src is not None and src.is_currency and not dst.is_currency:
                        dst.is_currency = True
        return self._by_code.get(d2, debit), self._by_code.get(k2, credit)


def resolve_lines(db: Session, organization_id: uuid.UUID, lines: Iterable) -> None:
    """Rândurile de înregistrare (LineInput) trec pe subconturi, pe loc."""
    r = SubResolver(db, organization_id)
    seen: dict = {}
    for line in lines:
        cps = [a.ref_id for a in (getattr(line, "analytics", None) or [])
               if str(getattr(a.subconto_type, "value", a.subconto_type)) == "counterparty"]
        foreign = any(seen.setdefault(c, foreign_partner(db, c)) for c in cps)
        line.debit_account_id, line.credit_account_id = r.pair(
            line.debit_account_id, line.credit_account_id, line.currency, foreign)


def _plain(text: str | None) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in t if not unicodedata.combining(ch)).replace(" ", "")


def tax_subaccount(purpose: str | None, operation: str) -> str | None:
    """Subcontul datoriei achitate, după destinația plății către buget (aceleași ca la calcul).
    None când destinația nu spune clar — rămâne contul din regulă."""
    p = _plain(purpose)
    if operation == "social":
        if any(k in p for k in ("cnam", "medical", "asistentamedic", "primedeasigurareobligatorie")):
            return "533.2"
        if any(k in p for k in ("cnas", "asigurarisociale", "contributiisociale", "bass")):
            return "533.1"
        return None
    if "tva" in p or "valoareaadaugata" in p:
        return "534.4"
    if "salari" in p or "venitdinsalar" in p:
        return "534.2"
    if any(k in p for k in ("sursadeplata", "retinutlasursa", "art.90", "art90", "art.91", "art91",
                            "predareinposesie", "folosintaaproprietatii", "proprietatiiimobiliare")):  # chiria: reținut la sursă
        return "534.3"
    if "acciz" in p:
        return "534.5"
    if "amend" in p or "penalit" in p or "sanctiun" in p:
        return "534.7"
    if "impozitpevenit" in p and ("activitat" in p or "intreprinz" in p):
        return "534.1"
    return None


def foreign_partner(db: Session, counterparty_id: uuid.UUID | None) -> bool:
    if counterparty_id is None:
        return False
    from app.catalogs.models import Counterparty

    cp = db.get(Counterparty, counterparty_id)
    if cp is None:
        return False
    if cp.is_resident is False:
        return True
    return bool(cp.country) and cp.country.strip().upper() not in ("MD", "MDA", "MOLDOVA", "REPUBLICA MOLDOVA")
