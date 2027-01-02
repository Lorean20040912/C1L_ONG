"""API-ul salariilor: validări (scutiri doar la CIM de bază, finanțare ≤ 100%),
fluxul complet prin închiderea lunii și izolarea pe organizație."""

from datetime import date
from decimal import Decimal

import pytest

from app.core.enums import UserRole
from app.grants.models import BudgetLine, Grant
from tests.conftest import auth_headers, make_org, make_user
from tests.test_payroll import ong  # noqa: F401 — fixture-ul comun

IDNP = "2001234567890"


def base(org) -> str:
    return f"/organizations/{org.id}"


@pytest.fixture
def api(client, ong):  # noqa: F811
    user, org, acc, grants, lines, bank = ong
    return client, auth_headers(user), org, grants, lines, bank


def new_person(client, h, org, name="Popescu Ion", idnp=IDNP, cpas="123"):
    r = client.post(f"{base(org)}/persons", json={"full_name": name, "idnp": idnp, "cpas": cpas}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def contract_body(person_id, grants, lines, **extra):
    body = {
        "person_id": person_id,
        "type": "cim",
        "is_main_job": True,
        "number": "CIM-1",
        "start_date": "2026-01-01",
        "gross_amount": "10000",
        "funding": [
            {"grant_id": str(grants["sor"].id), "budget_line_id": str(lines["sal"].id), "share_percent": "100",
             "valid_from": "2026-01-01"},
        ],  # fmt: skip
        "exemptions": [{"kind": "personal", "valid_from": "2026-01-01"}],
    }
    return {**body, **extra}


def test_persoana_idnp_criptat_si_unic(api, db):
    client, h, org, *_ = api
    p = new_person(client, h, org)
    assert p["idnp"] == IDNP and p["idnp_masked"] == "200•••••••890"
    # în listă IDNP-ul apare doar mascat; complet — la cererea unei persoane, pentru editare
    assert client.get(f"{base(org)}/persons", headers=h).json()[0]["idnp"] is None
    assert client.get(f"{base(org)}/persons/{p['id']}", headers=h).json()["idnp"] == IDNP
    from app.payroll.models import Person

    assert db.get(Person, p["id"]).idnp_enc != IDNP  # în BD stă criptat
    assert client.post(f"{base(org)}/persons", json={"full_name": "Alt", "idnp": IDNP}, headers=h).status_code == 422
    assert client.post(f"{base(org)}/persons", json={"full_name": "Alt", "idnp": "123"}, headers=h).status_code == 422


def test_validarile_contractului(api):
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    url = f"{base(org)}/contracts"
    # scutirea la contract civil — refuzată
    r = client.post(url, json=contract_body(p["id"], grants, lines, type="civil", is_main_job=False), headers=h)
    assert r.status_code == 422 and "Locul de muncă" not in r.text
    # scutirea la CIM care nu e de bază — refuzată
    r = client.post(url, json=contract_body(p["id"], grants, lines, is_main_job=False), headers=h)
    assert r.status_code == 422 and "de bază" in r.json()["detail"]
    # dubla finanțare (peste 100%)
    body = contract_body(p["id"], grants, lines)
    body["funding"].append({**body["funding"][0], "grant_id": str(grants["own"].id), "budget_line_id": None,
                            "share_percent": "10"})  # fmt: skip
    r = client.post(url, json=body, headers=h)
    assert r.status_code == 422 and "100%" in r.json()["detail"]
    # linia de buget din alt grant
    body = contract_body(p["id"], grants, lines)
    body["funding"][0]["budget_line_id"] = str(lines["own"].id)
    assert client.post(url, json=body, headers=h).status_code == 422
    # corect
    r = client.post(url, json=contract_body(p["id"], grants, lines), headers=h)
    assert r.status_code == 201, r.text
    # al doilea CIM de bază în aceeași perioadă
    r = client.post(url, json=contract_body(p["id"], grants, lines, number="CIM-2"), headers=h)
    assert r.status_code == 422


def test_fluxul_complet_prin_api(api):
    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org)
    c = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).json()
    mc = f"{base(org)}/month-close/2026/11/steps/payroll"
    preview = client.post(f"{mc}/preview", headers=h).json()
    assert preview["total"] == "10000.00" and preview["errors"] == []
    r = client.post(f"{mc}/run", headers=h)
    assert r.status_code == 200, r.text
    assert next(s for s in r.json()["steps"] if s["step"] == "payroll")["status"] == "done"

    sheet = client.get(f"{base(org)}/payroll/2026/11", headers=h).json()
    assert sheet["calculated"] and sheet["entries"][0]["net"] == "8305.00"
    assert sheet["totals"]["income_tax"] == "795.00"
    # contractul cu salarii calculate nu se șterge și nu-și schimbă persoana / tipul
    assert client.delete(f"{base(org)}/contracts/{c['id']}", headers=h).status_code == 409
    other = new_person(client, h, org, "Rusu Maria", "2009876543210")
    changed = contract_body(other["id"], grants, lines)
    assert client.put(f"{base(org)}/contracts/{c['id']}", json=changed, headers=h).status_code == 409
    raised = contract_body(p["id"], grants, lines, gross_amount="11000")
    assert client.put(f"{base(org)}/contracts/{c['id']}", json=raised, headers=h).status_code == 200

    gp = client.post(
        f"{base(org)}/payroll/2026/11/grouped-payments",
        json={"tax_kind": "cnam", "bank_account_id": str(bank.id), "doc_number": "55", "doc_date": "2026-12-03"},
        headers=h,
    )
    assert gp.status_code == 201, gp.text
    doc_id = gp.json()["document_id"]
    assert gp.json()["amount"] == "900.00" and gp.json()["lines"][0]["person_name"] == "Popescu Ion"
    assert len(client.get(f"{base(org)}/payroll/2026/11/grouped-payments", headers=h).json()) == 1
    # ordinul cumulat nu se editează ca un ordin obișnuit, dar se înregistrează pe ruta lui
    po = client.get(f"{base(org)}/payment-orders/{doc_id}", headers=h).json()
    assert po["kind"] == "grouped_tax" and po["tax_kind"] == "cnam"
    preview = client.post(f"{base(org)}/payment-orders/{doc_id}/preview", headers=h).json()
    assert [(x["debit_account"], x["credit_account"], x["amount"]) for x in preview] == [("533", "242", "900.00")]
    assert client.post(f"{base(org)}/payment-orders/{doc_id}/post", headers=h).status_code == 200
    # cât timp există plata, pasul nu se anulează
    assert client.post(f"{mc}/revert", headers=h).status_code == 422
    client.post(f"{base(org)}/payment-orders/{doc_id}/unpost", headers=h)
    assert client.delete(f"{base(org)}/grouped-payments/{doc_id}", headers=h).status_code == 204
    assert client.post(f"{mc}/revert", headers=h).status_code == 200

    rates = client.get(f"{base(org)}/tax-rates?on_date=2026-11-30", headers=h).json()
    assert {r["code"] for r in rates} >= {"INCOME_TAX", "CNAS_EMPLOYER", "WITHHOLDING_FOL"}


