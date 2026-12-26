"""Import 1C pe formate (CSV, Excel, XML de obiecte 1C): previzualizare, mapare, erori, idempotență, .dt refuzat."""

import base64
import io

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.catalogs.models import Account, Counterparty
from app.documents.models import Document
from app.grants.models import CostItem
from app.onec_import.formats import parse_file
from app.onec_import.service import ImportFormatError
from tests.conftest import auth_headers, make_org, make_user

CSV = """[conturi]
cod;denumire;tip
221;Creanțe comerciale;activ
521;Datorii comerciale;pasiv
242;Conturi bancare;activ
[contrapartide]
denumire;idno;adresa
Client SRL;1003600000001;Chișinău
[solduri]
cont;debit;credit;data;contrapartida
221;1 500,50;0;2026-01-01;1003600000001
242;8000;0;2026-01-01;
521;0;9500,50;2026-01-01;
[articole]
denumire;articol 5-con
Servicii comunale;040
[documente]
numar;data;contrapartida;idno contrapartida;suma
F-17;15.03.2026;Furnizor SA;1002600000002;612,40
"""


def b64(data: bytes | str) -> str:
    return base64.b64encode(data.encode() if isinstance(data, str) else data).decode()


@pytest.fixture
def org(db):
    user = make_user(db, "imp1c@exemplu.md")
    return user, make_org(db, user, "AO Import1C")


def url(org, tail):
    return f"/organizations/{org.id}/onec-import/{tail}"


def test_csv_previzualizare_si_import_idempotent(client, db, org):
    user, o = org
    h = auth_headers(user)
    body = {"filename": "export.csv", "content_base64": b64(CSV)}
    prev = client.post(url(o, "preview"), json=body, headers=h).json()
    assert prev["accounts"]["total"] == 3 and prev["balances"]["total"] == 3
    assert prev["documents"]["total"] == 1 and prev["articles"]["total"] == 1 and prev["errors"] == []

    for _ in range(2):  # al doilea import nu dublează nimic
        r = client.post(url(o, "runs/file"), json=body, headers=h)
        assert r.status_code == 201, r.text
    stats = r.json()["stats"]
    assert stats["documents"] == {"created": 0, "skipped": 1}
    assert db.scalar(select(func.count()).select_from(Counterparty).where(Counterparty.organization_id == o.id)) == 2
    assert db.scalar(select(func.count()).select_from(CostItem).where(CostItem.organization_id == o.id)) == 1
    assert db.scalar(select(func.count()).select_from(Document).where(Document.organization_id == o.id, Document.doc_number == "F-17")) == 1
    assert db.scalar(select(func.count()).select_from(Account).where(Account.organization_id == o.id, Account.code == "221")) == 1


def test_mapare_conturi_si_erori_pe_randuri(client, db, org):
    user, o = org
    h = auth_headers(user)
    csv_text = "cod;denumire\n2211;Creanțe\n;fără cod\n"
    body = {"filename": "c.csv", "content_base64": b64(csv_text), "account_map": {"2211": "221"}}
    prev = client.post(url(o, "preview"), json=body, headers=h).json()
    assert prev["accounts"]["rows"][0]["code"] == "221" and len(prev["errors"]) == 1
    assert client.post(url(o, "runs/file"), json=body, headers=h).status_code == 422  # erori → refuz implicit
    ok = client.post(url(o, "runs/file"), json={**body, "skip_errors": True}, headers=h)
    assert ok.status_code == 201 and ok.json()["stats"]["skipped_errors"]


def test_solduri_fara_data_cer_data_din_cerere(client, org):
    user, o = org
    h = auth_headers(user)
    csv_text = "[conturi]\ncod;denumire\n242;Banca\n[solduri]\ncont;debit;credit\n242;100;0\n"
    prev = client.post(url(o, "preview"), json={"filename": "s.csv", "content_base64": b64(csv_text)}, headers=h).json()
    assert prev["errors"]
    fixed = client.post(url(o, "preview"), json={"filename": "s.csv", "content_base64": b64(csv_text), "balance_date": "2026-01-01"}, headers=h).json()
    assert fixed["errors"] == [] and fixed["balances"]["date"] == "2026-01-01"


def test_excel_si_xml_1c():
    wb = Workbook()
    ws = wb.active
    ws.title = "Conturi"
    ws.append(["Cod", "Denumire"])
    ws.append(["221", "Creanțe"])
    ws2 = wb.create_sheet("Contrapartide")
    ws2.append(["Denumire", "IDNO"])
    ws2.append(["Client SRL", "1003600000001"])
    buf = io.BytesIO()
    wb.save(buf)
    p = parse_file("export.xlsx", buf.getvalue())
    assert [a.code for a in p.accounts] == ["221"] and p.counterparties[0].idno == "1003600000001"

    xml = """<V8Exch><ChartOfAccountsObject.Хозрасчетный><Code>521</Code><Description>Datorii</Description></ChartOfAccountsObject.Хозрасчетный>
    <CatalogObject.Контрагенты><Ref>22222222-2222-2222-2222-222222222222</Ref><Description>Furnizor SA</Description><ИНН>1002600000002</ИНН></CatalogObject.Контрагенты></V8Exch>"""
    p = parse_file("v8.xml", xml.encode())
    assert p.accounts[0].code == "521" and str(p.counterparties[0].guid).startswith("22222222")


def test_dt_refuzat_si_format_necunoscut():
    with pytest.raises(ImportFormatError, match="format închis"):
        parse_file("copie.dt", b"\x00\x01")
    with pytest.raises(ImportFormatError, match="Toată baza"):
        parse_file("1Cv8.1CD", b"1CDBMSV8" + b"\x00" * 16)
    with pytest.raises(ImportFormatError):
        parse_file("x.csv", b"a;b\n1;2\n")


def test_rol_si_izolare(client, db, org):
    user, o = org
    other = make_user(db, "alt@exemplu.md")
    o2 = make_org(db, other, "AO Alta")
    r = client.post(url(o, "preview"), json={"filename": "c.csv", "content_base64": b64(CSV)}, headers=auth_headers(other))
    assert r.status_code in (403, 404)
