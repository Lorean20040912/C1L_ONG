"""Importul bugetului pe cheltuieli din Excel / CSV: sumă pe an sau pe luni, articole noi create, previzualizare. Date inventate."""

import base64
import io
from decimal import Decimal as D

import pytest
from openpyxl import Workbook

from app.grants.cost_budgets import parse_budget_table
from app.onec_import.formats import ImportFormatError
from tests.conftest import auth_headers, make_org, make_user


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_forme_de_tabel():
    rows, notes = parse_budget_table("b.csv", "Articol;Buget\nChirie;24 000,00\nComunicații;3.600,50\nTotal;27600,5\n".encode())
    assert rows == [("Chirie", D("24000.00")), ("Comunicații", D("3600.50"))] and notes == []
    months = "Denumirea,ian,feb,mar,apr,mai,iun,iul,aug,sep,oct,noi,dec\nTransport," + ",".join(["100"] * 12) + "\nGol,,,,,,,,,,,,\n"
    rows, notes = parse_budget_table("b.csv", months.encode())
    assert rows == [("Transport", D("1200.00"))] and notes == ["„Gol”: fără sumă, sărit"]
    ru = "Статья\tСумма\nАренда\t1000\n".encode("cp1251")
    assert parse_budget_table("b.txt", ru)[0] == [("Аренда", D("1000.00"))]
    data = xlsx([["Bugetul firmei 2027"], [], ["Nr", "Articol", "Suma, lei"], [1, "Chirie", 12000], [2, "Publicitate", 5000.5], [None, "Total", 17000.5]])
    assert parse_budget_table("buget.xlsx", data)[0] == [("Chirie", D("12000.00")), ("Publicitate", D("5000.50"))]
    with pytest.raises(ImportFormatError, match="Articol"):
        parse_budget_table("x.csv", b"a;b\n1;2\n")


def test_import_previzualizare_si_aplicare(client, db):
    user = make_user(db, "buget@exemplu.md")
    org = make_org(db, user, "SRL Buget Demo")
    h = auth_headers(user)
    url = f"/organizations/{org.id}/cost-budgets"
    content = base64.b64encode("Articol;Buget\nChirie;24000\nchirie;1000\nComunicatii;3600\n".encode()).decode()
    pv = client.post(f"{url}/import", headers=h, json={"file_name": "b.csv", "content_base64": content, "year": 2027}).json()
    assert pv["applied"] is False and pv["created_items"] == 2
    assert {r["name"]: r["amount"] for r in pv["rows"]} == {"Chirie": "25000.00", "Comunicatii": "3600.00"}
    assert client.get(f"{url}?year=2027", headers=h).json() == []  # previzualizarea nu scrie
    ok = client.post(f"{url}/import", headers=h, json={"file_name": "b.csv", "content_base64": content, "year": 2027, "apply": True})
    assert ok.status_code == 200, ok.text
    plans = {r["name"]: r["plan"] for r in ok.json()["budgets"]}
    assert plans == {"Chirie": "25000.00", "Comunicatii": "3600.00"}
    # a doua oară: articolele există (fără dubluri), bugetul se înlocuiește
    content2 = base64.b64encode("Articol;Buget\nCHIRIE;30000\n".encode()).decode()
    again = client.post(f"{url}/import", headers=h, json={"file_name": "b.csv", "content_base64": content2, "year": 2027, "apply": True}).json()
    assert again["created_items"] == 0 and {r["name"]: r["plan"] for r in again["budgets"]}["Chirie"] == "30000.00"
    bad = client.post(f"{url}/import", headers=h, json={"file_name": "b.csv", "content_base64": base64.b64encode(b"x;y\n").decode(), "year": 2027})
    assert bad.status_code == 422
