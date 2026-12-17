"""Pagina „Rapoarte”: ultima generare pe formular (GET /reports/last-exports)."""


import pytest

from tests.conftest import auth_headers, make_org, make_user


@pytest.fixture
def two_orgs(db):
    a = make_user(db, "a@exemplu.md")
    b = make_user(db, "b@exemplu.md")
    return a, make_org(db, a, "AO Alfa"), b, make_org(db, b, "AO Beta")


def _url(org):
    return f"/organizations/{org.id}/reports/last-exports"


def test_fara_exporturi_lista_e_goala(client, two_orgs):
    user, org, _, _ = two_orgs
    r = client.get(_url(org), headers=auth_headers(user))
    assert r.status_code == 200
    assert r.json() == []


def test_ultima_generare_dupa_formular(client, two_orgs):
    user, org, _, _ = two_orgs
    h = auth_headers(user)
    assert client.get(f"/organizations/{org.id}/reports/rsf2.xml?year=2025", headers=h).status_code == 200
    assert client.get(f"/organizations/{org.id}/reports/rsf2.xml?year=2026", headers=h).status_code == 200
    r = client.post(f"/organizations/{org.id}/reports/tax-reports", json={"code": "ONG17", "period_from": "2025-01-01"}, headers=h)
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert client.get(f"/organizations/{org.id}/reports/tax-reports/{rid}/export.xlsx", headers=h).status_code == 200
    items = {i["code"]: i for i in client.get(_url(org), headers=h).json()}
    assert set(items) == {"RSF2", "ONG17"}
    assert items["RSF2"]["period"] == "2026"  # cea mai recentă descărcare
    assert items["RSF2"]["format"] == "xml" and items["RSF2"]["generated_at"]
    assert items["ONG17"]["period"] == "2025" and items["ONG17"]["format"] == "xlsx"


def test_exporturile_altei_organizatii_nu_apar(client, two_orgs):
    a, org_a, b, org_b = two_orgs
    assert client.get(f"/organizations/{org_a.id}/reports/rsf2.xml?year=2025", headers=auth_headers(a)).status_code == 200
    assert client.get(_url(org_b), headers=auth_headers(b)).json() == []
    # utilizatorul altei organizații nu citește lista
    assert client.get(_url(org_a), headers=auth_headers(b)).status_code in (403, 404)
