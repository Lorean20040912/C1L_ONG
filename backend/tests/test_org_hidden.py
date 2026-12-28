"""Organizația ascunsă dispare doar din lista utilizatorului; datele și accesul rămân."""

from tests.conftest import auth_headers, make_org, make_user


def test_ascunde_si_arata_organizatia(client, db):
    user = make_user(db, "ascunde@exemplu.md")
    org = make_org(db, user, "AO de probă")
    other = make_user(db, "altul@exemplu.md")
    h = auth_headers(user)
    assert client.put(f"/workspaces/organizations/{org.id}/hidden", json={"hidden": True}, headers=h).status_code == 204
    orgs = [o for w in client.get("/workspaces", headers=h).json() for o in w["organizations"]]
    assert [o["hidden"] for o in orgs if o["id"] == str(org.id)] == [True]
    assert client.get(f"/organizations/{org.id}/info", headers=h).status_code == 200  # accesul rămâne
    assert client.put(f"/workspaces/organizations/{org.id}/hidden", json={"hidden": False}, headers=h).status_code == 204
    # alt utilizator, fără acces, nu o poate ascunde
    r = client.put(f"/workspaces/organizations/{org.id}/hidden", json={"hidden": True}, headers=auth_headers(other))
    assert r.status_code == 404
