import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class FixedAsset(Base):
    """Fișa mijlocului fix; se creează automat din rândul facturii (line_kind = fixed_asset)."""

    __tablename__ = "fixed_assets"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    inventory_no: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    initial_cost: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    residual_value: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), server_default=text("0"))
    useful_life_months: Mapped[int | None] = mapped_column(Integer)
    depreciation_method: Mapped[str | None] = mapped_column(String, server_default=text("'linear'"))
    asset_group: Mapped[str | None] = mapped_column(String)
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    depreciation_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    expense_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    commissioning_date: Mapped[date | None] = mapped_column(Date)
    depreciation_start: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str | None] = mapped_column(String, server_default=text("'in_use'"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    # fonduri fixe cu fond de imobilizări (lotul ffx): norma anuală de amortizare, finanțatorul, contul investiției (121.3)
    depreciation_rate: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    funder_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("funders.id"))
    invest_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    fund_managed: Mapped[bool | None] = mapped_column(Boolean, server_default=text("false"))
    # lotul l4: directorul MF / ANM
    asset_kind: Mapped[str | None] = mapped_column(String, server_default=text("'mf'"))  # mf / anm
    asset_stage: Mapped[str | None] = mapped_column(String, server_default=text("'asset'"))  # asset / equipment / construction
    asset_code: Mapped[str | None] = mapped_column(String)  # codul din clasificator (clasă / grupă)
    tax_useful_life_months: Mapped[int | None] = mapped_column(Integer)  # durata în scopuri fiscale, dacă diferă
    responsible_person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("persons.id"))
    location: Mapped[str | None] = mapped_column(String)
    serial_no: Mapped[str | None] = mapped_column(String)
    manufacture_year: Mapped[int | None] = mapped_column(Integer)
    acquired_date: Mapped[date | None] = mapped_column(Date)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id"))
    modernization_total: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), server_default=text("0"))
    total_output: Mapped[Decimal | None] = mapped_column(Numeric(15, 3))  # volumul total de producție (metoda pe unități)
    output_unit: Mapped[str | None] = mapped_column(String)
    acceleration_factor: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))  # soldul degresiv (1C КоэффициентУскорения)
    installed_into_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fixed_assets.id"))
