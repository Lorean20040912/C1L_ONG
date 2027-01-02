"""„Completează CPAS automat”: din declarațiile XML (IPC21 Tabelul 2, IRM19), din importul 1C și verificarea la
introducere. Date inventate (IDNP 2099…)."""

import base64
import io
import zipfile

from sqlalchemy import select

from app.audit.models import AuditLog
from app.core import crypto
from app.onec_import.infobase_import import run_import
from app.payroll.models import Person
from tests.conftest import auth_headers, make_org, make_user

A, B, C, D, E = "2099000000041", "2099000000058", "2099000000066", "2099000000074", "2099000000082"


def ipc21_xml(rows: list[tuple[str, str]]) -> bytes:
    """Ca în IPC21: anexa `dinamicTable` are c3/c4 cu sume (nu IDNP), Tabelul 2 `dinamicTable2` are IDNP și CPAS."""
    t2 = "".join(f'<row line="{i}"><c1>{i}</c1><c2>Persoană {i}</c2><c3>{idnp}</c3><c4>{cpas}</c4></row>' for i, (idnp, cpas) in enumerate(rows, 1))
    return (f'<?xml version="1.0"?><dec TypeName="IPC21"><dinamicTable><row line="1"><c1>1</c1><c2>0100</c2><c3>1500.00</c3>'
            f"<c4>120.00</c4></row></dinamicTable><dinamicTable2>{t2}</dinamicTable2></dec>").encode()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_din_declaratii_previzualizare_si_completare(client, db):
    user = make_user(db, "cpas@exemplu.md")
    org = make_org(db, user, "AO CPAS Test")
    h = auth_headers(user)
    people = {}
    for idnp, name, cpas in ((A, "Fără CPAS", None), (B, "Același", "555000111"), (C, "Alt CPAS", "555000222"), (E, "Două variante", None)):
        p = Person(organization_id=org.id, full_name=name, idnp_enc=crypto.encrypt(idnp), cpas=cpas)
        db.add(p)
        people[idnp] = p
    db.flush()
    one = ipc21_xml([(A, "777000333"), (B, "555000111"), (C, "999000444"), (D, "123456789"), (E, "111111111")])
    irm19 = f'<dec TypeName="irm19"><dinamicTable><row line="1"><c3>{E}</c3><c4>222222222</c4></row></dinamicTable></dec>'.encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("2026/irm19.xml", irm19)
    files = [{"file_name": "ipc21-2026-11.xml", "content_base64": b64(one)}, {"file_name": "declaratii.zip", "content_base64": b64(buf.getvalue())},
             {"file_name": "stricat.xml", "content_base64": b64(b"<nu e xml")}]  # fmt: skip
    url = f"/organizations/{org.id}/persons/cpas-fill"
    r = client.post(f"{url}/preview", json={"files": files}, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    by = {x["person_name"] or x["idnp_masked"]: x for x in out["rows"]}
    assert by["Fără CPAS"]["status"] == "fill" and by["Fără CPAS"]["found_cpas"] == "777000333"
    assert by["Același"]["status"] == "same" and by["Alt CPAS"]["status"] == "conflict"
    assert by["Două variante"]["status"] == "ambiguous"
    assert by[crypto.mask(D)]["status"] == "not_found"
    assert all(A not in x["idnp_masked"] for x in out["rows"])  # IDNP doar mascat
    assert out["files_read"] == 2 and any("stricat.xml" in e for e in out["errors"])
    assert people[A].cpas is None  # previzualizarea nu scrie
    r = client.post(f"{url}/apply", json={"files": files, "person_ids": []}, headers=h)
    assert r.status_code == 200 and r.json()["filled"] == 0  # nimic bifat → nimic scris
    r = client.post(f"{url}/apply", json={"files": files}, headers=h)
    assert r.status_code == 200 and r.json()["filled"] == 1
    db.expire_all()
    assert db.get(Person, people[A].id).cpas == "777000333"
    assert db.get(Person, people[C].id).cpas == "555000222"  # conflictul nu se suprascrie
    assert db.get(Person, people[E].id).cpas is None
    logs = list(db.scalars(select(AuditLog).where(AuditLog.organization_id == org.id, AuditLog.entity == "persons")))
    assert logs and all(A not in str(x.new_values) for x in logs)


def test_verificarea_la_introducere(client, db):
    user = make_user(db, "cpas2@exemplu.md")
    org = make_org(db, user, "AO CPAS Doi")
    h = auth_headers(user)
    base = f"/organizations/{org.id}/persons"
    assert client.post(base, json={"full_name": "Test Unu", "idnp": A, "cpas": "12A45"}, headers=h).status_code == 422
    r = client.post(base, json={"full_name": "Test Unu", "idnp": A, "cpas": " 123 456 789 "}, headers=h)
    assert r.status_code == 201 and r.json()["cpas"] == "123456789" and r.json()["cpas_warning"] is None
    r = client.post(base, json={"full_name": "Test Doi", "idnp": B, "cpas": "123"}, headers=h)
    assert r.status_code == 201 and "scurt" in r.json()["cpas_warning"]
    r = client.post(base, json={"full_name": "Test Trei", "idnp": C, "cpas": C}, headers=h)
    assert "IDNP" in r.json()["cpas_warning"]
    assert client.post(base, json={"full_name": "Test Patru", "idnp": D, "cpas": ""}, headers=h).json()["cpas"] is None


def test_cpas_din_importul_1c_doar_unde_lipseste(db):
    from tests.test_onec_infobase_hr import P, _ib

    user = make_user(db, "cpas1c@exemplu.md")
    org = make_org(db, user, "AO CPAS 1C")
    ib = _ib()
    ib.catalogs["person"] = [{**ib.catalogs["person"][0], "cpas": "444000555"}]
    run_import(db, organization_id=org.id, user_id=user.id, ib=ib)
    p = db.scalar(select(Person).where(Person.organization_id == org.id))
    assert p.cpas == "444000555"
    p.cpas = "444000999"  # corectat de mână: reimportul nu-l schimbă
    db.flush()
    ib2 = _ib()
    ib2.catalogs["person"] = [{**ib2.catalogs["person"][0], "cpas": "444000555"}]
    run_import(db, organization_id=org.id, user_id=user.id, ib=ib2)
    db.expire_all()
    assert db.get(Person, p.id).cpas == "444000999"
    assert P  # ghidul persoanei din 1C, același la ambele importuri
