"""Taxe locale (registrul obiectelor impozabile, calcul, grafic) și declarațiile BASS / CNAM din salarii."""

from datetime import UTC, date, datetime
from decimal import Decimal

from app.core.enums import UserRole
from app.localtax import service as svc
from tests.conftest import auth_headers, make_org, make_user
from tests.test_payroll import ong  # noqa: F401 — fixture-ul comun
from tests.test_payroll_api import api, base, contract_body, new_person  # noqa: F401

OBJ = {"kind": "building", "name": "Sediul", "cadastral_no": "0100101.001", "taxable_value": "1200000", "rate_pct": "0.3", "owned_from": "2020-03-10"}


def _rpt(client, org, h, code, **params):
    return client.get(f"/organizations/{org.id}/rpt/{code}", params=params, headers=h)


def test_luni_si_calcul():
    assert svc.months_owned(date(2020, 3, 10), None, 2026) == 12
    assert svc.months_owned(date(2026, 7, 5), None, 2026) == 6  # iul–dec, luna dobândirii integral
    assert svc.months_owned(date(2020, 1, 1), date(2026, 2, 3), 2026) == 2
    assert svc.months_owned(date(2027, 1, 1), None, 2026) == 0
    assert svc.installments(Decimal("100.01")) == (Decimal("50.01"), Decimal("50.00"))


def test_registru_calcul_si_raport(client, db):
    user = make_user(db, "tl@exemplu.md")
    org = make_org(db, user, "Org TL")
    h = auth_headers(user)
    url = f"/organizations/{org.id}/local-tax/objects"
    r = client.post(url, json=OBJ, headers=h)
    assert r.status_code == 201, r.text
    client.post(url, json={**OBJ, "kind": "land", "name": "Teren", "taxable_value": "50000", "rate_pct": "0.1", "owned_from": "2026-07-01"}, headers=h)
    client.post(url, json={**OBJ, "name": "Scutit", "exempt": True, "exemption_note": "art. X"}, headers=h)
    assert len(client.get(url, headers=h).json()) == 3
    assert client.post(url, json={**OBJ, "owned_to": "2019-01-01"}, headers=h).status_code == 422
    assert client.post(url, json={**OBJ, "kind": "x"}, headers=h).status_code == 422

    t = _rpt(client, org, h, "local-tax", year="2026").json()
    taxes = [row["cells"]["tax"] for row in t["rows"] if row["cells"].get("kind")]
    assert sorted(taxes) == ["0.00", "25.00", "3600.00"]  # 1.2M×0.3% ; 50000×0.1%×6/12 ; scutit
    assert t["totals"]["tax"] == "3625.00"
    assert all(c["ok"] for c in t["checks"])
    only_land = _rpt(client, org, h, "local-tax", year="2026", kind="land").json()
    assert only_land["totals"]["tax"] == "25.00"
    assert _rpt(client, org, h, "local-tax", year="abc").status_code == 422
    assert _rpt(client, org, h, "local-tax", year="2026", kind="x").status_code == 422
    for ext in ("xlsx", "pdf"):
        e = client.get(f"/organizations/{org.id}/rpt/local-tax.{ext}", params={"year": "2026"}, headers=h)
        assert e.status_code == 200 and len(e.content) > 500


def test_taxe_locale_roluri_izolare_audit(client, db):
    boss = make_user(db, "tl2@exemplu.md")
    org = make_org(db, boss, "Org A")
    other = make_user(db, "tl3@exemplu.md")
    org2 = make_org(db, other, "Org B")
    h, h2 = auth_headers(boss), auth_headers(other)
    oid = client.post(f"/organizations/{org.id}/local-tax/objects", json=OBJ, headers=h).json()["id"]
    # altă organizație: nu vede, nu modifică, nu șterge
    assert client.get(f"/organizations/{org.id}/local-tax/objects", headers=h2).status_code == 404
    assert client.get(f"/organizations/{org2.id}/local-tax/objects", headers=h2).json() == []
    assert client.put(f"/organizations/{org2.id}/local-tax/objects/{oid}", json=OBJ, headers=h2).status_code == 404
    assert client.delete(f"/organizations/{org2.id}/local-tax/objects/{oid}", headers=h2).status_code == 404
    # auditorul poate citi, nu scrie
    from app.auth.models import OrganizationMember

    aud = make_user(db, "aud@exemplu.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=aud.id, role=UserRole.auditor))
    db.flush()
    ha = auth_headers(aud)
    assert client.get(f"/organizations/{org.id}/local-tax/objects", headers=ha).status_code == 200
    assert client.post(f"/organizations/{org.id}/local-tax/objects", json=OBJ, headers=ha).status_code == 403
    assert client.delete(f"/organizations/{org.id}/local-tax/objects/{oid}", headers=ha).status_code == 403
    # audit
    from sqlalchemy import select

    from app.audit.models import AuditLog

    client.put(f"/organizations/{org.id}/local-tax/objects/{oid}", json={**OBJ, "rate_pct": "0.4"}, headers=h)
    assert client.delete(f"/organizations/{org.id}/local-tax/objects/{oid}", headers=h).status_code == 204
    actions = {a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity == "local_tax_objects", AuditLog.organization_id == org.id))}
    assert {"create", "update", "delete"} <= actions


