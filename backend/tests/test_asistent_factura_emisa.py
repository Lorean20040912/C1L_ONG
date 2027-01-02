"""Asistentul propune o factură emisă nouă: clientul după denumire, suma din cantitate × preț, ciorna creată la „Aplică”."""

import pytest

from app.assistant.actions import ActionError, apply, propose
from app.auth.deps import OrgContext
from app.core.enums import UserRole
from app.sales.models import SalesInvoice
from tests.test_sales import firm  # noqa: F401


def test_propunere_si_creare_factura_emisa(db, firm):  # noqa: F811
    ctx = OrgContext(organization_id=firm["org"].id, user=firm["user"], role=UserRole.chief_accountant)
    a = {"client": "srl client", "doc_date": "2026-11-10", "lines": [{"description": "Masă", "quantity": 2, "unit_price": 1500, "vat_rate": 20}]}
    p = propose(db, ctx, "propose_sales_invoice", a)
    assert "SRL Client" in p["summary"] and "3600.00" in p["summary"]
    assert db.query(SalesInvoice).count() == 0  # propunerea nu scrie nimic
    done = apply(db, ctx, "propose_sales_invoice", p["payload"])
    assert "ciornă" in done["done"]
    inv = db.query(SalesInvoice).one()
    assert inv.lines[0].amount == 3000 and inv.status == "active"
    with pytest.raises(ActionError, match="mai mulți clienți"):
        propose(db, ctx, "propose_sales_invoice", {"client": "client", "lines": [{"description": "x", "amount": 10}]})
    with pytest.raises(ActionError, match="Nu am găsit"):
        propose(db, ctx, "propose_sales_invoice", {"client": "Inexistent", "lines": [{"description": "x", "amount": 10}]})
    with pytest.raises(ActionError, match="cota TVA 15"):
        propose(db, ctx, "propose_sales_invoice", {"client": "SRL Client", "lines": [{"description": "x", "amount": 10, "vat_rate": 15}]})
    with pytest.raises(ActionError, match="lipsește suma"):
        propose(db, ctx, "propose_sales_invoice", {"client": "SRL Client", "lines": [{"description": "x"}]})


def test_cota_tva_dupa_firma(db, firm):  # noqa: F811
    ctx = OrgContext(organization_id=firm["org"].id, user=firm["user"], role=UserRole.chief_accountant)
    one = {"client": "SRL Client", "doc_date": "2026-11-10", "lines": [{"description": "Masă", "amount": 1000}]}
    assert "TVA 20" in propose(db, ctx, "propose_sales_invoice", one)["summary"]  # plătitor, cota nespusă → standard
    firm["org"].vat_payer_from = None
    db.flush()
    assert "TVA 0" in propose(db, ctx, "propose_sales_invoice", one)["summary"]
    with pytest.raises(ActionError, match="nu este plătitoare"):
        propose(db, ctx, "propose_sales_invoice", {**one, "lines": [{"description": "Masă", "amount": 1000, "vat_rate": 20}]})
