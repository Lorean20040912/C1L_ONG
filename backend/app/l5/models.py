"""Lotul L5 „Salariu și cadre” (cap. 9 din ghidul 1C): parametri de contabilizare, cadre, absențe,
popriri, proiect salarial, conturi personale și borderouri de plată."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

_ID = dict(primary_key=True, server_default=text("gen_random_uuid()"))
_ORG = "organizations.id"


class AccountingParam(Base):
    """9.2 Parametrii de contabilizare a salariului: contul de cheltuială și metoda, istoric, pe
    organizație / subdiviziune / angajat / tip de calcul (prioritate: tip → angajat → subdiviziune → organizație)."""

    __tablename__ = "l5_accounting_params"
    __table_args__ = (UniqueConstraint("organization_id", "scope", "ref_key", "valid_from", name="uq_l5_acc_param"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    scope: Mapped[str] = mapped_column(String)  # income_type / person / department / organization
    ref_key: Mapped[str] = mapped_column(String, server_default=text("''"))
    valid_from: Mapped[date] = mapped_column(Date)
    expense_account: Mapped[str] = mapped_column(String)  # cod cont (ex. 713, 716, 7161)
    method: Mapped[str] = mapped_column(String, default="accrual", server_default=text("'accrual'"))  # accrual (la calcul) / cash (la plată)
    cost_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cost_items.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    note: Mapped[str | None] = mapped_column(String)


class HrOrder(Base):
    """9.3 Cadre: ordin de angajare / transfer / concediere (intern, extern)."""

    __tablename__ = "l5_hr_orders"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    kind: Mapped[str] = mapped_column(String)  # hire / transfer / dismissal
    number: Mapped[str | None] = mapped_column(String)
    order_date: Mapped[date] = mapped_column(Date)
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    contract_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("contracts.id"))  # contractul afectat
    new_contract_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("contracts.id"))  # creat la angajare/transfer
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    position: Mapped[str | None] = mapped_column(String)
    gross_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    cumul_kind: Mapped[str | None] = mapped_column(String)  # baza / intern / extern
    reason: Mapped[str | None] = mapped_column(String)
    unused_leave_days: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    leave_compensation: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class Absence(Base):
    """9.4.1–9.4.3: foaie de boală, concediu, ajutor material (documente de calcul suplimentar)."""

    __tablename__ = "l5_absences"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    kind: Mapped[str] = mapped_column(String)  # sick / vacation / unpaid / material_aid
    number: Mapped[str | None] = mapped_column(String)
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contracts.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    calendar_days: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    base_total: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))  # venit luat în calculul mediei
    base_days: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    avg_daily: Mapped[Decimal | None] = mapped_column(Numeric(15, 4))
    percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))  # boală: % din media zilnică (după stagiu)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))  # total calculat
    employer_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))  # suportat de angajator
    cnas_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))  # suportat de CNAS
    details: Mapped[dict | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(String)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class AbsenceMonth(Base):
    """Repartizarea absenței pe luni: zile lucrătoare scoase din pontaj și suma de adăugat în brut."""

    __tablename__ = "l5_absence_months"
    __table_args__ = (UniqueConstraint("absence_id", "year", "month", name="uq_l5_absence_month"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    absence_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("l5_absences.id", ondelete="CASCADE"))
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contracts.id"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    working_days: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    extra_gross: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))  # adaos în brut (angajator)
    cnas_benefit: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))  # plătit de CNAS


class Garnishment(Base):
    """9.4.4 Foaie executivă (poprire): procent din net sau sumă fixă, cu plafon și total de reținut."""

    __tablename__ = "l5_garnishments"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    number: Mapped[str | None] = mapped_column(String)
    issuer: Mapped[str | None] = mapped_column(String)  # executor judecătoresc / instanța
    kind: Mapped[str] = mapped_column(String, default="debt", server_default=text("'debt'"))  # alimony / debt / fine
    method: Mapped[str] = mapped_column(String)  # percent / fixed
    value: Mapped[Decimal] = mapped_column(Numeric(15, 2))  # % din net sau suma lunară
    max_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(50), server_default=text("50"))
    total_limit: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))  # datoria totală de reținut
    withheld: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=Decimal(0), server_default=text("0"))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    beneficiary_name: Mapped[str | None] = mapped_column(String)
    beneficiary_iban: Mapped[str | None] = mapped_column(String)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))


class SalaryProject(Base):
    """9.7.1 Proiect salarial (acord cu banca): cont curent al organizației, bancă, format de fișier, comision."""

    __tablename__ = "l5_salary_projects"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_l5_salary_project"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    name: Mapped[str] = mapped_column(String)
    bank_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bank_accounts.id"))
    agreement_number: Mapped[str | None] = mapped_column(String)
    agreement_date: Mapped[date | None] = mapped_column(Date)
    commission_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    file_format: Mapped[str] = mapped_column(String, default="csv", server_default=text("'csv'"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))


class PersonAccount(Base):
    """9.7.2 Contul personal (card) al angajatului în proiectul salarial."""

    __tablename__ = "l5_person_accounts"
    __table_args__ = (UniqueConstraint("project_id", "person_id", name="uq_l5_person_account"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("l5_salary_projects.id", ondelete="CASCADE"))
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    iban: Mapped[str] = mapped_column(String)
    card_number: Mapped[str | None] = mapped_column(String)
    opened_on: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))


class PaySheet(Base):
    """Borderou de plată a salariilor: casierie (cash) sau bancă (bank). Documentul contabil se creează la înregistrare."""

    __tablename__ = "l5_pay_sheets"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    kind: Mapped[str] = mapped_column(String)  # cash / bank
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    number: Mapped[str | None] = mapped_column(String)
    sheet_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String, default="draft", server_default=text("'draft'"))  # draft / issued / paid / closed
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("l5_salary_projects.id"))
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("bank_accounts.id"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    total: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    note: Mapped[str | None] = mapped_column(String)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class PaySheetLine(Base):
    __tablename__ = "l5_pay_sheet_lines"

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    sheet_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("l5_pay_sheets.id", ondelete="CASCADE"))
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    net: Mapped[Decimal] = mapped_column(Numeric(15, 2))  # net calculat (sumă din state)
    garnishment: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    garnishment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("l5_garnishments.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))  # de plătit = net − poprire − deja plătit
    status: Mapped[str] = mapped_column(String, default="pending", server_default=text("'pending'"))  # pending / paid / deposited
    iban: Mapped[str | None] = mapped_column(String)
    paid_date: Mapped[date | None] = mapped_column(Date)
    payment_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))


class PdConsent(Base):
    """Acordul subiectului la prelucrarea datelor personale (1C СогласиеНаОбработкуПерсональныхДанных) și retragerea lui
    (ОтзывСогласия...). Fără termen de valabilitate — acord pe termen nelimitat."""

    __tablename__ = "l5_pd_consents"
    __table_args__ = (Index("ix_l5_pd_consents_org", "organization_id", "person_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, **_ID)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(_ORG))
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    number: Mapped[str | None] = mapped_column(String)
    received_date: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    responsible: Mapped[str | None] = mapped_column(String)
    operator_address: Mapped[str | None] = mapped_column(String)
    subject_address: Mapped[str | None] = mapped_column(String)
    id_document_enc: Mapped[str | None] = mapped_column(String)  # datele buletinului (conțin IDNP) — criptate ca idnp_enc
    revoked_date: Mapped[date | None] = mapped_column(Date)
    comment: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
