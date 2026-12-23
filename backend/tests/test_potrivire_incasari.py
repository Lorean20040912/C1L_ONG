"""Potrivirea încasărilor cu facturile emise: după numărul din destinație, după sumă, FIFO; încasările înregistrate
fără legătură (din extras) se leagă după, iar facturile devin achitate. Date inventate."""

from decimal import Decimal

from tests.test_sales import api, firm  # noqa: F401


def test_potrivire_dupa_destinatie_suma_si_fifo(api):  # noqa: F811
    f1 = api.posted(doc_date="2026-11-01")  # 1200 cu TVA
    f2 = api.posted(doc_date="2026-11-03", lines=[dict(description="Consultanță", amount="500.00", vat_rate="20")])  # 600
    f3 = api.posted(doc_date="2026-11-04")  # 1200
    n2 = api.get(f2)["number"]
    url = f"{api.base}/receipt-matching"
    # încasări înregistrate din extras, fără legătură: una cu numărul facturii 2, una de 1200, una de 1500 (FIFO + avans)
    r1 = api.receipt(f1, "600.00", link=False, purpose=f"Achitare factura nr. {n2} din 03.11.2026")
    r2 = api.receipt(f1, "1200.00", link=False, purpose="plata servicii", doc_date="2026-11-21")
    r3 = api.receipt(f1, "1500.00", link=False, purpose="plata", doc_date="2026-11-25")
    assert Decimal(api.get(f1)["balance"]) == 1200  # înainte de potrivire: nimic achitat
    rows = {m["receipt_document_id"]: m for m in api.c.get(url, headers=api.h).json()}
    a1 = rows[r1]["allocations"]
    assert [(a["invoice_document_id"], a["amount"]) for a in a1] == [(f2, "600.00")] and "destinația" in a1[0]["reason"]
    a2 = rows[r2]["allocations"]
    assert [(a["invoice_document_id"], a["amount"]) for a in a2] == [(f1, "1200.00")] and a2[0]["reason"] == "aceeași sumă"
    a3 = rows[r3]["allocations"]
    assert [(a["invoice_document_id"], a["amount"]) for a in a3] == [(f3, "1200.00")] and rows[r3]["left"] == "300.00"
    res = api.c.post(f"{url}/apply", headers=api.h, json={"receipt_document_ids": [r1, r2, r3]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["linked_receipts"], body["linked_invoices"], body["amount"]) == (3, 3, "3000.00")
    for f in (f1, f2, f3):
        assert Decimal(api.get(f)["balance"]) == 0
    rest = {m["receipt_document_id"]: m for m in body["remaining"]}
    assert set(rest) == {r3} and rest[r3]["free"] == "300.00" and rest[r3]["allocations"] == []  # avansul rămâne
    # o factură nouă: avansul de 300 se propune pentru ea
    f4 = api.posted(doc_date="2026-11-24")
    m = next(x for x in api.c.get(url, headers=api.h).json() if x["receipt_document_id"] == r3)
    assert [(a["invoice_document_id"], a["amount"]) for a in m["allocations"]] == [(f4, "300.00")]
    api.c.post(f"{url}/apply", headers=api.h, json={"receipt_document_ids": [r3]})
    assert Decimal(api.get(f4)["balance"]) == 900
    assert api.c.post(f"{url}/apply", headers=api.h, json={"receipt_document_ids": [r1]}).status_code == 422


def test_alt_client_si_alta_valuta_nu_se_potrivesc(api, firm):  # noqa: F811
    api.posted(doc_date="2026-11-01")
    other = api.posted(doc_date="2026-11-01", counterparty_id=str(firm["other"].id))
    r = api.receipt(other, "1200.00", link=False)
    m = next(x for x in api.c.get(f"{api.base}/receipt-matching", headers=api.h).json() if x["receipt_document_id"] == r)
    assert [a["invoice_document_id"] for a in m["allocations"]] == [other]
