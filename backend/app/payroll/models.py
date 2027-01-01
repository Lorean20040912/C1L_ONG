"""Personal și salarizare (database/schema.dbml, secțiunea „Personal și salarizare”).

Persoana aparține organizației; contractele, scutirile și finanțarea țin de
persoană / contract, deci izolarea pe organizație se face prin `persons`.
Calculul se face PE CONTRACT (ToR F3.2): rezultatele lunii stau înghețate în
`payroll_entries`, cu cotele folosite în `calc_details`.
"""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.enums import ContractType, contract_type


class Person(Base):
    __tablename__ = "persons"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    full_name: Mapped[str] = mapped_column(String)
    idnp_enc: Mapped[str] = mapped_column(String)
    birth_date: Mapped[date | None] = mapped_column(Date)
    cpas: Mapped[str | None] = mapped_column(String)
    gender: Mapped[str | None] = mapped_column(String(1))  # F / M — pentru rândurile „Femei” din M3
    tab_number: Mapped[str | None] = mapped_column(String)  # numărul tabelar (ca în 1C), unic în organizație

    __table_args__ = (Index("uq_persons_org_tab_number", "organization_id", "tab_number", unique=True),)


class WorkSchedule(Base):
    """Graficul de lucru: „weekly” — norma săptămânală se împarte singură pe primele N zile ale săptămânii;
    „manual” — orele fiecărei zile a săptămânii (luni..duminică). Sărbătorile legale sunt zile libere dacă se ține cont de ele."""

    __tablename__ = "work_schedules"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(String)
    mode: Mapped[str] = mapped_column(String, default="weekly", server_default=text("'weekly'"))
    week_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(40), server_default=text("40"))
    days_per_week: Mapped[int] = mapped_column(Integer, default=5, server_default=text("5"))
    day_hours: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    consider_holidays: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))


class Contract(Base):
    """CIM sau contract civil; `gross_amount` = salariul lunar / onorariul lunar."""

    __tablename__ = "contracts"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    type: Mapped[ContractType] = mapped_column(contract_type)
    is_main_job: Mapped[bool | None] = mapped_column(Boolean, server_default=text("false"))
    # baza = loc de muncă de bază; intern = cumul intern (același angajator); extern = cumul extern
    # (alt angajator, scutirea se aplică acolo); NULL la contractul civil
    cumul_kind: Mapped[str | None] = mapped_column(String)
    external_employer: Mapped[str | None] = mapped_column(String)  # angajatorul de bază la cumul extern (denumire / IDNO)
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    special_function_code: Mapped[str | None] = mapped_column(String)
    number: Mapped[str | None] = mapped_column(String)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    # gross = `gross_amount` e brutul; total = brut + CNAS angajator (salariul total din bugetul grantului)
    amount_basis: Mapped[str] = mapped_column(String, server_default=text("'gross'"), default="gross")
    # salariu în valută (L5): curs BNM la ultima zi a lunii × suma în valută = brutul lunii în MDL
    salary_currency: Mapped[str | None] = mapped_column(String(3))
    salary_currency_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    position: Mapped[str | None] = mapped_column(String)
    # norma de lucru (1 = normă întreagă, 0,6 = 4,8 ore pe zi): ore pe zi în pontaj = 8 × normă × cota proiectului
    work_rate: Mapped[Decimal] = mapped_column(Numeric(5, 4), server_default=text("1"), default=Decimal(1))
    # graficul de lucru (ca „Графики работы сотрудников” din 1C); gol = luni–vineri, 8 × normă ore pe zi
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("work_schedules.id"))
    # acord adițional la un CIM (de ex. cumul intern pe alt proiect)
    parent_contract_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("contracts.id"))
    # la cumul intern: scutirile persoanei micșorează impozitul acestui contract (nu al celui de bază)
    exemption_carrier: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    # salariu fix după buget: concediul se plătește din salariul lunii (brutul lunii rămâne cel din contract)
    fixed_salary: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    # contract civil plătit ca „plată pentru servicii” (doar impozitul reținut, fără CNAS / CNAM) din această dată;
    # gol = prin calculul salariului (CNAS + CNAM + impozit), ca până acum
    services_from: Mapped[date | None] = mapped_column(Date)
    # patenta de întreprinzător a prestatorului (calea fără rețineri): după `patent_valid_to` actele nu se mai pot plăti așa
    patent_number: Mapped[str | None] = mapped_column(String(40))
    patent_valid_to: Mapped[date | None] = mapped_column(Date)

    person: Mapped[Person] = relationship()
    funding: Mapped[list["ContractFunding"]] = relationship(
        back_populates="contract", cascade="all, delete-orphan", order_by="ContractFunding.valid_from"
    )
    exemptions: Mapped[list["ExemptionClaim"]] = relationship(
        back_populates="contract", cascade="all, delete-orphan", order_by="ExemptionClaim.valid_from"
    )


class ContractDocument(Base):
    """Un document al contractului (act de recepție, acord adițional): doar originalul, fără înregistrări."""

    __tablename__ = "contract_documents"
    __table_args__ = (Index("ix_contract_documents_document", "document_id", unique=True),)  # un document aparține unui singur contract

    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)