def test_plata_catre_persoana_fizica_si_ipc21(api):
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org, "Ceban Vasile", "2005555555555")
    body = {"doc_number": "CH-11", "person_id": p["id"], "payment_kind": "rent", "accrual_date": "2026-11-20",
            "gross": "2000", "budget_line_id": str(lines["chirie"].id)}  # fmt: skip
    r = client.post(f"{base(org)}/individual-payments", json=body, headers=h)
    assert r.status_code == 201, r.text
    doc = r.json()
    assert (doc["income_code"], doc["income_tax"], doc["net"]) == ("FOL", "140.00", "1860.00")
    assert client.post(f"{base(org)}/individual-payments/{doc['document_id']}/post", headers=h).status_code == 200
    # ruta generică de documente îl trimite la ruta lui
    assert client.post(f"{base(org)}/documents/{doc['document_id']}/post", json={"operations": []}, headers=h).status_code in (409, 422)
    report = client.get(f"{base(org)}/reports/ipc21/2026/11", headers=h).json()
    fol = next(x for x in report["table1"] if x["code"] == "FOL")
    assert (fol["c4"], fol["c5"]) == ("2000.00", "140.00")
    assert report["total"]["c5"] == "140.00" and report["control_sum"] == "0.00"
    xml = client.get(f"{base(org)}/reports/ipc21/2026/11/xml", headers=h)
    assert xml.status_code == 200 and b"<r41c5>140.00</r41c5>" in xml.content


