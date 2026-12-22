"""Banii pe un ecran și clienții care întârzie plata (panoul conducătorului și asistentul). Date inventate."""

from tests.test_l2 import firm  # noqa: F401  (fixture reutilizat)
from app.assistant.tools import run_tool
from app.auth.deps import OrgContext
from app.core.enums import UserRole
from tests.conftest import auth_headers


def test_client_intarziat_si_asistentul(client, db, firm):  # noqa: F811
    h = auth_headers(firm["user"])
    sales = f"/organizations/{firm['org'].id}/sales/invoices"
    r = client.post(sales, headers=h, json={"doc_date": "2026-01-10", "due_date": "2026-01-20", "counterparty_id": str(firm["cli"].id),
                                            "lines": [{"description": "Servicii", "amount": "1000.00"}]})  # fmt: skip
    assert r.status_code == 201, r.text
    assert client.post(f"{sales}/{r.json()['document_id']}/post", headers=h).status_code == 200
    d = client.get(f"/organizations/{firm['org'].id}/dashboard", headers=h, params={"date_to": "2026-03-01"}).json()
    late = d["late_clients"]
    assert len(late) == 1 and late[0]["invoices"] == 1 and late[0]["days_late"] == 40
    assert float(late[0]["balance"]) > 0
    ctx = OrgContext(user=firm["user"], organization_id=firm["org"].id, role=UserRole.chief_accountant)
    pay = run_tool(db, ctx, "check_client_payments", {"query": firm["cli"].name})
    assert len(pay["invoices"]) == 1 and pay["invoices"][0]["paid"] in ("0", "0.00") and pay["left_total"] == late[0]["balance"]
    money = run_tool(db, ctx, "get_money", {})
    assert "money_total_mdl" in money and "late_clients" in money
    assert d["salaries"] is not None
