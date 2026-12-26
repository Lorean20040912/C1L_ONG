"""Importul extraselor în lot: mai multe luni deodată, raport per fișier, fără dubluri la reimport."""

import base64

from sqlalchemy import func, select

from app.bank.models import BankFormat, BankTransaction
from tests.conftest import auth_headers, make_org, make_user
from tests.test_bank import OUR, ong  # noqa: F401  (fixture `ong`)
from tests.test_bank_agroindbank import OTHER, extras


def month_file(day: str, number: str, amount: str, start: str, end: str, direction: str = "out") -> bytes:
    s_d, s_c = (amount, "0.00") if direction == "out" else ("0.00", amount)
    doc = f"""<document><da_extr>{day}</da_extr><nr_dok>{number}</nr_dok><da_dok>{day}</da_dok><ti_dok>PO</ti_dok>
<s_d>{s_d}</s_d><s_c>{s_c}</s_c><pcont>{OUR}</pcont><pkd_fisk>1002600000009</pkd_fisk><pname>AO Alfa</pname>
<bcont>2251234567</bcont><bkd_fisk>1003600000001</bkd_fisk><bname>Furnizor SRL</bname><biban>{OTHER}</biban>
<description>Plata {number}</description><tr_code>110</tr_code></document>"""
    return extras(doc, sold_start=start, sold_end=end, rulaj_debit=s_d, rulaj_credit=s_c, count_doc="1", da_extr=day)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def post_batch(client, h, org, bank, fmt_id, files, dry_run=False):
    return client.post(
        f"/organizations/{org.id}/bank-imports/batch", headers=h,
        json={"bank_account_id": str(bank.id), "format_id": str(fmt_id), "dry_run": dry_run,
              "files": [{"file_name": n, "content_base64": b64(d)} for n, d in files]},
    )  # fmt: skip


def test_lot_mai_multe_luni_cu_raport_si_fara_dubluri(client, db, ong):
    user, org, acc, grant, supplier, donor, bank = ong
    h = auth_headers(user)
    fmt = db.scalars(select(BankFormat).where(BankFormat.bank_name == "Agroindbank")).one()
    nov = month_file("2026-11-04", "101", "100.00", "1000.00", "900.00")
    dec = month_file("2026-12-04", "102", "50.00", "900.00", "850.00")
    jan_gap = month_file("2027-01-05", "103", "10.00", "700.00", "690.00")  # soldul inițial nu continuă din decembrie
    broken = month_file("2027-02-05", "104", "10.00", "690.00", "1.00")  # sold final greșit în antet
    files = [("nov.xml", nov), ("dec.xml", dec), ("ian.xml", jan_gap), ("feb.xml", broken), ("nov_copie.xml", nov)]

    # previzualizare: nu salvează nimic
    dry = post_batch(client, h, org, bank, fmt.id, files, dry_run=True)
    assert dry.status_code == 201 and dry.json()["rows_created"] == 3
    assert db.scalar(select(func.count()).select_from(BankTransaction)) == 0

    r = post_batch(client, h, org, bank, fmt.id, files)
    assert r.status_code == 201, r.text
    body = r.json()
    by_name = {x["file_name"]: x for x in body["reports"]}
    assert (body["files"], body["imported"], body["duplicates"], body["failed"], body["rows_created"]) == (5, 3, 1, 1, 3)
    assert by_name["nov.xml"]["status"] == "imported" and by_name["nov.xml"]["rows_created"] == 1
    assert by_name["nov.xml"]["opening_balance"] == "1000.00" and by_name["nov.xml"]["closing_balance"] == "900.00"
    assert by_name["nov.xml"]["balance_checked"] and by_name["dec.xml"]["warnings"] == []  # sold continuu
    assert "Soldul inițial 700.00" in by_name["ian.xml"]["warnings"][0]
    assert by_name["feb.xml"]["status"] == "error" and "controlul extrasului" in by_name["feb.xml"]["message"]
    assert by_name["nov_copie.xml"]["status"] == "duplicate_file"
    assert db.scalar(select(func.count()).select_from(BankTransaction)) == 3

    # reimportul întregului lot: nicio dublură
    again = post_batch(client, h, org, bank, fmt.id, files).json()
    assert again["rows_created"] == 0 and again["imported"] == 0 and again["duplicates"] == 5 - 1
    assert db.scalar(select(func.count()).select_from(BankTransaction)) == 3

    # același rând într-un fișier cu alt conținut (extras recalculat) nu se dublează
    nov2 = month_file("2026-11-04", "101", "100.00", "1000.00", "900.00").replace(b"<description>Plata 101", b"<description>Plata 101 ")
    r2 = post_batch(client, h, org, bank, fmt.id, [("nov_v2.xml", nov2)]).json()
    assert r2["reports"][0]["status"] == "duplicate_rows" and r2["rows_created"] == 0
    assert db.scalar(select(func.count()).select_from(BankTransaction)) == 3


def test_lot_izolat_pe_organizatii(client, db, ong):
    user, org, acc, grant, supplier, donor, bank = ong
    fmt = db.scalars(select(BankFormat).where(BankFormat.bank_name == "Agroindbank")).one()
    stranger = make_user(db, "altul@exemplu.md")
    other = make_org(db, stranger, "AO Beta")
    files = [("nov.xml", month_file("2026-11-04", "101", "100.00", "1000.00", "900.00"))]
    assert post_batch(client, auth_headers(stranger), other, bank, fmt.id, files).status_code == 422  # cont bancar străin
    assert post_batch(client, auth_headers(stranger), org, bank, fmt.id, files).status_code == 404  # nu e membru
