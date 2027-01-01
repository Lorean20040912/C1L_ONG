"""Importă toate modelele, ca SQLAlchemy și Alembic să vadă întreaga schemă."""

from app.assistant.models import AiConversation, AiMessage
from app.activity_kinds.models import ActivityKind
from app.depozit.models import DepAsset, DepDoc, DepLine, ItemGroup, ItemPrice, PriceType, Settings as DepSettings, Warehouse  # noqa: F401
from app.stocks.models import ItemMatchRule, StockDoc, StockDocLine, StockItem, VerificationSettings
from app.audit.models import AuditLog
from app.service_admin.models import *  # noqa: F401,F403 — lotul L8
from app.bank.models import BankAccount, BankFormat, BankImport, BankTransaction, ExchangeRate, PaymentBatch
from app.auth.models import OrganizationMember, User, UserBackupCode
from app.catalogs.models import Account, AccountAnalytics, Counterparty, Department
from app.documents.models import Document, Invoice, InvoiceLine, PaymentOrder, PaymentOrderLine
from app.features.models import CoaTemplate, Feature, OrganizationFeature, OrganizationTaxRegime
from app.treasury.models import TreasuryDoc, TreasuryDocLine  # noqa: F401
from app.cashfin.models import CashFlowItem, Currency, FiscalRegister, FiscalReport, MoneyDocMovement, MoneyDocType  # noqa: F401
from app.sales.models import SalesInvoice, SalesInvoiceLine, SalesSettlement  # noqa: F401
from app.storage.models import StorageConnection, StoredFile  # noqa: F401
from app.fix6.models import DocumentSource, FixedAssetEvent, PayrollCalcType, PeriodAdjustment, ScannedFile
from app.fixed_assets.models import FixedAsset
from app.nko.models import (  # noqa: F401
    BudgetLineRate, Closing537, Closing537Line, CostDistribution, CostDistributionLine, FundingAccrual,
    FundingAccrualLine, PayrollBudgetLine, ReportVariant,
)
from app.l2.models import CounterpartyAgreement, CounterpartyBankAccount, L2Document, L2DocumentLine, L2Settings  # noqa: F401
from app.l7.models import ObligationMark, ReportVariant  # noqa: F401
from app.localtax.models import LocalTaxObject  # noqa: F401
from app.ffx.models import FfxDocument, FfxDocumentLine, Funder  # noqa: F401
from app.l5.models import (  # noqa: F401
    AccountingParam, Absence, AbsenceMonth, Garnishment, HrOrder, PaySheet, PaySheetLine, PersonAccount, SalaryProject,
)
from app.l6.models import (  # noqa: F401
    ManualOperation,
    OperationTemplate,
    VatInvoice,
    VatSettlement,
    WriteoffItem,
    YearCloseRun,
)
from app.donations.models import Donation, DonationUse  # noqa: F401
from app.donor_reports.models import DonorReport, DonorReportFile, DonorReportRow  # noqa: F401
from app.grants.models import Allocation, BudgetLine, BudgetVersion, CostItem, Donor, Grant, GrantDonor, GrantTranche
from app.month_close.models import MonthCloseRun
from app.efactura.models import EfacturaApiSettings, EfacturaMessage
from app.onec_import.models import OnecIdMap, OnecImportRun, OpeningBalance
from app.payroll.models import (
    Contract,
    ContractFunding,
    ExemptionClaim,
    IndividualPayment,
    PayrollEntry,
    PayrollPeriod,
    Person,
)
from app.posting.models import (
    AccountingPeriod,
    AccountingPolicy,
    AccountTurnover,
    EntryLine,
    EntryLineAnalytics,
    PostingRule,
)
from app.regulated.models import OrganizationStats, ReportForm, ReportingCalendar, TaxReport
from app.simple_ledger.models import SimpleLedgerEntry, SimpleLedgerOverride  # noqa: F401
from app.gt.models import GtHarvest, GtMember  # noqa: F401
from app.notifications.models import (
    CalendarEvent,
    CalendarEventSubscription,
    CalendarEventType,
    Holiday,
    NotificationLog,
    NotificationPreference,
)
from app.tasks.models import Task, TaskTemplate
from app.taxes.models import LegalUpdate, TaxRate
from app.workspaces.models import Organization, Workspace

__all__ = [
    "ActivityKind",
    "StockDoc",
    "StockDocLine",
    "StockItem",
    "ItemMatchRule",
    "VerificationSettings",
    "AiConversation",
    "AiMessage",
    "Account",
    "AccountAnalytics",
    "AccountingPeriod",
    "AccountingPolicy",
    "AccountTurnover",
    "AuditLog",
    "BankAccount",
    "BankFormat",
    "BankImport",
    "BankTransaction",
    "BudgetLine",
    "CostItem",
    "Contract",
    "ContractFunding",
    "CoaTemplate",
    "Counterparty",
    "Department",
    "Document",
    "EfacturaApiSettings",
    "EfacturaMessage",
    "ExchangeRate",
    "EntryLine",
    "EntryLineAnalytics",
    "ExemptionClaim",
    "Feature",
    "DocumentSource",
    "FixedAsset",
    "FixedAssetEvent",
    "PayrollCalcType",
    "PeriodAdjustment",
    "ScannedFile",
    "StorageConnection",
    "StoredFile",
    "Grant",
    "GrantDonor",
    "GrantTranche",
    "Allocation",
    "BudgetVersion",
    "Donor",
    "IndividualPayment",
    "Invoice",
    "InvoiceLine",
    "MonthCloseRun",
    "OnecIdMap",
    "OnecImportRun",
    "OpeningBalance",
    "Organization",
    "OrganizationFeature",
    "OrganizationMember",
    "PaymentBatch",
    "OrganizationTaxRegime",
    "PaymentOrder",
    "PaymentOrderLine",
    "PayrollEntry",
    "PayrollPeriod",
    "Person",
    "OrganizationStats",
    "PostingRule",
    "ReportForm",
    "ReportingCalendar",
    "SimpleLedgerEntry",
    "TaxReport",
    "TaxRate",
    "LegalUpdate",
    "Task",
    "TaskTemplate",
    "CalendarEvent",
    "CalendarEventSubscription",
    "CalendarEventType",
    "Holiday",
    "NotificationLog",
    "NotificationPreference",
    "User",
    "UserBackupCode",
    "Workspace",
]
from app.mf.models import FaCatalogGroup, FaDocument, FaDocumentLine, FaOutput  # noqa: F401
from app.personal.models import SalaryMark, SalaryWatch  # noqa: F401
from app.autopost.models import PostingDecision, PostingRule  # noqa: F401
from app.registry.models import RegistryCompany, RegistryImport  # noqa: E402,F401
from app.feedback.models import Feedback  # noqa: F401
