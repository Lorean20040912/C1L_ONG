"""Facturile primite din e-Factura: lista cu furnizor / sumă / starea, înregistrarea în bloc cu motivul pentru cele
care nu se pot înregistra. Date inventate."""

from sqlalchemy import select

from app.catalogs.models import Account
from app.documents.models import Invoice, InvoiceLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user
from tests.test_efactura import XML


def test_primite_lista_si_inregistrare_in_bloc(client, db):
    user = make_user(db, "primite@exemplu.md")
    o = make_org(db, user, "SRL Primite Demo")
    from app.core.enums import EntityType

    o.entity_type = EntityType.srl
    make_accounts(db, o, "713", "521", "534", "211")
    h = auth_headers(user)
    base = f"/organizations/{o.id}/efactura"
    assert client.post(f"{base}/import", json={"xml": XML}, headers=h).status_code == 201
    xml2 = XML.replace("EF-0001", "EF-0002").replace("AB-123", "AB-124")
    assert client.post(f"{base}/import", json={"xml": xml2}, headers=h).status_code == 201
    rows = client.get(f"{base}/received?only_open=true", headers=h).json()
    assert {r["doc_number"] for r in rows} == {"AB-123", "AB-124"}
    r0 = next(r for r in rows if r["doc_number"] == "AB-123")
    assert r0["supplier"] == "Furnizor SRL" and r0["total"] == "250.50" and r0["lines"] == 2 and not r0["is_posted"]
    # un rând fără cont la AB-124; la AB-123 toate rândurile primesc contul 713
    acc = db.scalar(select(Account).where(Account.organization_id == o.id, Account.code == "713"))
    for r in rows:
        inv = db.scalar(select(Invoice).where(Invoice.document_id == r["document_id"]))
        for ln in db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == inv.id)):
            ln.account_id = None if (r["doc_number"] == "AB-124" and ln.position == 1) else acc.id
    db.commit()
    rows = client.get(f"{base}/received", headers=h).json()
    assert next(r for r in rows if r["doc_number"] == "AB-124")["lines_without_account"] == 1
    res = client.post(f"{base}/received/post", headers=h, json={"document_ids": [r["document_id"] for r in rows]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body == {"posted": 2, "errors": {}}  # rândul fără cont primește contul implicit al tipului de rând
    open_ = client.get(f"{base}/received?only_open=true", headers=h).json()
    assert open_ == []
    again = client.post(f"{base}/received/post", headers=h, json={"document_ids": [r["document_id"] for r in rows]}).json()
    assert again == {"posted": 0, "errors": {}}  # cele înregistrate se sar
    other = make_org(db, user, "Alt SRL")
    foreign = client.post(f"/organizations/{other.id}/efactura/received/post", headers=h, json={"document_ids": [rows[0]["document_id"]]}).json()
    assert foreign["posted"] == 0 and foreign["errors"]


def test_primite_ong_motivul_ramane(client, db):
    user = make_user(db, "primite-ong@exemplu.md")
    o = make_org(db, user, "AO Primite Demo")
    h = auth_headers(user)
    base = f"/organizations/{o.id}/efactura"
    doc_id = client.post(f"{base}/import", json={"xml": XML}, headers=h).json()["document_id"]
    res = client.post(f"{base}/received/post", headers=h, json={"document_ids": [doc_id]}).json()
    assert res["posted"] == 0 and "linia de buget" in res["errors"]["AB-123"]
