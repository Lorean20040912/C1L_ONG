import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import TIMESTAMP, Boolean, Date, ForeignKey, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.enums import ContractType, contract_type


class TaxRate(Base):
    """Cota de impozit cu perioadă de valabilitate."""

    __tablename__ = "tax_rates"
    __table_args__ = (
        # applies_to = NULL înseamnă „ambele tipuri de contract”; două NULL trebuie să fie egale
        UniqueConstraint(
            "code", "applies_to", "valid_from", name="uq_tax_rates_code_applies_valid", postgresql_nulls_not_distinct=True
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    code: Mapped[str] = mapped_column(String)
    applies_to: Mapped[ContractType | None] = mapped_column(contract_type)
    value: Mapped[Decimal] = mapped_column(Numeric(15, 4))
    is_percent: Mapped[bool | None] = mapped_column(Boolean, server_default=text("true"))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    legal_basis: Mapped[str | None] = mapped_column(String)
    source_url: Mapped[str | None] = mapped_column(String)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    legal_update_id: Mapped[uuid.UUID | None] = mapped_column(UUID)  # FK: legal_updates (modulul taxes, etapa E11)


class LegalUpdate(Base):
    """Noutate fiscală găsită de asistent (căutare pe internet): rezumatul ei, sursa și modificările de cote propuse.
    Contabilul o citește și o acceptă — abia atunci cotele propuse intră în `tax_rates` (cu trimitere la noutate)."""

    __tablename__ = "legal_updates"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_legal_updates_fingerprint"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    fingerprint: Mapped[str] = mapped_column(String)  # titlul normalizat + sursa: aceeași noutate nu se adaugă de două ori
    title: Mapped[str] = mapped_column(String)
    summary: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String)  # tva | salarii | impozit_venit | taxe_locale | raportare | altele
    effective_from: Mapped[date | None] = mapped_column(Date)
    source_url: Mapped[str | None] = mapped_column(String)
    source_title: Mapped[str | None] = mapped_column(String)
    proposed: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))  # [{code, applies_to, value, valid_from}]
    status: Mapped[str] = mapped_column(String, server_default=text("'new'"))  # new | accepted | dismissed
    found_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), server_default=text("now()"))
    found_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
