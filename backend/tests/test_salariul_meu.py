"""Mementoul „salariul meu”: îl vede doar utilizatorul care l-a pus, pe firmele la care e membru."""

from datetime import date

from app.auth.models import OrganizationMember
from app.core.enums import UserRole
from tests.conftest import auth_headers, make_org, make_user


def test_salariul_meu_e_privat(client, db):
    eu = make_user(db, "eu@test.md")
    alt = make_user(db, "alt@test.md")
    f1 = make_org(db, eu, "SRL Unu (test)")
    f2 = make_org(db, eu, "SRL Doi (test)")
    db.add(
        OrganizationMember(organization_id=f1.id, user_id=alt.id, role=UserRole.admin)
    )
    straina = make_org(db, alt, "SRL Străină (test)")
    db.flush()
    h, ha = auth_headers(eu), auth_headers(alt)
    t = date.today()
    assert (
        client.put(
            "/me/salary/watch",
            headers=h,
            json={"organization_id": str(f1.id), "amount": "5000", "pay_day": 10},
        ).status_code
        == 204
    )
    r = client.put(
        "/me/salary/mark",
        headers=h,
        json={
            "organization_id": str(f1.id),
            "year": t.year,
            "month": t.month,
            "amount": "5000",
        },
    )
    assert (
        r.status_code == 200
        and r.json()["taken"] is True
        and r.json()["taken_on"] == t.isoformat()
    )
    mine = {f["name"]: f for f in client.get("/me/salary", headers=h).json()}
    assert set(mine) == {"SRL Unu (test)", "SRL Doi (test)"}
    assert (
        mine["SRL Unu (test)"]["watched"]
        and mine["SRL Unu (test)"]["months"][0]["taken"]
    )
    assert (
        not mine["SRL Doi (test)"]["months"][0]["taken"]
        and not mine["SRL Doi (test)"]["watched"]
    )
    # administratorul aceleiași firme nu vede salariul meu
    other = {f["name"]: f for f in client.get("/me/salary", headers=ha).json()}
    assert (
        not other["SRL Unu (test)"]["watched"]
        and not other["SRL Unu (test)"]["months"][0]["taken"]
    )
    # pe o firmă unde nu sunt membru nu pot marca
    r = client.put(
        "/me/salary/mark",
        headers=h,
        json={"organization_id": str(straina.id), "year": t.year, "month": t.month},
    )
    assert r.status_code == 404
    # revin la „neluat”
    r = client.put(
        "/me/salary/mark",
        headers=h,
        json={
            "organization_id": str(f1.id),
            "year": t.year,
            "month": t.month,
            "taken": False,
        },
    )
    assert r.json()["taken"] is False and r.json()["amount"] is None
    assert f2