def test_izolarea_pe_organizatie(api, db):
    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org)
    c = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).json()

    intruder = make_user(db, "altul@exemplu.md")
    other = make_org(db, intruder, "AO Beta", role=UserRole.chief_accountant)
    foreign_grant = Grant(
        organization_id=other.id, code="X", title="X", funding_type="grant", currency="MDL",
        total_amount=Decimal(1000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
    )  # fmt: skip
    db.add(foreign_grant)
    db.flush()
    foreign_line = BudgetLine(grant_id=foreign_grant.id, code="1", name="X", planned_amount=Decimal(1000))
    db.add(foreign_line)
    db.flush()
    hx = auth_headers(intruder)

    # organizația altcuiva — 404
    for url in ("persons", "contracts", "payroll/2026/11", "reports/ipc21/2026/11", "individual-payments"):
        assert client.get(f"{base(org)}/{url}", headers=hx).status_code == 404
    # din propria organizație nu vede datele celeilalte
    assert client.get(f"{base(other)}/persons", headers=hx).json() == []
    assert client.get(f"{base(other)}/contracts", headers=hx).json() == []
    assert client.get(f"{base(other)}/contracts/{c['id']}", headers=hx).status_code == 404
    assert client.put(f"{base(other)}/persons/{p['id']}", json={"full_name": "Xu Yi", "idnp": IDNP}, headers=hx).status_code == 404
    # nu poate lega persoana / grantul altei organizații
    assert client.post(f"{base(other)}/contracts", json=contract_body(p["id"], grants, lines), headers=hx).status_code == 404
    own_person = new_person(client, hx, other, "Beta Ion", "2001111111111")
    r = client.post(f"{base(other)}/contracts", json=contract_body(own_person["id"], grants, lines), headers=hx)
    assert r.status_code == 422  # grantul primei organizații
    body = {"doc_number": "1", "person_id": own_person["id"], "payment_kind": "rent", "accrual_date": "2026-11-20",
            "gross": "100", "budget_line_id": str(lines["chirie"].id)}  # fmt: skip
    assert client.post(f"{base(other)}/individual-payments", json=body, headers=hx).status_code == 422
    # calculul celeilalte organizații nu include contractele primei
    client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h)
    assert client.get(f"{base(other)}/payroll/2026/11", headers=hx).json()["entries"] == []
    gp = {"tax_kind": "income_tax", "bank_account_id": str(bank.id), "doc_number": "1", "doc_date": "2026-12-01"}
    assert client.post(f"{base(other)}/payroll/2026/11/grouped-payments", json=gp, headers=hx).status_code == 422
    # rolul fără drept de înregistrare
    auditor = make_user(db, "auditor@exemplu.md")
    from app.auth.models import OrganizationMember

    db.add(OrganizationMember(organization_id=org.id, user_id=auditor.id, role=UserRole.auditor))
    db.flush()
    ha = auth_headers(auditor)
    assert client.get(f"{base(org)}/persons", headers=ha).status_code == 200
    assert client.get(f"{base(org)}/persons/{p['id']}", headers=ha).status_code == 403  # IDNP complet — nu
    assert client.post(f"{base(org)}/persons", json={"full_name": "Yu Yi", "idnp": "2002222222222"}, headers=ha).status_code == 403


