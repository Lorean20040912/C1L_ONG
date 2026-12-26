"""Copia locală a registrelor publice (date deschise, dataset.gov.md), comună tuturor bazelor."""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class RegistryCompany(Base):
    """O unitate de drept: din RSUD (ASP) și, pentru TVA, din listele SFS."""

    __tablename__ = "registry_companies"

    idno: Mapped[str] = mapped_column(String(13), primary_key=True)
    name: Mapped[str] = mapped_column(String)
    legal_form: Mapped[str | None] = mapped_column(String)
    address: Mapped[str | None] = mapped_column(String)
    cuatm: Mapped[str | None] = mapped_column(String)
    director: Mapped[str | None] = mapped_column(String)
    caem: Mapped[str | None] = mapped_column(String)  # genurile de activitate nelicențiate (coduri), cum le dă ASP
    registered_on: Mapped[date | None] = mapped_column(Date)
    liquidated_on: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str | None] = mapped_column(String)  # rsud / rson / sfs_tva
    vat_name: Mapped[str | None] = mapped_column(String)  # denumirea din lista SFS a plătitorilor TVA
    vat_registered_on: Mapped[date | None] = mapped_column(Date)
    vat_cancelled_on: Mapped[date | None] = mapped_column(Date)


class RegistryImport(Base):
    """Ce fișier s-a încărcat ultima dată, pe tip de sursă (data la care sunt valabile datele)."""

    __tablename__ = "registry_imports"

    kind: Mapped[str] = mapped_column(String, primary_key=True)  # rsud / rson / vat_payers / vat_cancelled
    resource: Mapped[str] = mapped_column(String)
    as_of: Mapped[date | None] = mapped_column(Date)
    rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
