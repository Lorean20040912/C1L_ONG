"""Punctul de intrare al API-ului ContaHub."""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.audit.router import router as audit_router
from app.assistant.router import router as assistant_router
from app.auth.members_router import router as members_router
from app.auth.router import router as auth_router
from app.auth.security_router import router as security_router
from app.bank.router import router as bank_router
from app.cashfin.router import router as cashfin_router
from app.cashfin.moneydocs import router as moneydocs_router
from app.catalogs.router import router as catalogs_router
from app.core.config import get_settings
from app.core.db import assert_rls_role, get_db
from app.documents.invoices_router import router as invoices_router
from app.documents.payments_router import router as payments_router
from app.documents.router import router as documents_router
from app.efactura.router import router as efactura_router
from app.features.router import router as features_router
from app.fix6.router import router as fix6_router
from app.donor_reports.router import router as donor_reports_router
from app.ffx.router import router as ffx_router
from app.mf.router import router as mf_router
from app.nko.router import router as nko_router
from app.fix8.check import router as accounting_check_router
from app.fix8.ledger import router as ledger_router
from app.fix8.vat import router as vat_router
from app.sales.reports import router as sales_reports_router
from app.sales.router import router as sales_router
from app.treasury.reports import router as treasury_reports_router
from app.treasury.settlements import router as treasury_settlements_router
from app.treasury.router import router as treasury_router
from app.fix6.scans import router as scans_router
from app.fix6.donor_package import router as donor_package_router
from app.l7.dashboard import router as l7_dashboard_router
from app.personal.router import router as personal_router
from app.l7.obligations import router as l7_obligations_router
from app.l7.regulated import router as l7_regulated_router
from app.l7.router import router as l7_router
from app.localtax.router import router as localtax_router
from app.grants.admin_router import router as grants_admin_router
from app.grants.cost_budgets import router as cost_budgets_router
from app.depozit.cost_report import router as production_cost_router
from app.payroll.month_flow import router as payroll_month_router
from app.sales.matching import router as receipt_matching_router
from app.feedback.router import router as feedback_router
from app.grants.advanced_router import router as grants_advanced_router
from app.grants.transfer_router import router as grants_transfer_router
from app.grants.allocation_router import router as allocation_router
from app.grants.distribution import router as distribution_router
from app.grants.router import router as grants_router
from app.individual_payments.router import router as individual_payments_router
from app.individual_payments.services_router import router as service_contracts_router
from app.donations.router import router as donations_router
from app.payroll.cpas import router as cpas_router
from app.storage.arrange_router import router as arrange_router
from app.month_close.router import router as month_close_router
from app.onec_import.router import router as onec_import_router
from app.payroll.router import router as payroll_router
from app.payroll.timesheet import router as timesheet_router
from app.payroll.printforms import router as printforms_router
from app.payroll.hrprints import router as hrprints_router
from app.payroll.hrdocx import router as hrdocx_router
from app.payroll.docxforms import router as docxforms_router
from app.payroll.xlsxforms import router as xlsxforms_router
from app.payroll.schedule import router as schedule_router
from app.posting.admin_router import router as accounting_admin_router
from app.posting.router import router as posting_router
from app.regulated.router import router as regulated_router
from app.regulated.settings_router import router as regulated_settings_router
from app.reports.accounts_router import router as account_reports_router
from app.reports.router import router as reports_router
from app.posting.rules_router import router as rules_router
from app.simple_ledger.router import router as simple_ledger_router
from app.gt.router import router as gt_router
from app.notifications.calendar_router import router as calendar_events_router
from app.notifications.router import router as notifications_router
from app.tasks.router import router as tasks_router
from app.workspaces.router import router as workspaces_router

@asynccontextmanager
async def lifespan(_: FastAPI):
    assert_rls_role()
    yield


