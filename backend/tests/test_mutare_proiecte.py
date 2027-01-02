"""Mutarea unei cheltuieli de pe un proiect pe altul / pe sursele proprii, cu venitul aferent (documentul inițial rămâne)."""

from decimal import Decimal

from sqlalchemy import func, select

from app.posting.models import EntryLine
from tests.conftest import auth_headers
from tests.test_payroll import ong  # noqa: F401 — fixture-ul comun


def _sum(db, org, acc, grant, side):
    col = EntryLine.debit_account_id if side == "D" else EntryLine.credit_account_id
    return db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
        EntryLine.organization_id == org.id, col == acc.id, EntryLine.grant_id == (grant.id if grant else None))) or Decimal(0)  # fmt: skip


def test_mutare_intre_proiecte_si_pe_surse_proprii(client, db, ong):  # noqa: F811
    user, org, acc, grants, lines, _bank = ong
    h = auth_headers(user)
    url = f"/organizations/{org.id}/grants/transfer-expense"
    body = {"doc_date": "2026-12-31", "amount": "150.00", "from_grant_id": str(grants["sor"].id), "from_budget_line_id": str(lines["chirie"].id),
            "to_grant_id": str(grants["own"].id), "to_budget_line_id": str(lines["own"].id), "reason": "Cheltuiala aparține altui proiect"}  # fmt: skip
    r = client.post(url, json=body, headers=h)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["doc_number"] == "MUT-2026-001"
    assert [(x["debit"], x["credit"]) for x in out["lines"]] == [("716", "544"), ("544", "716"), ("616", "537"), ("537", "616")]
    assert _sum(db, org, acc["716"], grants["own"], "D") == Decimal("150.00")
    assert _sum(db, org, acc["716"], grants["sor"], "K") == Decimal("150.00")
    # contul de tranzit rămâne fără sold
    assert _sum(db, org, acc["544"], grants["own"], "K") + _sum(db, org, acc["544"], grants["sor"], "K") == \
        _sum(db, org, acc["544"], grants["own"], "D") + _sum(db, org, acc["544"], grants["sor"], "D")  # fmt: skip
    # pe sursele proprii: Dt 718, fără venit pe destinație
    own = {**body, "to_grant_id": None, "to_budget_line_id": None, "amount": "40.00"}
    out = client.post(url, json=own, headers=h).json()
    assert out["doc_number"] == "MUT-2026-002"
    assert [(x["debit"], x["credit"]) for x in out["lines"]] == [("718", "544"), ("544", "716"), ("616", "537")]
    # aceeași linie pe același proiect: refuzat
    same = {**body, "to_grant_id": body["from_grant_id"], "to_budget_line_id": body["from_budget_line_id"]}
    assert client.post(url, json=same, headers=h).status_code == 422
