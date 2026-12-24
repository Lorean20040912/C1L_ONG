"""Plăți de făcut: facturile primite neachitate → ordine de plată din contul ales, cu destinația completată. Date inventate."""

from decimal import Decimal

import pytest

from app.documents.payments_router import invoice_purpose
from tests.test_fixb_settlements import make_invoice
from tests.test_treasury import Api, ong  # noqa: F401


@pytest.fixture
def api(client, ong):  # noqa: F811
    return Api(client, ong)


def test_facturile_neachitate_devin_ordine(api, ong):
    f1 = make_invoice(api, ong, "F-10", "1000.00")
    f2 = make_invoice(api, ong, "F-11", "300.00")
    make_invoice(api, ong, "F-12", "50.00", post=False)  # neînregistrată: nu apare
    url = f"/organizations/{ong['org'].id}/payment-orders/to-pay"
    data = api.c.get(url, headers=api.h).json()
    assert {i["doc_number"] for i in data["invoices"]} == {"F-10", "F-11"} and Decimal(data["total"]) == 1300
    assert any(a["bank_account_id"] == str(ong["bank"].id) for a in data["accounts"])
    r = api.c.post(url, headers=api.h, json={"bank_account_id": str(ong["bank"].id), "doc_date": "2026-10-30",
                                             "items": [{"invoice_document_id": f1}, {"invoice_document_id": f2, "amount": "100.00"}]})  # fmt: skip
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["errors"] == [] and [p["amount"] for p in out["created"]] == ["1000.00", "100.00"]
    assert out["created"][0]["purpose"].startswith("Achitarea facturii F-10 din 05.10.2026")
    assert out["created"][0]["invoice_document_id"] == f1
    left = {i["doc_number"]: i["remaining"] for i in api.c.get(url, headers=api.h).json()["invoices"]}
    assert left == {"F-11": "200.00"}  # F-10 rezervată complet de ordinul pregătit
    pr = api.c.get(f"/organizations/{ong['org'].id}/payment-orders/{out['created'][0]['document_id']}/print", headers=api.h)
    assert pr.status_code == 200 and "ORDIN DE PLATĂ" in pr.text and "1 000,00" in pr.text and "Achitarea facturii F-10" in pr.text
    again = api.c.post(url, headers=api.h, json={"bank_account_id": str(ong["bank"].id), "doc_date": "2026-10-30",
                                                 "items": [{"invoice_document_id": f2, "amount": "500.00"}]}).json()  # fmt: skip
    assert again["created"] == [] and "restul de achitat este 200.00" in again["errors"][0]


def test_destinatia():
    from datetime import date

    assert invoice_purpose("AB", "123", date(2026, 3, 4), Decimal("20.00")) == "Achitarea facturii AB123 din 04.03.2026, inclusiv TVA 20.00 lei"
    assert invoice_purpose(None, None, None, Decimal(0)).endswith("fără TVA")


def test_buget_pe_articol_si_avertizare_la_plata(api, ong, db):
    from app.grants.models import CostItem

    item = CostItem(organization_id=ong["org"].id, name="Comunicații demo")
    db.add(item)
    db.flush()
    base = f"/organizations/{ong['org'].id}"
    body = {"doc_number": "F-20", "doc_date": "2026-10-05", "counterparty_id": str(ong["supplier"].id),
            "lines": [{"description": "Internet", "amount": "800.00", "line_kind": "service", "budget_line_id": str(ong["line"].id),
                       "cost_item_id": str(item.id)}]}  # fmt: skip
    r = api.c.post(f"{base}/invoices", json=body, headers=api.h)
    assert r.status_code == 201, r.text
    assert api.c.post(f"{base}/invoices/{r.json()['document_id']}/post", headers=api.h).status_code == 200
    rows = api.c.get(f"{base}/cost-budgets?year=2026", headers=api.h).json()
    row = next(x for x in rows if x["name"] == "Comunicații demo")
    assert row["spent"] == "800.00" and row["plan"] is None and not row["over"]
    put = api.c.put(f"{base}/cost-budgets", headers=api.h, json={"cost_item_id": str(item.id), "year": 2026, "amount": "500.00"})
    assert put.status_code == 200, put.text
    row = next(x for x in put.json() if x["name"] == "Comunicații demo")
    assert (row["plan"], row["left"], row["percent"], row["over"]) == ("500.00", "-300.00", 160, True)
    inv = next(i for i in api.c.get(f"{base}/payment-orders/to-pay", headers=api.h).json()["invoices"] if i["doc_number"] == "F-20")
    assert inv["budget_warnings"] == ["Comunicații demo: peste buget cu 300.00"]
    api.c.put(f"{base}/cost-budgets", headers=api.h, json={"cost_item_id": str(item.id), "year": 2026, "amount": "1000.00"})
    inv = next(i for i in api.c.get(f"{base}/payment-orders/to-pay", headers=api.h).json()["invoices"] if i["doc_number"] == "F-20")
    assert inv["budget_warnings"] == []
    assert api.c.put(f"{base}/cost-budgets", headers=api.h, json={"cost_item_id": str(item.id), "year": 2026}).status_code == 200
