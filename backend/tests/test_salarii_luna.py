"""Salariile lunii pas cu pas: starea pașilor, „fă plățile” (net, impozit, CNAS, CNAM) o singură dată, IBAN-ul
Trezoreriei pe impozit. Date inventate."""

from decimal import Decimal

from tests.test_iban import TREZ_CAS, TREZ_IV, mf
from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base, contract_body, new_person  # noqa: F401


def test_salariile_lunii_pas_cu_pas(api):  # noqa: F811
    client, h, org, grants, lines, bank = api
    url = f"{base(org)}/payroll-month/2026/11"
    empty = client.get(url, headers=h).json()
    assert not empty["calculated"] and empty["steps"][2]["done"] is False
    mf(client, h, org)
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    flow = client.get(url, headers=h).json()
    steps = {s["key"]: s for s in flow["steps"]}
    assert flow["employees"] == 1 and steps["calc"]["done"] and not steps["pay"]["done"]
    assert flow["ipc21_deadline"] == "2026-12-25"
    due = {x["tax_kind"]: Decimal(x["due"]) for x in flow["payments"]}
    assert due["net_salary"] == Decimal(flow["totals"]["net"]) and due["income_tax"] == Decimal(flow["totals"]["income_tax"])
    r = client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05"})
    assert r.status_code == 200, r.text
    body = r.json()
    made = {c["tax_kind"]: c for c in body["created"]}
    assert made["income_tax"]["beneficiary_iban"] == TREZ_IV and made["cnas"]["beneficiary_iban"] == TREZ_CAS
    assert made["net_salary"]["beneficiary_iban"] is None
    assert sum(Decimal(c["amount"]) for c in body["created"]) == sum(due.values())
    assert {s["key"]: s["done"] for s in body["flow"]["steps"]}["pay"] is True
    again = client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05"}).json()
    assert again["created"] == [] and again["errors"] == {}
    assert client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05", "kinds": ["x"]}).status_code == 422
