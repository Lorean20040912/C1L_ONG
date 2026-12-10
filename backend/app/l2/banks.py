"""Contul bancar al beneficiarului în ordinul de plată.

O contrapartidă poate avea mai multe IBAN-uri (Ministerul Finanțelor — câte unul pe fiecare impozit și trezorerie).
Ordinul ține minte contul ales; dacă nu e ales, se ia contul potrivit tipului plății, apoi cel principal.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Counterparty
from app.core import iban as ib
from app.l2.models import CounterpartyBankAccount

TAX_KINDS = {"income_tax", "cnas", "cnam", "net_salary"}


class BeneficiaryError(ValueError):
    pass


def new_account(db: Session, cp: Counterparty, iban: str, currency: str = "MDL", **extra) -> CounterpartyBankAccount:
    value = ib.normalize(iban)
    if err := ib.error(value):
        raise BeneficiaryError(f"IBAN-ul beneficiarului: {err}")
    found = db.scalar(select(CounterpartyBankAccount).where(CounterpartyBankAccount.counterparty_id == cp.id,
                                                            CounterpartyBankAccount.iban == value))  # fmt: skip
    if found:
        return found
    info = ib.info(value)
    has_any = db.scalar(select(CounterpartyBankAccount.id).where(CounterpartyBankAccount.counterparty_id == cp.id))
    row = CounterpartyBankAccount(organization_id=cp.organization_id, counterparty_id=cp.id, iban=value,
                                  bank_name=info.bank_name, bank_code=info.bic, currency=currency.upper(),
                                  is_main=has_any is None, is_active=True, **extra)  # fmt: skip
    db.add(row)
    db.flush()
    return row


def choose(
    db: Session,
    cp: Counterparty,
    account_id: uuid.UUID | None = None,
    iban: str | None = None,
    tax_kind: str | None = None,
    currency: str | None = None,
) -> tuple[CounterpartyBankAccount | None, str | None]:
    """(contul, IBAN-ul) beneficiarului. Un IBAN nou se salvează la contrapartidă."""
    if account_id:
        acc = db.get(CounterpartyBankAccount, account_id)
        if acc is None or acc.counterparty_id != cp.id:
            raise BeneficiaryError("Contul ales nu aparține beneficiarului")
        return acc, acc.iban
    if iban and ib.normalize(iban):
        acc = new_account(db, cp, iban, currency or "MDL")
        return acc, acc.iban
    rows = list(db.scalars(select(CounterpartyBankAccount)
                           .where(CounterpartyBankAccount.counterparty_id == cp.id, CounterpartyBankAccount.is_active.is_(True))
                           .order_by(CounterpartyBankAccount.is_main.desc(), CounterpartyBankAccount.iban)))  # fmt: skip
    if currency:
        same = [r for r in rows if (r.currency or "MDL").upper() == currency.upper()]
        rows = same or rows
    if tax_kind:
        exact = [r for r in rows if r.tax_kind == tax_kind]
        if exact:
            return exact[0], exact[0].iban
        # contul altui impozit nu se ia niciodată: banii ar ajunge în altă trezorerie
        rows = [r for r in rows if not r.tax_kind]
        if not rows:
            return None, None
    pick = next((r for r in rows if r.is_main), None) or (rows[0] if len(rows) == 1 else None)
    if pick:
        return pick, pick.iban
    legacy = ib.normalize(cp.iban_enc)
    return None, legacy or None
