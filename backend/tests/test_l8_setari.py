"""Lotul L8: rechizite, parametri, setări personale, plan de conturi, solduri inițiale, directoare, căutare."""

import uuid
from datetime import date

import pytest

from app.auth.models import OrganizationMember
from app.catalogs.models import Account, Counterparty
from app.core.enums import AccountKind, UserRole
from tests.conftest import auth_headers, make_accounts, make_org, make_user


@pytest.fixture
def ctx(db):
    admin = make_user(db, "adm-l8@exemplu.md")
    org = make_org(db, admin, "AO L8", role=UserRole.admin)
    acc = make_accounts(db, org, "242", "123", "124", "341.3", "537")
    acc["242"].account_kind = AccountKind.active
    acc["123"].account_kind = AccountKind.active
    acc["124"].account_kind = AccountKind.passive
    acc["341.3"].account_kind = AccountKind.passive
    acc["537"].account_kind = AccountKind.passive
    acct = make_user(db, "contabil-l8@exemplu.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=acct.id, role=UserRole.accountant))
    other_user = make_user(db, "alt-l8@exemplu.md")
    other_org = make_org(db, other_user, "AO Alta", role=UserRole.admin)
    db.flush()
    return admin, acct, org, acc, other_user, other_org


def test_info_organizatie_si_audit(client, ctx):
    admin, acct, org, *_ = ctx
    base = f"/organizations/{org.id}"
    r = client.get(f"{base}/info", headers=auth_headers(admin))
    assert r.status_code == 200 and "Asociație obștească" in r.json()["legal_forms"]
    body = {**r.json(), "phone": "+37322000000", "legal_address": "Chișinău, str. Test 1", "director_name": "Ion Popescu", "ngo_category": "A"}
    assert client.put(f"{base}/info", json=body, headers=auth_headers(admin)).json()["phone"] == "+37322000000"
    assert client.put(f"{base}/info", json=body, headers=auth_headers(acct)).status_code == 403
    assert client.put(f"{base}/info", json={**body, "legal_form": "SRL"}, headers=auth_headers(admin)).status_code == 422
    assert client.get(f"{base}/info", headers=auth_headers(acct)).json()["director_name"] == "Ion Popescu"


def test_contacte_si_rechizite(client, ctx, db):
    admin, _, org, *_ = ctx
    base = f"/organizations/{org.id}"
    h = auth_headers(admin)
    types = client.get(f"{base}/contact-info-types", headers=h).json()
    assert {t["name"] for t in types} >= {"Telefon", "E-mail"}
    email = next(t for t in types if t["kind"] == "email")
    assert client.post(f"{base}/contact-infos", json={"owner_kind": "organization", "owner_id": str(org.id), "type_id": email["id"], "value": "fara-arond"}, headers=h).status_code == 422
    ok = client.post(f"{base}/contact-infos", json={"owner_kind": "organization", "owner_id": str(org.id), "type_id": email["id"], "value": "a@b.md"}, headers=h)
    assert ok.status_code == 201
    assert len(client.get(f"{base}/contact-infos", params={"owner_kind": "organization", "owner_id": str(org.id)}, headers=h).json()) == 1
    # obiect din altă organizație
    assert client.get(f"{base}/contact-infos", params={"owner_kind": "organization", "owner_id": str(uuid.uuid4())}, headers=h).status_code == 404
    d = client.post(f"{base}/extra-properties/defs", json={"target": "organization", "name": "Nr. licență", "value_type": "number"}, headers=h).json()
    assert client.put(f"{base}/extra-properties/organization/{org.id}", json={"values": {d["id"]: "abc"}}, headers=h).status_code == 422
    vals = client.put(f"{base}/extra-properties/organization/{org.id}", json={"values": {d["id"]: "42"}}, headers=h).json()
    assert vals[0]["value"] == "42"


def test_parametri_si_optiuni_implicite_ong(client, ctx):
    admin, acct, org, *_ = ctx
    base = f"/organizations/{org.id}"
    r = client.get(f"{base}/accounting-params", headers=auth_headers(acct)).json()
    assert r["options"]["use_projects"] is True and r["options"]["use_vat"] is False
    bad = client.put(f"{base}/accounting-params", json={"params": {"stock_valuation": "lifo"}}, headers=auth_headers(admin))
    assert bad.status_code == 422
    ok = client.put(f"{base}/accounting-params", json={"params": {"stock_valuation": "fifo", "amount_decimals": 2}, "options": {"use_vat": True}}, headers=auth_headers(admin)).json()
    assert ok["params"]["stock_valuation"] == "fifo" and ok["options"]["use_vat"] is True
    assert client.put(f"{base}/accounting-params", json={"options": {"x": True}}, headers=auth_headers(admin)).status_code == 422
    assert client.put(f"{base}/accounting-params", json={"params": {}}, headers=auth_headers(acct)).status_code == 403


def test_setari_personale_si_ordinea_coloanelor(client, ctx):
    admin, acct, org, *_ = ctx
    base = f"/organizations/{org.id}"
    assert client.put(f"{base}/prefs/columns/invoice-list", json={"value": ["date", "number"]}, headers=auth_headers(acct)).status_code == 200
    mine = client.get(f"{base}/prefs", params={"scope": "columns"}, headers=auth_headers(acct)).json()
    assert mine == [{"scope": "columns", "key": "invoice-list", "value": ["date", "number"]}]
    assert client.get(f"{base}/prefs", params={"scope": "columns"}, headers=auth_headers(admin)).json() == []  # per utilizator
    assert client.put(f"{base}/prefs/rau/x", json={"value": 1}, headers=auth_headers(acct)).status_code == 422
    assert client.get(f"{base}/users/{acct.id}/prefs", headers=auth_headers(admin)).json()[0]["key"] == "invoice-list"
    assert client.get(f"{base}/users/{admin.id}/prefs", headers=auth_headers(acct)).status_code == 403
    assert client.delete(f"{base}/prefs/columns/invoice-list", headers=auth_headers(acct)).status_code == 204


def test_directoare_si_cautare_globala(client, ctx, db):
    admin, _, org, *_ = ctx
    base = f"/organizations/{org.id}"
    h = auth_headers(admin)
    names = {d["code"] for d in client.get(f"{base}/directories", headers=h).json()}
    assert {"units", "banks", "counterparties"} <= names
    units = client.get(f"{base}/directories/units/items", headers=h).json()
    assert any(u["code"] == "kg" for u in units)
    assert client.post(f"{base}/directories/units/items", json={"code": "kg", "name": "x"}, headers=h).status_code == 409
    db.add(Counterparty(organization_id=org.id, name="Furnizor Unic SRL", idno="1002600000001"))
    db.flush()
    res = client.get(f"{base}/search", params={"q": "Unic"}, headers=h).json()
    assert any(x["kind"] == "counterparties" for x in res)
    assert client.get(f"{base}/search", params={"q": "1002600000001"}, headers=h).json()[0]["subtitle"] == "1002600000001"


def test_plan_de_conturi_extindere_fara_a_incalca_planul_oficial(client, ctx):
    admin, acct, org, acc, *_ = ctx
    base = f"/organizations/{org.id}"
    h = auth_headers(admin)
    chart = {a["code"]: a for a in client.get(f"{base}/chart/accounts", headers=h).json()}
    assert chart["242"]["is_official"] and not chart["242"]["deletable"]
    # cont sintetic inventat → refuzat
    assert client.post(f"{base}/chart/accounts", json={"code": "999", "name": "Inventat"}, headers=h).status_code == 422
    # subcont analitic sub 242
    ok = client.post(f"{base}/chart/accounts", json={"code": "242.9", "name": "Cont bancar nou", "parent_id": str(acc["242"].id)}, headers=h)
    assert ok.status_code == 201 and ok.json()["is_official"] is False
    # prefix greșit
    assert client.post(f"{base}/chart/accounts", json={"code": "243.1", "name": "x", "parent_id": str(acc["242"].id)}, headers=h).status_code == 422
    # denumirea oficială nu se schimbă, a celui extins da
    assert client.patch(f"{base}/chart/accounts/{acc['242'].id}", json={"name": "Altceva"}, headers=h).status_code == 422
    assert client.patch(f"{base}/chart/accounts/{ok.json()['id']}", json={"name": "Cont ING"}, headers=h).json()["name"] == "Cont ING"
    assert client.delete(f"{base}/chart/accounts/{acc['242'].id}", headers=h).status_code == 422
    assert client.delete(f"{base}/chart/accounts/{ok.json()['id']}", headers=h).status_code == 204
    # analitică
    an = client.put(f"{base}/chart/accounts/{acc['242'].id}/analytics", json=[{"subconto_type": "bank_account", "is_required": True}], headers=h)
    assert an.status_code == 200
    assert client.put(f"{base}/chart/accounts/{acc['242'].id}/analytics", json=[], headers=h).status_code == 422  # cont oficial: nu se elimină
    assert client.put(f"{base}/chart/accounts/{acc['242'].id}/analytics", json=[{"subconto_type": "bank_account", "is_required": True}, {"subconto_type": "grant"}], headers=h).status_code == 200
    assert client.get(f"{base}/chart/compliance", headers=h).status_code == 200
    assert client.post(f"{base}/chart/accounts", json={"code": "242.8", "name": "x", "parent_id": str(acc["242"].id)}, headers=auth_headers(acct)).status_code == 403


def test_solduri_initiale_cu_control(client, ctx):
    admin, _, org, acc, *_ = ctx
    base = f"/organizations/{org.id}"
    h = auth_headers(admin)
    day = "2026-01-01"
    rows = [{"account_id": str(acc["242"].id), "debit": "1000"}, {"account_id": str(acc["537"].id), "credit": "900"}]
    chk = client.post(f"{base}/opening-balance-entry/check", json={"balance_date": day, "rows": rows}, headers=h).json()
    assert not chk["balanced"] and chk["errors"]
    assert client.put(f"{base}/opening-balance-entry", params={"post": "true"}, json={"balance_date": day, "rows": rows}, headers=h).status_code == 422
    # sold greșit pe tip de cont
    bad = [{"account_id": str(acc["242"].id), "credit": "10"}, {"account_id": str(acc["537"].id), "debit": "10"}]
    errs = client.post(f"{base}/opening-balance-entry/check", json={"balance_date": day, "rows": bad}, headers=h).json()["errors"]
    assert any("activ" in e for e in errs) and any("pasiv" in e for e in errs)
    good = [{"account_id": str(acc["242"].id), "debit": "1000"}, {"account_id": str(acc["537"].id), "credit": "1000"}]
    res = client.put(f"{base}/opening-balance-entry", params={"post": "true"}, json={"balance_date": day, "rows": good}, headers=h)
    assert res.status_code == 200 and res.json()["posted"] is True
    got = client.get(f"{base}/opening-balance-entry", params={"balance_date": day}, headers=h).json()
    assert got["posted"] and len(got["rows"]) == 2
    # repostare cu alte sume (se reînregistrează)
    good2 = [{"account_id": str(acc["242"].id), "debit": "500"}, {"account_id": str(acc["537"].id), "credit": "500"}]
    assert client.put(f"{base}/opening-balance-entry", params={"post": "true"}, json={"balance_date": day, "rows": good2}, headers=h).json()["posted"]
    # cifra de control MF
    mf = [{"account_id": str(acc["123"].id), "debit": "100"}, {"account_id": str(acc["124"].id), "credit": "40"}, {"account_id": str(acc["341.3"].id), "credit": "10"},
          {"account_id": str(acc["242"].id), "debit": "-0"}]
    mf = mf[:3] + [{"account_id": str(acc["537"].id), "credit": "50"}]
    chk2 = client.post(f"{base}/opening-balance-entry/check", json={"balance_date": day, "rows": mf}, headers=h).json()
    assert any("Cifra de control" in w for w in chk2["warnings"])


def test_politica_pe_date(client, ctx):
    admin, _, org, *_ = ctx
    base = f"/organizations/{org.id}"
    h = auth_headers(admin)
    a = client.post(f"{base}/accounting-policies", json={"valid_from": "2025-01-01", "settings": {"stock_valuation": "fifo"}}, headers=h).json()
    b = client.post(f"{base}/accounting-policies", json={"valid_from": "2026-01-01", "settings": {"stock_valuation": "average"}}, headers=h).json()
    assert client.get(f"{base}/accounting-policies/at", params={"on": "2025-06-01"}, headers=h).json()["stock_valuation"] == "fifo"
    assert client.get(f"{base}/accounting-policies/at", params={"on": "2026-06-01"}, headers=h).json()["stock_valuation"] == "average"
    assert client.get(f"{base}/accounting-policies/at", params={"on": "2024-06-01"}, headers=h).status_code == 404
    diff = client.get(f"{base}/accounting-policies/compare", params={"a": a["id"], "b": b["id"]}, headers=h).json()
    assert any(d["field"] == "stock_valuation" for d in diff["differences"])
    assert client.delete(f"{base}/accounting-policies/{b['id']}", headers=h).status_code == 204
    assert client.delete(f"{base}/accounting-policies/{a['id']}", headers=h).status_code == 409  # ultima


def test_izolare_intre_organizatii(client, ctx):
    admin, _, org, _, other_user, other_org = ctx
    # utilizatorul altei organizații nu vede ruta organizației noastre
    for path in ("info", "accounting-params", "chart/accounts", "directories", "service/marked", "print-templates", "rights/me"):
        assert client.get(f"/organizations/{org.id}/{path}", headers=auth_headers(other_user)).status_code == 404, path
    assert client.get(f"/organizations/{other_org.id}/info", headers=auth_headers(admin)).status_code == 404


_ = (date, Account)
