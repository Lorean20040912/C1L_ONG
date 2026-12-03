"""Lotul L2b: regimul TVA al livrărilor, alimentarea registrului TVA, e-Factura pentru documentele L2 de vânzare."""

from tests.test_l2 import Api, L, firm  # noqa: F401  (fixture reutilizat)
import pytest
from tests.conftest import auth_headers


@pytest.fixture
def api(client, firm):  # noqa: F811
    return Api(client, firm)


def test_regim_tva_fara_drept_de_deducere_cere_cota_zero(api, firm):
    r = api.doc("multi_service_sale", [L("Cotizație", "100.00", vat_rate="20", vat_regime="exempt", counterparty_id=str(firm["cli"].id))], cp=None)
    assert r.status_code == 422
    r = api.doc("multi_service_sale", [L("Cotizație", "100.00", vat_regime="exempt", counterparty_id=str(firm["cli"].id))], cp=None)
    assert r.status_code == 201
    assert r.json()["lines"][0]["vat_regime"] == "exempt"


def test_regim_tva_doar_la_vanzari(api):
    r = api.doc("supplier_return", [L("x", "100.00", vat_regime="exempt")])
    assert r.status_code == 422


def test_regim_tva_pe_factura_emisa(client, firm):
    h = auth_headers(firm["user"])
    sales = f"/organizations/{firm['org'].id}/sales/invoices"
    base = dict(doc_date="2026-11-05", counterparty_id=str(firm["cli"].id))
    bad = client.post(sales, headers=h, json={**base, "lines": [dict(description="x", amount="100.00", vat_rate="20", vat_regime="exempt")]})
    assert bad.status_code == 422
    ok = client.post(sales, headers=h, json={**base, "lines": [dict(description="Cotizație", amount="100.00", vat_regime="exempt")]})
    assert ok.status_code == 201, ok.text
    assert ok.json()["lines"][0]["vat_regime"] == "exempt"
    did = ok.json()["document_id"]
    assert client.post(f"{sales}/{did}/post", headers=h).status_code == 200
    cn = client.post(f"{sales}/{did}/credit-note", headers=h, json=dict(doc_date="2026-11-12"))
    assert cn.status_code == 201 and cn.json()["lines"][0]["vat_regime"] == "exempt"