def test_pontaj_si_indemnizatie_de_boala(api):
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    c = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).json()
    url = f"{base(org)}/payroll-inputs/2026/11"
    listed = client.get(url, headers=h)
    assert listed.status_code == 200, listed.text
    listed = listed.json()
    assert listed[0]["working_days"] == 21 and listed[0]["worked_days"] is None
    # peste zilele lucrătoare ale lunii — refuzat; valid → brut proporțional (10 000 × 10 / 21)
    assert client.put(f"{url}/{c['id']}", json={"worked_days": 22}, headers=h).status_code == 422
    r = client.put(f"{url}/{c['id']}", json={"worked_days": 10, "sick_benefit": "150.00"}, headers=h)
    assert r.status_code == 200 and r.json()["worked_days"] == 10
    mc = f"{base(org)}/month-close/2026/11/steps/payroll"
    assert client.post(f"{mc}/preview", headers=h).json()["total"] == "4761.90"
    assert client.post(f"{mc}/run", headers=h).status_code == 200
    entry = client.get(f"{base(org)}/payroll/2026/11", headers=h).json()["entries"][0]
    assert entry["gross"] == "4761.90" and entry["sick_benefit"] == "150.00"
    assert entry["calc_details"]["timesheet"] is True
    # Tabelul 2 din IPC21 ține contribuțiile lunii calculate: noiembrie (chiar dacă se plătește în decembrie)
    nominal = client.get(f"{base(org)}/reports/ipc21/2026/11", headers=h).json()["nominal"][0]
    assert nominal["sick_benefit"] == "150.00"
    # fără pontaj calculul rămâne cel obișnuit
    assert client.put(f"{url}/{c['id']}", json={"sick_benefit": "0"}, headers=h).status_code == 200
    assert client.post(f"{mc}/preview", headers=h).json()["total"] == "10000.00"
    civil = new_person(client, h, org, "Rusu Maria", "2009876543210")
    cc = client.post(f"{base(org)}/contracts", json={
        "person_id": civil["id"], "type": "civil", "number": "C-1", "start_date": "2026-01-01", "gross_amount": "2000",
        "funding": contract_body(p["id"], grants, lines)["funding"]}, headers=h).json()  # fmt: skip
    assert client.put(f"{url}/{cc['id']}", json={"worked_days": 5}, headers=h).status_code == 422


def test_irm19_xml_prin_api(api):
    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org)
    body = contract_body(p["id"], grants, lines) | {"start_date": "2026-11-03", "end_date": "2027-03-31"}
    assert client.post(f"{base(org)}/contracts", json=body, headers=h).status_code == 201
    r = client.get(f"{base(org)}/reports/irm19/2026/11/xml", headers=h)
    assert r.status_code == 200 and b'TypeName="irm19"' in r.content and b"<c10>03.11.2026</c10>" in r.content
    assert client.get(f"{base(org)}/reports/irm19/2026/13/xml", headers=h).status_code == 422


