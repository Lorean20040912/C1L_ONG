"""Costul mediu ponderat al unui articol de stoc, din înregistrările contabile (analitica `item` pe 21x).

Intrările (factura primită, actul de intrare) pun articolul pe partea debit a contului de stoc, ieșirile (vânzarea,
casarea) pe partea credit; soldul cantitativ și valoric pe cont dă costul mediu la data ieșirii."""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.posting.engine import PostingError

CENT = Decimal("0.01")

_POSITION = text(
    """
    SELECT acc, SUM(qty), SUM(amt) FROM (
        SELECT el.debit_account_id AS acc, COALESCE(el.quantity, 0) AS qty, el.amount AS amt
        FROM entry_lines el JOIN entry_line_analytics a ON a.entry_line_id = el.id AND a.entry_date = el.entry_date
        WHERE a.side = 'D' AND a.subconto_type = 'item' AND a.ref_id = :item AND el.organization_id = :org
          AND el.entry_date <= :on AND el.document_id IS DISTINCT FROM :exclude
        UNION ALL
        SELECT el.credit_account_id, -COALESCE(el.quantity, 0), -el.amount
        FROM entry_lines el JOIN entry_line_analytics a ON a.entry_line_id = el.id AND a.entry_date = el.entry_date
        WHERE a.side = 'K' AND a.subconto_type = 'item' AND a.ref_id = :item AND el.organization_id = :org
          AND el.entry_date <= :on AND el.document_id IS DISTINCT FROM :exclude
    ) t GROUP BY acc
    """
)


@dataclass
class Position:
    account_id: uuid.UUID
    quantity: Decimal
    amount: Decimal


def position(db: Session, org_id: uuid.UUID, item_id: uuid.UUID, on: date, exclude: uuid.UUID | None = None) -> Position | None:
    """Soldul articolului pe contul de stoc cu cea mai mare cantitate (de regulă unul singur: 217 sau 211)."""
    rows = db.execute(_POSITION, {"item": item_id, "org": org_id, "on": on, "exclude": exclude}).all()
    rows = [Position(acc, Decimal(q or 0), Decimal(a or 0)) for acc, q, a in rows if (q or 0) > 0]
    return max(rows, key=lambda p: p.quantity) if rows else None


class Consumption:
    """Ieșirile unui document: fiecare rând ia din soldul rămas după rândurile anterioare ale aceluiași document."""

    def __init__(self, db: Session, org_id: uuid.UUID, on: date, exclude: uuid.UUID | None):
        self.db, self.org_id, self.on, self.exclude = db, org_id, on, exclude
        self.left: dict[uuid.UUID, Position | None] = {}

    def take(self, item_id: uuid.UUID, name: str, quantity: Decimal) -> Position:
        if item_id not in self.left:
            self.left[item_id] = position(self.db, self.org_id, item_id, self.on, self.exclude)
        pos = self.left[item_id]
        have = pos.quantity if pos else Decimal(0)
        if pos is None or have < quantity:
            raise PostingError(f"Stoc insuficient: „{name}” are {have.normalize():f} la {self.on:%d.%m.%Y}, se cer {quantity.normalize():f}")
        cost = pos.amount if quantity == have else (pos.amount * quantity / have).quantize(CENT, rounding=ROUND_HALF_UP)
        self.left[item_id] = Position(pos.account_id, have - quantity, pos.amount - cost)
        return Position(pos.account_id, quantity, cost)
