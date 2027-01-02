"""Autocompletarea contrapartidei: după IDNO (13 cifre) → denumirea, după denumire parțială → IDNO; izolare."""

import pytest

from app.catalogs.models import Counterparty
from tests.conftest import auth_headers, make_org, make_user


@pytest.fixture
def org(db):
    user = make_user(db, "ac@exemplu.md")
    o = make_org(db, user, "AO Ac")
    db.add_all([Counterparty(organization_id=o.id, name="Moldtelecom SA", idno="1002600000002"),
                Counterparty(organization_id=o.id, name="Moldova Agroindbank", idno="1002600044944")])  # fmt: skip
    db.flush()
    return user, o


def lookup(client, user, o, q):
    r = client.get(f"/organizations/{o.id}/counterparties/lookup", params={"q": q}, headers=auth_headers(user))
    assert r.status_code == 200
    return r.json()


def test_dupa_idno_exact(client, org):
    user, o = org
    res = lookup(client, user, o, "1002600000002")
    assert res["exact"] and [m["name"] for m in res["matches"]] == ["Moldtelecom SA"]
    assert lookup(client, user, o, "1999999999999") == {"matches": [], "exact": False, "external_source": False, "registry": None}


def test_dupa_denumire_partiala_si_idno_partial(client, org):
    user, o = org
    assert [m["idno"] for m in lookup(client, user, o, "moldtele")["matches"]] == ["1002600000002"]
    assert len(lookup(client, user, o, "mold")["matches"]) == 2
    assert len(lookup(client, user, o, "10026000449")["matches"]) == 1
    assert lookup(client, user, o, "m")["matches"] == []  # sub 2 caractere nu caută
    assert lookup(client, user, o, "100%")["matches"] == []  # % nu e metacaracter


def test_izolare_intre_organizatii(client, db, org):
    _, o = org
    other = make_user(db, "alt-ac@exemplu.md")
    make_org(db, other, "AO Alta")
    r = client.get(f"/organizations/{o.id}/counterparties/lookup", params={"q": "mold"}, headers=auth_headers(other))
    assert r.status_code in (403, 404)
