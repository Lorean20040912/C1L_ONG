"""Regulile de înregistrare pe contrapartidă (învățate din corecturi) și istoricul deciziilor („De ce”)."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class PostingRule(Base):
    """Contrapartida (+ opțional un cuvânt din descrierea rândului) → contul, linia de buget, articolul."""

    __tablename__ = "ap_posting_rules"
    __table_args__ = (Index("ix_ap_posting_rules_cp", "organization_id", "counterparty_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    counterparty_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("counterparties.id"))
    keyword: Mapped[str | None] = mapped_column(String)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    cost_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cost_items.id"))
    note: Mapped[str | None] = mapped_column(Text)
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    hits: Mapped[int] = mapped_column(Integer, server_default=text("0"), default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=text("now()"))


class PostingDecision(Base):
    """O decizie pe un rând de document: cine (aplicația / contabilul), ce cont, după ce regulă, de ce."""

    __tablename__ = "ap_posting_decisions"
    __table_args__ = (
        Index("ix_ap_posting_decisions_doc", "organization_id", "document_id"),
        Index("ix_ap_posting_decisions_review", "organization_id", "needs_review"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    line_position: Mapped[int | None] = mapped_column(Integer)
    actor: Mapped[str] = mapped_column(String)  # auto | user
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    previous_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    rule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ap_posting_rules.id"))
    confidence: Mapped[str] = mapped_column(String, server_default=text("'low'"))  # high | medium | low
    reason: Mapped[str] = mapped_column(Text)
    needs_review: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    sampled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=text("now()"))
