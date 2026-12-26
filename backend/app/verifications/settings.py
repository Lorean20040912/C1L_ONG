"""Setările verificărilor contabile: praguri și conturi configurabile pe organizație (Setări → Verificări)."""

import uuid
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.stocks.models import VerificationSettings

# conturile sunt coduri din planul organizației; un cod acoperă și analiticele lui (211 → 211.1, 211.9...)
DEFAULT_ACCOUNTS: dict[str, str | list[str]] = {
    "stock_accounts": ["211", "213", "216", "217"],  # bunurile materiale
    "stock_wrong": "211.9",  # analitica pe care nu se casează bunurile obișnuite
    "stock_right": "211.1",  # analitica corectă (cartele, materiale de birou)
    "payables": "521",  # datorii comerciale
    "deferred_income": "535",  # venituri anticipate
    "special_funds": "537",  # finanțări cu destinație specială curente
    "income": "616",  # venituri curente aferente mijloacelor cu destinație specială
    "expense": "716",  # cheltuieli curente din proiect
    "unrestricted_expense": "717",
    "economic_expense": "718",
    "fixed_assets": "123",
    "fixed_assets_depreciation": "124",
    "fixed_assets_fund": "341",
    "fixed_asset_candidates": "213",  # contul verificat la pragul pentru mijloace fixe
    "advances": ["224"],  # creanțe / avansuri
    "bank": "242",  # cont curent
    "spent_from_sources": "357",  # bani cheltuiți din surse
}
ACCOUNT_LABELS = {
    "stock_accounts": "Conturile bunurilor materiale",
    "stock_wrong": "Analitica greșită la casare",
    "stock_right": "Analitica corectă la casare",
    "payables": "Datorii comerciale",
    "deferred_income": "Venituri anticipate",
    "special_funds": "Finanțări cu destinație specială",
    "income": "Venituri curente (616)",
    "expense": "Cheltuieli curente din proiect (716)",
    "unrestricted_expense": "Cheltuieli din mijloace nepredestinate",
    "economic_expense": "Cheltuieli din activitatea economică",
    "fixed_assets": "Mijloace fixe",
    "fixed_assets_depreciation": "Amortizarea mijloacelor fixe",
    "fixed_assets_fund": "Fond de active imobilizate",
    "fixed_asset_candidates": "Contul bunurilor cu prag de mijloc fix",
    "advances": "Creanțe / avansuri",
    "bank": "Cont curent",
    "spent_from_sources": "Bani cheltuiți din surse",
}
LIST_KEYS = {"stock_accounts", "advances"}
DEFAULTS = {
    "fixed_asset_threshold": Decimal("12000"),
    "stale_receivable_days": 90,
    "stale_stock_days": 90,
    "tolerance": Decimal("0.01"),
}


class Config:
    """Setările în vigoare ale organizației (valorile implicite completează ce lipsește)."""

    def __init__(self, row: VerificationSettings | None):
        self.fixed_asset_threshold: Decimal = row.fixed_asset_threshold if row else DEFAULTS["fixed_asset_threshold"]
        self.stale_receivable_days: int = row.stale_receivable_days if row else DEFAULTS["stale_receivable_days"]
        self.stale_stock_days: int = row.stale_stock_days if row else DEFAULTS["stale_stock_days"]
        self.tolerance: Decimal = row.tolerance if row else DEFAULTS["tolerance"]
        saved = (row.accounts if row else None) or {}
        self.accounts: dict = {**DEFAULT_ACCOUNTS, **{k: v for k, v in saved.items() if k in DEFAULT_ACCOUNTS and v}}

    def code(self, key: str) -> str:
        value = self.accounts[key]
        return value[0] if isinstance(value, list) else value

    def codes(self, key: str) -> list[str]:
        value = self.accounts[key]
        return list(value) if isinstance(value, list) else [value]


def load_config(db: Session, organization_id: uuid.UUID) -> Config:
    return Config(db.scalar(select(VerificationSettings).where(VerificationSettings.organization_id == organization_id)))


def code_filter(column, codes: list[str] | str):
    """Condiția SQL „contul are codul dat sau o analitică a lui” (211 → 211, 211.1, 211.9)."""
    codes = [codes] if isinstance(codes, str) else codes
    return or_(*(or_(column == c, column.like(f"{c}.%")) for c in codes))


def account_ids(db: Session, organization_id: uuid.UUID, codes: list[str] | str) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(Account.id).where(Account.organization_id == organization_id, code_filter(Account.code, codes))
        )
    )


def account_by_code(db: Session, organization_id: uuid.UUID, code: str) -> Account | None:
    return db.scalar(select(Account).where(Account.organization_id == organization_id, Account.code == code))