def test_calendar_cu_taxe_locale(client, db):
    user = make_user(db, "cal@exemplu.md")
    org = make_org(db, user, "Org Cal")
    org.created_at = datetime(2025, 1, 1, tzinfo=UTC)  # baza ținută de anul trecut: perioadele lui au obligații
    h = auth_headers(user)
    p = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
    url = f"/organizations/{org.id}/accountant/obligations"
    items = client.get(url, params=p, headers=h).json()
    codes = {i["code"] for i in items}
    assert not {"IPC21", "IRM19"} & codes and "BASS" not in codes and not any(c.startswith("TAXE-LOC") for c in codes)  # fără salariați — fără IPC21; fără obiecte — fără rate
    client.post(f"/organizations/{org.id}/local-tax/objects", json=OBJ, headers=h)
    items = client.get(url, params=p, headers=h).json()
    rate = {i["code"]: i["due_date"] for i in items if i["code"].startswith("TAXE-LOC")}
    assert rate == {"TAXE-LOC-1": "2026-07-15", "TAXE-LOC-2": "2026-10-15"}
    m = {"code": "TAXE-LOC-1", "period_from": "2026-01-01", "done": True}
    assert client.post(f"{url}/mark", json=m, headers=h).status_code == 200


def test_bass_si_cnam_din_salarii(api):  # noqa: F811
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    mc = f"{base(org)}/month-close/2026/11/steps/payroll"
    client.post(f"{mc}/run", headers=h)
    # BASS (IPC21 Tabelul 2) ține contribuțiile lunii calculate: noiembrie; CNAM reținută (Tabelul 1, c.6) — în luna
    # plății: salariul lui noiembrie se plătește în decembrie
    bass = _rpt(client, org, h, "bass", year="2026", month="11").json()
    persons = [r for r in bass["rows"] if r["cells"].get("name") == "Popescu Ion"]
    assert len(persons) == 1 and persons[0]["cells"]["contrib"] == "2400.00" and persons[0]["cells"]["base"] == "10000.00"
    assert bass["totals"]["contrib"] == "2400.00" and all(c["ok"] for c in bass["checks"])
    cnam = _rpt(client, org, h, "cnam", year="2026", month="12").json()
    assert cnam["totals"]["cnam"] == "900.00" and all(c["ok"] for c in cnam["checks"])  # cota din tax_rates × 10000
    for code in ("bass", "cnam"):
        for ext in ("xlsx", "pdf"):
            assert client.get(f"{base(org)}/rpt/{code}.{ext}", params={"year": "2026", "month": "11"}, headers=h).status_code == 200
    assert _rpt(client, org, h, "bass", year="2026", month="13").status_code == 422


def test_tl13_xml_identic_cu_exemplul_oficial():
    from pathlib import Path

    from app.localtax.tl13 import build_xml

    ref = (Path(__file__).parents[2] / "docs/exemple-fisc/tl13_2026-S1_anonim.xml").read_text().strip()
    got = build_xml(fiscal="1000000000003", name='"EXEMPLU" S.R.L.', cuatm="0000", cuatm_title="0000, LOCALITATE EXEMPLU", fisc="0",
                    fisc_title="000, INSPECTORAT EXEMPLU", year=2026, semester=1, amounts={"12228": "233.30", "12230": "2400"},
                    director="Director Exemplu", accountant="Contabil Exemplu", caem="4711")
    assert got == ref


def test_document_taxe_locale_inregistrare_si_tl13(client, db):
    from tests.conftest import make_accounts

    user = make_user(db, "tlf@exemplu.md")
    org = make_org(db, user, "Org Fee")
    make_accounts(db, org, "713", "534.6")
    db.commit()
    h = auth_headers(user)
    url = f"/organizations/{org.id}/local-tax/fee-docs"
    body = {"year": 2026, "semester": 1, "lines": [{"code": "12228", "qty": "100", "rate": "2.5", "facilities": "16.70", "facilities_local": "10"}]}
    r = client.post(url, json=body, headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["lines"][0]["calculated"] == "250.00" and d["lines"][0]["to_pay"] == "233.30" and d["total"] == "233.30"
    assert client.post(url, json={**body, "lines": [{"code": "99999", "qty": "1", "rate": "1"}]}, headers=h).status_code == 422
    assert client.post(url, json={**body, "lines": [{"code": "12228", "qty": "1", "rate": "1", "facilities": "5"}]}, headers=h).status_code == 422
    p = client.post(f"{url}/{d['id']}/post", headers=h)
    assert p.status_code == 200 and p.json()["posted"], p.text
    assert client.delete(f"{url}/{d['id']}", headers=h).status_code == 409
    xml = client.post(f"/organizations/{org.id}/local-tax/tl13.xml", json={"year": 2026, "semester": 1}, headers=h).text
    assert "233.30" in xml
    assert client.post(f"{url}/{d['id']}/unpost", headers=h).json()["posted"] is False
    assert client.delete(f"{url}/{d['id']}", headers=h).status_code == 204
