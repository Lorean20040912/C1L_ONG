"""„Raportează o problemă”: oricine trimite, doar administratorul vede tot și bifează; export CSV. Date inventate."""

from app.core.enums import UserRole
from app.auth.models import OrganizationMember
from tests.conftest import auth_headers, make_org, make_user


def test_observatii_testare(client, db):
    admin = make_user(db, "admin-obs@exemplu.md")
    org = make_org(db, admin, "SRL Testare", role=UserRole.admin)
    op = make_user(db, "operator-obs@exemplu.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=op.id, role=UserRole.accountant))
    db.flush()
    url = f"/organizations/{org.id}/feedback"
    r = client.post(url, headers=auth_headers(op), json={"screen": "Facturi emise", "text": "Butonul Salvează nu răspunde"})
    assert r.status_code == 201, r.text
    client.post(url, headers=auth_headers(admin), json={"kind": "idea", "text": "Ar fi bine un filtru după lună"})
    assert len(client.get(url, headers=auth_headers(op)).json()) == 1  # operatorul vede doar ale lui
    rows = client.get(url, headers=auth_headers(admin)).json()
    assert len(rows) == 2 and {r["kind"] for r in rows} == {"problem", "idea"}
    fid = next(r["id"] for r in rows if r["kind"] == "problem")
    assert client.put(f"{url}/{fid}", headers=auth_headers(op), json={"status": "done"}).status_code == 403
    assert client.put(f"{url}/{fid}", headers=auth_headers(admin), json={"status": "done"}).json()["status"] == "done"
    csv = client.get(f"{url}/export.csv", headers=auth_headers(admin))
    assert csv.status_code == 200 and "Butonul Salvează" in csv.text and "rezolvat" in csv.text
    assert client.post(url, headers=auth_headers(op), json={"text": "x"}).status_code == 422