def test_salariu_de_la_net_la_brut_ca_in_1c(api):
    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org)
    c = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).json()
    r = client.get(f"{base(org)}/contracts/{c['id']}/net-to-gross", params={"year": 2026, "month": 11, "net": "8305"}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["net"] == "8305.00" and abs(float(d["gross"]) - 10000) < 0.2 and "Formula 1C" in d["formula"]
    assert client.get(f"{base(org)}/contracts/{c['id']}/net-to-gross", params={"year": 2026, "month": 13, "net": "1"}, headers=h).status_code == 422


def test_srl_fara_granturi_salariul_pe_activitatea_proprie(api, db):
    """SRL (nu ONG): contractul fără finanțare se calculează pe activitatea proprie — Dt 713 Kt 531 / 533;
    la ONG același contract cere completarea finanțării."""
    from sqlalchemy import select

    from app.catalogs.models import Account
    from app.core.enums import EntityType
    from app.posting.models import EntryLine
    from app.workspaces.models import Organization
    from tests.conftest import make_accounts

    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    body = contract_body(p["id"], grants, lines, start_date="2026-11-01", gross_amount="8000")
    body["funding"] = []
    assert client.post(f"{base(org)}/contracts", json=body, headers=h).status_code == 201
    run = f"{base(org)}/month-close/2026/11/steps/payroll/run"
    r = client.post(run, headers=h)
    assert r.status_code == 422 and "Finanțarea" in r.text  # ONG: finanțarea e obligatorie
    db.get(Organization, org.id).entity_type = EntityType.srl
    make_accounts(db, org, "713")
    db.commit()
    r = client.post(run, headers=h)
    assert r.status_code == 200, r.text
    step = [s for s in r.json()["steps"] if s["step"] == "payroll"][0]
    assert step["status"] == "done" and step["total"] == "8000.00"
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == org.id))}
    got = sorted((codes[e.debit_account_id], codes[e.credit_account_id], str(e.amount)) for e in db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id)))
    assert got == [("531", "533", "720.00"), ("531", "534", "576.60"), ("713", "531", "8000.00"), ("713", "533", "1920.00")], got
    # plata cumulată la SRL: rândurile fără grant (activitatea proprie)
    bank = api[5]
    gp = client.post(f"{base(org)}/payroll/2026/11/grouped-payments", headers=h,
                     json={"tax_kind": "cnas", "bank_account_id": str(bank.id), "doc_number": "77", "doc_date": "2026-12-03"})  # fmt: skip
    assert gp.status_code == 201, gp.text
    assert gp.json()["amount"] == "1920.00" and gp.json()["lines"][0]["grant_id"] is None
    doc_id = gp.json()["document_id"]
    preview = client.post(f"{base(org)}/payment-orders/{doc_id}/preview", headers=h).json()
    assert [(x["debit_account"], x["credit_account"], x["amount"]) for x in preview] == [("533", "242", "1920.00")], preview
    assert client.post(f"{base(org)}/payment-orders/{doc_id}/post", headers=h).status_code == 200


def test_cnas_pe_linie_de_buget_separata(api, db):
    from app.posting.models import EntryLine

    client, h, org, grants, lines, _ = api
    sor = grants["sor"]
    g = client.get(f"{base(org)}/grants/{sor.id}", headers=h).json()
    body = {k: v for k, v in g.items() if k not in ("id", "cnas_budget_line_id")}
    assert client.put(f"{base(org)}/grants/{sor.id}", json={**body, "cnas_budget_line_id": str(lines["own"].id)}, headers=h).status_code == 422
    r = client.put(f"{base(org)}/grants/{sor.id}", json={**body, "cnas_budget_line_id": str(lines["chirie"].id)}, headers=h)
    assert r.status_code == 200 and r.json()["cnas_budget_line_id"] == str(lines["chirie"].id)
    # PUT fără câmp (client vechi): linia rămâne
    assert client.put(f"{base(org)}/grants/{sor.id}", json=body, headers=h).json()["cnas_budget_line_id"] == str(lines["chirie"].id)
    p1, p2 = new_person(client, h, org), new_person(client, h, org, "Rusu Ana", "2009876543210")
    assert client.post(f"{base(org)}/contracts", json=contract_body(p1["id"], grants, lines), headers=h).status_code == 201
    other = contract_body(p2["id"], grants, lines, number="CIM-2")
    other["funding"][0]["cnas_budget_line_id"] = str(lines["sal"].id)  # excepția pe contract: CNAS rămâne pe linia salariului
    c2 = client.post(f"{base(org)}/contracts", json=other, headers=h)
    assert c2.status_code == 201 and c2.json()["funding"][0]["cnas_budget_line_id"] == str(lines["sal"].id)
    bad = contract_body(p2["id"], grants, lines, number="CIM-3", start_date="2027-01-01")
    bad["funding"][0]["cnas_budget_line_id"] = str(lines["own"].id)
    assert client.post(f"{base(org)}/contracts", json=bad, headers=h).status_code == 422
    run = client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h)
    assert run.status_code == 200, run.text
    rows = db.query(EntryLine).filter(EntryLine.grant_id == sor.id, EntryLine.entry_date >= date(2026, 11, 1)).all()
    by_line: dict = {}
    for x in rows:
        by_line.setdefault(x.budget_line_id, []).append(x.amount)
    # 2 × 10 000 brut pe 1.1; CNAS 2 400 pe chirie (contractul 1) și 2 400 pe 1.1 (contractul 2)
    assert by_line[lines["chirie"].id] == [Decimal("2400.00")]  # Dt 716 CNAS al contractului 1
    exp = client.get(f"{base(org)}/budget-execution?grant_id={sor.id}&date_from=2026-11-01&date_to=2026-11-30", headers=h).json()
    spent = {r["code"]: Decimal(r["spent"]) for r in exp}
    assert spent["3.1"] == Decimal("2400.00") and spent["1.1"] == Decimal("22400.00")
    rep = client.get(f"{base(org)}/l5/reports/cost-by-project/2026/11", headers=h)
    assert rep.status_code == 200, rep.text
    rows = {r["budget_line"]: r for r in rep.json()["rows"]}
    assert Decimal(rows["3.1 Chirie"]["cnas"]) == Decimal("2400.00") and Decimal(rows["3.1 Chirie"]["gross"]) == 0