app = FastAPI(title="ContaHub API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from app.activity_kinds.router import router as activity_kinds_router  # noqa: E402

app.include_router(activity_kinds_router)
from app.stocks.router import router as stocks_router  # noqa: E402

app.include_router(stocks_router)
app.include_router(cost_budgets_router)
app.include_router(production_cost_router)
app.include_router(payroll_month_router)
app.include_router(receipt_matching_router)
app.include_router(feedback_router)
from app.depozit.router import router as depozit_router  # noqa: E402

app.include_router(depozit_router)
from app.verifications.router import router as verifications_router  # noqa: E402

app.include_router(verifications_router)
app.include_router(auth_router)
app.include_router(security_router)
app.include_router(catalogs_router)
app.include_router(workspaces_router)
app.include_router(features_router)
app.include_router(simple_ledger_router)
app.include_router(gt_router)
app.include_router(documents_router)
app.include_router(invoices_router)
app.include_router(payments_router)
app.include_router(posting_router)
app.include_router(rules_router)
app.include_router(grants_router)
app.include_router(month_close_router)
app.include_router(grants_admin_router)
app.include_router(grants_advanced_router)
app.include_router(grants_transfer_router)
app.include_router(allocation_router)
app.include_router(distribution_router)
app.include_router(accounting_admin_router)
app.include_router(members_router)
app.include_router(reports_router)
app.include_router(payroll_router)
app.include_router(timesheet_router)
app.include_router(printforms_router)
app.include_router(hrprints_router)
app.include_router(hrdocx_router)
app.include_router(docxforms_router)
app.include_router(xlsxforms_router)
app.include_router(schedule_router)
app.include_router(individual_payments_router)
app.include_router(service_contracts_router)
app.include_router(donations_router)
app.include_router(cpas_router)
app.include_router(arrange_router)
app.include_router(account_reports_router)
app.include_router(regulated_router)
app.include_router(regulated_settings_router)
app.include_router(bank_router)
app.include_router(audit_router)
app.include_router(tasks_router)
app.include_router(notifications_router)
app.include_router(calendar_events_router)
app.include_router(onec_import_router)
app.include_router(efactura_router)
app.include_router(assistant_router)
app.include_router(fix6_router)
from app.ai.intake import router as intake_router  # noqa: E402

app.include_router(intake_router)
app.include_router(donor_reports_router)
app.include_router(ffx_router)
app.include_router(mf_router)
app.include_router(nko_router)
from app.l6.router import router as l6_router  # noqa: E402

app.include_router(l6_router)
from app.l5.router import router as l5_router  # noqa: E402

app.include_router(l5_router)
app.include_router(vat_router)
app.include_router(ledger_router)
app.include_router(sales_router)
app.include_router(sales_reports_router)
app.include_router(accounting_check_router)
app.include_router(treasury_router)
app.include_router(cashfin_router)
app.include_router(moneydocs_router)
app.include_router(treasury_reports_router)
app.include_router(treasury_settlements_router)
app.include_router(scans_router)
from app.l2.router import router as l2_router  # noqa: E402

app.include_router(l2_router)
app.include_router(donor_package_router)
app.include_router(l7_router)
app.include_router(localtax_router)
app.include_router(l7_regulated_router)
app.include_router(l7_obligations_router)
app.include_router(l7_dashboard_router)

from app.service_admin.ledger_setup_router import router as l8_ledger_router  # noqa: E402
from app.service_admin.org_router import router as l8_org_router  # noqa: E402

app.include_router(l8_org_router)
app.include_router(l8_ledger_router)

from app.service_admin.extras_router import router as l8_extras_router  # noqa: E402
from app.service_admin.service_router import router as l8_service_router  # noqa: E402

app.include_router(l8_extras_router)
app.include_router(l8_service_router)

from app.storage.router import oauth_router as storage_oauth_router  # noqa: E402
from app.storage.router import router as storage_router  # noqa: E402
from app.storage.drive_router import router as drive_router  # noqa: E402
from app.invoices_hub import router as invoice_hub_router  # noqa: E402
from app.doc_hub import router as doc_hub_router  # noqa: E402

app.include_router(storage_router)
app.include_router(drive_router)
app.include_router(invoice_hub_router)
app.include_router(doc_hub_router)
app.include_router(storage_oauth_router)


@app.get("/health", tags=["sistem"])
def health(db: Session = Depends(get_db)) -> dict:
    """Starea serviciului și a conexiunii la baza de date."""
    try:
        db.execute(text("SELECT 1"))
        database = "ok"
    except Exception:  # noqa: BLE001 — /health nu are voie să cadă
        database = "indisponibilă"
    return {"status": "ok" if database == "ok" else "degradat", "database": database}

from app.autopost.router import router as autopost_router  # noqa: E402

app.include_router(autopost_router)
from app.itpark.router import router as itpark_router  # noqa: E402

app.include_router(itpark_router)
from app.registry.router import router as registry_router  # noqa: E402

app.include_router(registry_router)

from app.taxes.news import router as legal_updates_router  # noqa: E402

app.include_router(legal_updates_router)
app.include_router(personal_router)
