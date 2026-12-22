"""Importul din bazele anterioare: nomenclatorul cu stocurile, angajații, mijloacele fixe cu amortizarea."""

import base64
import io

from openpyxl import Workbook
from sqlalchemy import select

from app.core import crypto
from app.fixed_assets.models import FixedAsset
from app.month_close.depreciation import accumulated
from app.payroll.models import Person
from app.stocks.models import StockItem
from tests.conftest import auth_headers, make_accounts, make_org, make_user

CSV = """[conturi]
cod;denumire;tip
[solduri]
cont;debit;credit;data
211;1 250,00;0;2026-01-01
123;60000;0;2026-01-01
124;0;15000;2026-01-01
[stocuri]
cod;denumire;u.m.;cont;cantitate;suma
M01;Hârtie A4;top;211;10;750,00
M02;Toner HP 85A;buc;211;2;500,00
[angajati]
nr tabelar;nume prenume;idnp;data nasterii;sex
7;Popescu Ion (fictiv);2099000000017;1985-04-12;M
8;Rusu Ana (fictiv);2099000000028;;F
[mijloace fixe]
nr inventar;denumire;valoare initiala;amortizare acumulata;data punerii in functiune;durata de utilizare;cont
MF-001;Autoturism (demo);60000;15000;2024-03-15;60;123
"""


def b64(data):
    return base64.b64encode(data.encode() if isinstance(data, str) else data).decode()


def _org(db):
    user = make_user(db, "reg1c@exemplu.md")
    org = make_org(db, user, "AO Registre")
    make_accounts(db, org, "211", "217", "123", "124")
    return user, org, auth_headers(user), f"/organizations/{org.id}/onec-import"


def test_stocuri_angajati_mf_cu_solduri(client, db):
    user, org, h, base = _org(db)
    body = {"filename": "baza.csv", "content_base64": b64(CSV)}
    prev = client.post(f"{base}/preview", json=body, headers=h).json()
    assert prev["errors"] == [] and prev["ok"], prev
    assert prev["items"]["total"] == 2 and prev["persons"]["total"] == 2 and prev["assets"]["total"] == 1
    assert "2099000000017" not in str(prev)  # IDNP-ul se arată mascat
    for _ in range(2):  # repetat: fără dubluri
        r = client.post(f"{base}/runs/file", json=body, headers=h)
        assert r.status_code == 201, r.text
    st = r.json()["stats"]
    assert st["items"] == {"created": 0, "updated": 2, "with_stock": 2} and st["persons"]["updated"] == 2
    db.expire_all()
    hartie = db.scalar(select(StockItem).where(StockItem.organization_id == org.id, StockItem.code == "M01"))
    assert hartie.unit == "top" and hartie.item_kind == "material"
    # stocul de carte: cantitatea și valoarea pe bun (analitica „item” pe 211), cum le folosesc depozitul și inventarierea
    bb = client.get(f"/organizations/{org.id}/depozit/book-balance", params={"item_id": str(hartie.id)}, headers=h).json()
    assert float(bb["quantity"]) == 10 and float(bb["amount"]) == 750
    ion = db.scalar(select(Person).where(Person.organization_id == org.id, Person.tab_number == "7"))
    assert crypto.decrypt(ion.idnp_enc) == "2099000000017" and ion.gender == "M" and str(ion.birth_date) == "1985-04-12"
    mf = db.scalar(select(FixedAsset).where(FixedAsset.organization_id == org.id, FixedAsset.inventory_no == "MF-001"))
    assert mf.initial_cost == 60000 and mf.useful_life_months == 60 and str(mf.depreciation_start) == "2024-04-01"
    assert accumulated(db, org.id, [mf.id]) == {mf.id: 15000}  # amortizarea lunară continuă de aici


def test_balanta_diferita_de_detalii_se_refuza(client, db):
    user, org, h, base = _org(db)
    bad = CSV.replace("211;1 250,00;0", "211;1 300,00;0")
    r = client.post(f"{base}/runs/file", json={"filename": "b.csv", "content_base64": b64(bad)}, headers=h)
    assert r.status_code == 422 and "211" in r.json()["detail"] and "1250" in r.json()["detail"].replace(".00", "")


def test_excel_pe_foi_fara_balanta_si_cont_necunoscut(client, db):
    user, org, h, base = _org(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "Nomenclator"
    ws.append(["Cod", "Denumire", "UM", "Cantitate", "Suma", "Data"])
    ws.append(["T1", "Apă plată 0,5 l", "buc", 24, 290.4, "01.01.2026"])
    ws2 = wb.create_sheet("Mijloace fixe")
    ws2.append(["Nr inventar", "Denumire", "Valoare initiala", "Amortizare", "Cont"])
    ws2.append(["MF-9", "Server (demo)", 30000, 0, "1239"])
    buf = io.BytesIO()
    wb.save(buf)
    body = {"filename": "baza.xlsx", "content_base64": b64(buf.getvalue())}
    prev = client.post(f"{base}/preview", json=body, headers=h).json()
    assert prev["register_unknown_accounts"] == ["1239"] and not prev["ok"]
    assert client.post(f"{base}/runs/file", json=body, headers=h).status_code == 422
    ws2["E2"] = "123"
    buf = io.BytesIO()
    wb.save(buf)
    r = client.post(f"{base}/runs/file", json={**body, "content_base64": b64(buf.getvalue())}, headers=h)
    assert r.status_code == 201, r.text
    apa = db.scalar(select(StockItem).where(StockItem.organization_id == org.id, StockItem.code == "T1"))
    bb = client.get(f"/organizations/{org.id}/depozit/book-balance", params={"item_id": str(apa.id)}, headers=h).json()
    assert float(bb["quantity"]) == 24 and float(bb["amount"]) == 290.4  # fără balanță: soldul se pune din detalii


def test_xml_obiecte_1c_nomenclator_persoane_mf(client, db):
    user, org, h, base = _org(db)
    xml = """<?xml version="1.0"?><Data>
<CatalogObject.Номенклатура><Code>00017</Code><Description>Detergent 5 l</Description></CatalogObject.Номенклатура>
<CatalogObject.ФизическиеЛица><Code>12</Code><Description>Ciobanu Vera (fictiv)</Description><IDNP>2099000000039</IDNP>
<ДатаРождения>1990-01-02T00:00:00</ДатаРождения><Пол>Женский</Пол></CatalogObject.ФизическиеЛица>
<CatalogObject.ОсновныеСредства><ИнвентарныйНомер>INV-5</ИнвентарныйНомер><Description>Copiator (demo)</Description></CatalogObject.ОсновныеСредства>
</Data>"""
    prev = client.post(f"{base}/preview", json={"filename": "export.xml", "content_base64": b64(xml)}, headers=h).json()
    assert prev["errors"] == [], prev["errors"]
    assert (prev["items"]["total"], prev["persons"]["total"], prev["assets"]["total"]) == (1, 1, 1)
    r = client.post(f"{base}/runs/file", json={"filename": "export.xml", "content_base64": b64(xml)}, headers=h)
    assert r.status_code == 201, r.text
    vera = db.scalar(select(Person).where(Person.organization_id == org.id, Person.tab_number == "12"))
    assert vera.gender == "F"
