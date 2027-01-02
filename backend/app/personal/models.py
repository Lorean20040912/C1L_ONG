"""Mementoul personal „salariul meu: luat / neluat” — al utilizatorului, nu al organizației: îl vede doar el."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class SalaryWatch(Base):
    """Firma la care utilizatorul își urmărește salariul (suma obișnuită și ziua de plată)."""

    __tablename__ = "personal_salary_watch"
    __table_args__ = (
        UniqueConstraint("user_id", "organization_id", name="uq_personal_salary_watch"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    pay_day: Mapped[int | None] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class SalaryMark(Base):
    """Luna în care salariul a fost luat (sau marcat ca neluat după o corectare)."""

    __tablename__ = "personal_salary_marks"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "organization_id",
            "year",
            "month",
            name="uq_personal_salary_mark",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    taken: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    taken_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