def test_plata_persoana_fizica_srl_fara_granturi(client, db):
    """SRL fără proiecte: linia de buget nu se cere; cheltuiala Dt 713 — Kt 544, impozitul Dt 544 — Kt 534."""
    from sqlalchemy import select

    from app.catalogs.models import Account
    from app.core.enums import EntityType
    from app.posting.models import EntryLine
    from tests.conftest import make_accounts

    user = make_user(db, "srl-pf@exemplu.md")
    org = make_org(db, user, "SRL PF")
    org.entity_type = EntityType.srl
    make_accounts(db, org, "713", "544", "534")
    db.commit()
    h = auth_headers(user)
    p = new_person(client, h, org, "Ceban Vasile", "2005555555555")
    body = {"doc_number": "CH-1", "person_id": p["id"], "payment_kind": "rent", "accrual_date": "2026-11-20", "gross": "2000"}
    r = client.post(f"{base(org)}/individual-payments", json=body, headers=h)
    assert r.status_code == 201, r.text
    assert client.post(f"{base(org)}/individual-payments/{r.json()['document_id']}/post", headers=h).status_code == 200
    codes = {a.id: a.code for a in db.scalars(select(Account).where(Account.organization_id == org.id))}
    got = sorted((codes[e.debit_account_id], codes[e.credit_account_id], str(e.amount)) for e in db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id)))
    assert got == [("544", "534", "140.00"), ("713", "544", "2000.00")], got


def test_alegerea_contractului_arata_unde_lucreaza_persoana(api):
    """Concedii / boală: doar contractele de muncă, fiecare cu proiectul și linia din ziua aleasă; civilul nu apare."""
    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org, name="Testescu Maria")
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines, end_date="2026-06-30"), headers=h).status_code == 201  # fmt: skip
    civil = contract_body(p["id"], grants, lines, type="civil", is_main_job=False, number="CC-1", exemptions=[])
    assert client.post(f"{base(org)}/contracts", json=civil, headers=h).status_code == 201
    got = client.get(f"{base(org)}/contracts/choices", params={"on": "2026-03-10"}, headers=h).json()
    mine = [c for c in got if c["person_id"] == p["id"]]
    assert len(mine) == 1 and mine[0]["active"] and mine[0]["kind"] == "de bază"
    assert mine[0]["projects"] == [f"{grants['sor'].code} · linia {lines['sal'].code}"]
    later = client.get(f"{base(org)}/contracts/choices", params={"on": "2026-08-01"}, headers=h).json()
    assert [c["active"] for c in later if c["person_id"] == p["id"]] == [False]  # încheiat la 30.06