class ExemptionClaim(Base):
    """Cererea de scutire (personală / majorată / soț-soție / persoane întreținute, cu sau fără dizabilități) — doar la CIM de bază."""

    __tablename__ = "exemption_claims"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String)
    dependents_count: Mapped[int | None] = mapped_column(Integer, server_default=text("0"))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    # kind = spouse: soțul/soția beneficiază de scutire personală (atunci scutirea pentru soț/soție nu se acordă)
    spouse_has_exemption: Mapped[bool | None] = mapped_column(Boolean, server_default=text("false"))
    # venitul anual declarat al persoanei întreținute / al soțului (fără alocațiile de stat pentru dizabilități)
    dependent_income: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))

    contract: Mapped[Contract] = relationship(back_populates="exemptions")


class ContractFunding(Base):
    """Repartizarea contractului pe granturi / linii de buget (suma cotelor ≤ 100%)."""

    __tablename__ = "contract_funding"
    __table_args__ = (CheckConstraint("share_percent > 0 AND share_percent <= 100", name="ck_contract_funding_share"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"))
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    cnas_budget_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("budget_lines.id", ondelete="SET NULL")
    )  # CNAS angajator pe altă linie
    share_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)

    contract: Mapped[Contract] = relationship(back_populates="funding")


class PayrollPeriod(Base):
    __tablename__ = "payroll_periods"
    __table_args__ = (UniqueConstraint("organization_id", "year", "month"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    is_closed: Mapped[bool | None] = mapped_column(Boolean, server_default=text("false"))
    paid_on: Mapped[date | None] = mapped_column(Date)  # data plății salariului lunii (gol = luna următoare)


class PayrollEntry(Base):
    """Rezultatul înghețat al calculului pe un contract într-o lună."""

    __tablename__ = "payroll_entries"
    __table_args__ = (UniqueConstraint("period_id", "contract_id", name="uq_payroll_entries_period_contract"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    period_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("payroll_periods.id"))
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contracts.id"))
    income_code: Mapped[str] = mapped_column(String)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    insured_category: Mapped[str | None] = mapped_column(String)
    cnas_tariff: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    cnas_base: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    sick_benefit: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), server_default=text("0"))
    gross: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    personal_exemption: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), server_default=text("0"))
    dependents_exemption: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), server_default=text("0"))
    taxable_income: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    income_tax: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    cnam_employee: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    cnas_employer: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    net: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    calc_details: Mapped[dict | None] = mapped_column(JSONB)
    # data reală a plății rândului (îndreptarea către plată); gol = data plății lunii sau luna următoare
    paid_on: Mapped[date | None] = mapped_column(Date)


class PayrollInput(Base):
    """Datele lunii pe contract: pontajul (zile lucrate, CIM) și indemnizația de boală (CNAS, Tabelul 2 c10).

    Izolarea pe organizație se face prin contract → persoană. Valorile se aplică la (re)calculul lunii.
    """

    __tablename__ = "payroll_inputs"
    __table_args__ = (
        UniqueConstraint("contract_id", "year", "month", name="uq_payroll_inputs_contract_month"),
        CheckConstraint("worked_days IS NULL OR worked_days >= 0", name="ck_payroll_inputs_days"),
        CheckConstraint("sick_benefit >= 0", name="ck_payroll_inputs_sick"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    contract_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    worked_days: Mapped[int | None] = mapped_column(Integer)  # gol = toate zilele lucrătoare ale perioadei contractului
    sick_benefit: Mapped[Decimal] = mapped_column(Numeric(15, 2), server_default=text("0"))
    # contract civil: suma din actul de primire a serviciilor pe lună (ca suma contractului: brut sau total cu CAS);
    # gol = suma lunară din contract, 0 = fără plată în lună
    act_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))


class IndividualPayment(Base):
    """„Plată către persoană fizică” (chirie FOL, arendă PLs, servicii PL, donație DON pf...)."""

    __tablename__ = "individual_payments"

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("persons.id"))
    payment_kind: Mapped[str] = mapped_column(String)
    income_code: Mapped[str] = mapped_column(String)
    accrual_date: Mapped[date] = mapped_column(Date)
    payment_date: Mapped[date | None] = mapped_column(Date)
    gross: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    tax_rate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tax_rates.id"))
    income_tax: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), server_default=text("0"))
    net: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    cost_item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cost_items.id"))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))
    budget_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("budget_lines.id"))
    contract_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("contracts.id"))  # contractul de prestări servicii


class Timesheet(Base):
    """Pontajul lunii (tabelul de evidență a timpului de lucru, ca „Табель” din 1C).

    `rows` = [{contract_id, hours_per_day, cells: [{"c": "Я", "h": 8}, ...]}] câte o celulă pe zi a lunii.
    La validare zilele lucrate (Я, К) trec în `payroll_inputs.worked_days`, de unde le ia calculul salariului.
    """

    __tablename__ = "timesheets"
    __table_args__ = (Index("ix_timesheets_org_month", "organization_id", "year", "month"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    doc_number: Mapped[str | None] = mapped_column(String)
    doc_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String, default="draft", server_default=text("'draft'"))  # draft / validated
    period_kind: Mapped[str] = mapped_column(String, default="month", server_default=text("'month'"))  # month / first_half / second_half / custom
    period_from: Mapped[date] = mapped_column(Date)
    period_to: Mapped[date] = mapped_column(Date)
    grant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grants.id"))  # proiectul (subdiviziunea din 1C)
    approver_name: Mapped[str | None] = mapped_column(String)
    approver_position: Mapped[str | None] = mapped_column(String)
    comment: Mapped[str | None] = mapped_column(String)
    rows: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
