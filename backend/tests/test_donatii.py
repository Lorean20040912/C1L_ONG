"""Donația simplă: bunuri / voucher / servicii / bani, cu destinație (537 → 616 la folosire) sau fără (617)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.bank.models import BankAccount
from app.catalogs.models import Account, Counterparty
from app.core.enums import UserRole
from app.grants.models import BudgetLine, Grant
from app.month_close.service import run_step
from app.posting.models import EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user

CODES = ("211", "211.1", "213", "217", "241", "242", "246", "537", "537.3", "616", "617", "617.1", "713", "716", "717", "218")


@pytest.fixture
def env(db):
    user = make_user(db, "contabil.donatii@exemplu.md")
    org = make_org(db, user, "AO Donatii Test")
    acc = make_accounts(db, org, *CODES)
    donor = Counterparty(organization_id=org.id, name="SRL Donator Fictiv", idno="1099000000011")
    bank = BankAccount(organization_id=org.id, iban_enc="MD00AG0000000225", currency="MDL", account_id=acc["242"].id)
    db.add_all([donor, bank])
    db.flush()
    return user, org, acc, donor, bank


def base(org) -> str:
    return f"/organizations/{org.id}/donations"


def entries(db, org, document_id=None):
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == org.id))}
    q = select(EntryLine).where(EntryLine.organization_id == org.id)
    if document_id:
        q = q.where(EntryLine.document_id == document_id)
    return sorted((codes[e.debit_account_id], codes[e.credit_account_id], str(e.amount)) for e in db.scalars(q))


def balance(db, org, code, grant_id=None):
    acc = db.scalar(select(Account.id).where(Account.organization_id == org.id, Account.code == code))
    q = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(EntryLine.organization_id == org.id)
    if grant_id:
        q = q.where(EntryLine.grant_id == grant_id)
    return Decimal(db.scalar(q.where(EntryLine.credit_account_id == acc))) - Decimal(db.scalar(q.where(EntryLine.debit_account_id == acc)))


def test_meta_conturile_din_plan_fara_218(client, env):
    user, org, acc, donor, bank = env
    m = client.get(f"{base(org)}/meta", headers=auth_headers(user)).json()
    voucher = [a["code"] for a in m["debit_accounts"]["voucher:general"]]
    assert voucher[0] == "246" and "218" not in voucher and "211" not in voucher  # 211 are subcont: se alege 211.1
    assert [a["code"] for a in m["debit_accounts"]["services:targeted"]] == ["716"]
    assert m["credit_accounts"]["targeted"]["code"] == "537.3" and m["credit_accounts"]["general"]["code"] == "617.1"
    assert [a["code"] for a in m["use_accounts"]["general"]] == ["713", "717"]


def test_bunuri_fara_destinatie_venit_617_si_folosire(client, db, env):
    user, org, acc, donor, bank = env
    h = auth_headers(user)
    body = {"kind": "goods", "purpose": "general", "doc_date": "2026-05-10", "amount": "1500.00", "description": "Rechizite",
            "donor_counterparty_id": str(donor.id), "debit_account_id": str(acc["211.1"].id), "post": True}
    r = client.post(base(org), json=body, headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["is_posted"] and d["doc_number"].startswith("DON-2026-")
    assert [(e["debit_account"], e["credit_account"], e["amount"]) for e in d["entries"]] == [("211.1", "617.1", "1500.00")]
    # generic: ruta documentelor o trimite la ruta ei
    assert client.post(f"/organizations/{org.id}/documents/{d['document_id']}/unpost", headers=h).status_code == 409
    u = client.post(f"{base(org)}/{d['id']}/uses", json={"use_date": "2026-05-20", "amount": "600", "expense_account_id": str(acc["717"].id)}, headers=h)
    assert u.status_code == 201, u.text
    assert u.json()["remaining"] == "900.00"
    # peste rest — refuzat; cont de cheltuieli din afara listei — refuzat
    assert client.post(f"{base(org)}/{d['id']}/uses", json={"use_date": "2026-05-21", "amount": "901", "expense_account_id": str(acc["717"].id)},
                       headers=h).status_code == 422  # fmt: skip
    assert client.post(f"{base(org)}/{d['id']}/uses", json={"use_date": "2026-05-21", "amount": "1", "expense_account_id": str(acc["716"].id)},
                       headers=h).status_code == 422  # fmt: skip
    assert ("717", "211.1", "600.00") in entries(db, org)
    # cu folosiri, primirea nu se anulează
    assert client.post(f"{base(org)}/{d['id']}/unpost", headers=h).status_code == 409
    use_id = u.json()["uses"][0]["id"]
    assert client.delete(f"{base(org)}/{d['id']}/uses/{use_id}", headers=h).status_code == 200
    assert client.post(f"{base(org)}/{d['id']}/unpost", headers=h).status_code == 200
    assert entries(db, org) == []


def test_bunuri_cu_destinatie_proiect_nou_si_inchiderea_537(client, db, env):
    user, org, acc, donor, bank = env
    h = auth_headers(user)
    body = {"kind": "goods", "purpose": "targeted", "doc_date": "2026-06-03", "amount": "2000", "donor_name": "Donator persoană fictivă",
            "new_grant": {"title": "Tabără de vară"}, "debit_account_id": str(acc["211.1"].id), "post": True}  # fmt: skip
    r = client.post(base(org), json=body, headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    grant = db.get(Grant, d["grant_id"])
    assert grant.funding_type == "donație" and grant.code == "DON-2026-001" and grant.end_date == date(2026, 12, 31)
    line = db.scalar(select(BudgetLine).where(BudgetLine.grant_id == grant.id))
    assert line.planned_amount == Decimal(2000) and line.income_kind == "non_cash"
    assert [(e["debit_account"], e["credit_account"]) for e in d["entries"]] == [("211.1", "537.3")]
    # folosirea pe linia proiectului: Dt 716 — Kt 211; venitul îl recunoaște pasul lunii (Dt 537.3 — Kt 616)
    r = client.post(f"{base(org)}/{d['id']}/uses", json={"use_date": "2026-06-20", "amount": "2000", "expense_account_id": str(acc["716"].id),
                                                         "budget_line_id": str(line.id)}, headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    run_step(db, org.id, 2026, 6, "special_purpose_income", user.id)
    assert ("537.3", "616", "2000.00") in entries(db, org)
    assert balance(db, org, "537.3", grant.id) == 0  # finanțarea donației s-a închis exact
    assert balance(db, org, "211.1") == 0


def test_servicii_cu_destinatie_pe_linie_si_bani_prin_banca(client, db, env):
    user, org, acc, donor, bank = env
    h = auth_headers(user)
    g = Grant(organization_id=org.id, code="PR-1", title="Proiect fictiv", funding_type="grant", currency="MDL", total_amount=Decimal(9000),
              start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    db.add(g)
    db.flush()
    line = BudgetLine(grant_id=g.id, code="2.1", name="Instruiri", planned_amount=Decimal(9000))
    db.add(line)
    db.flush()
    # servicii fără linie — refuzat
    body = {"kind": "services", "purpose": "targeted", "doc_date": "2026-07-01", "amount": "800", "donor_counterparty_id": str(donor.id),
            "grant_id": str(g.id), "debit_account_id": str(acc["716"].id)}  # fmt: skip
    assert client.post(base(org), json=body, headers=h).status_code == 422
    r = client.post(base(org), json={**body, "budget_line_id": str(line.id), "post": True}, headers=h)
    assert r.status_code == 201, r.text
    assert [(e["debit_account"], e["credit_account"]) for e in r.json()["entries"]] == [("716", "537.3")]
    # bani pe cont, cu destinație: încasarea de trezorerie „Donații” (o singură înregistrare Dt 242)
    money = {"kind": "money", "purpose": "targeted", "doc_date": "2026-07-02", "amount": "5000", "donor_counterparty_id": str(donor.id),
             "grant_id": str(g.id), "bank_account_id": str(bank.id), "post": True}  # fmt: skip
    r = client.post(base(org), json=money, headers=h)
    assert r.status_code == 201, r.text
    m = r.json()
    assert [(e["debit_account"], e["credit_account"], e["amount"]) for e in m["entries"]] == [("242", "537.3", "5000.00")]
    treasury = client.get(f"/organizations/{org.id}/treasury/docs", params={"kind": "bank_receipt"}, headers=h).json()
    assert [t["operation"] for t in treasury] == ["donation"]
    # încasarea existentă nu se leagă de două ori
    again = {**money, "receipt_document_id": m["document_id"], "bank_account_id": None}
    assert client.post(base(org), json=again, headers=h).status_code == 422
    assert len(client.get(base(org), headers=h).json()) == 2


def test_validari_si_izolare(client, db, env):
    user, org, acc, donor, bank = env
    h = auth_headers(user)
    body = {"kind": "voucher", "purpose": "general", "doc_date": "2026-05-10", "amount": "300", "donor_name": "Persoană fictivă"}
    assert client.post(base(org), json={**body, "debit_account_id": str(acc["218"].id)}, headers=h).status_code == 422
    assert client.post(base(org), json={**body, "donor_name": None, "debit_account_id": str(acc["246"].id)}, headers=h).status_code == 422
    assert client.post(base(org), json={**body, "purpose": "targeted", "debit_account_id": str(acc["246"].id)}, headers=h).status_code == 422
    r = client.post(base(org), json={**body, "debit_account_id": str(acc["246"].id)}, headers=h)
    assert r.status_code == 201 and not r.json()["is_posted"]
    d = r.json()
    other_user = make_user(db, "altul.donatii@exemplu.md")
    make_org(db, other_user, "AO Alta", role=UserRole.chief_accountant)
    assert client.get(f"{base(org)}/{d['id']}", headers=auth_headers(other_user)).status_code == 404
    assert client.post(f"{base(org)}/{d['id']}/post", headers=h).status_code == 200
    assert client.delete(f"{base(org)}/{d['id']}", headers=h).status_code == 409  # înregistrată
    assert client.post(f"{base(org)}/{d['id']}/unpost", headers=h).status_code == 200
    assert client.delete(f"{base(org)}/{d['id']}", headers=h).status_code == 204
    assert client.get(base(org), headers=h).json() == []
