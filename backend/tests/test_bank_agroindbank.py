"""Extrasul XML Agroindbank („AGRN…MDL.xml”): fișier sintetic cu structura băncii, fără date reale."""

import base64
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.bank.models import BankFormat
from app.bank.parsers import ParseError, is_agroindbank_xml, parse_statement
from app.core.enums import PaymentDirection
from tests.test_bank import OUR, do_import, ong  # noqa: F401  (fixture `ong`)

OTHER = "MD11ML000000002251234567"


def extras(documents: str, **head) -> bytes:
    h = {
        "cont": OUR, "bic": "AGRNMD2X", "da_extr": "2026-11-04", "etapa": "1", "da_prec": "2026-11-03",
        "sold_start": "1000.00", "rulaj_debit": "1250.50", "rulaj_credit": "5000.00", "sold_end": "4749.50", "count_doc": "2",
    }  # fmt: skip
    h.update(head)
    head_xml = "".join(f"<{k}>{v}</{k}>" for k, v in h.items())
    return (f'<?xml version="1.0" encoding="utf-8"?><Extras><head>{head_xml}</head><documents>{documents}</documents></Extras>').encode()


DOC_OUT = f"""<document><da_extr>2026-11-04</da_extr><nr_dok>101</nr_dok><da_dok>2026-11-03</da_dok><ti_dok>PO</ti_dok>
<s_d>1250.50</s_d><s_c>0.00</s_c><pcont>{OUR}</pcont><pkd_fisk>1002600000009</pkd_fisk><pname>AO Alfa</pname>
<bcont>2251234567</bcont><bkd_fisk>1003600000001</bkd_fisk><bname>Furnizor SRL</bname><biban>{OTHER}</biban><bbic>MOLDMD2X</bbic>
<description>Plata factura AA1</description><tr_type>01</tr_type><tr_code>110</tr_code><reference>REF1</reference></document>"""
DOC_IN = f"""<document><da_extr>2026-11-04</da_extr><nr_dok>7</nr_dok><da_dok>2026-11-04</da_dok><ti_dok>PO</ti_dok>
<s_d>0.00</s_d><s_c>5000.00</s_c><pcont>MD77VI000000002250000001</pcont><pkd_fisk>1002600000001</pkd_fisk><pname>Fundatia Donator</pname>
<bcont>{OUR}</bcont><bkd_fisk>1002600000009</bkd_fisk><bname>AO Alfa</bname><biban>{OUR}</biban><bbic>AGRNMD2X</bbic>
<description>Transa 1</description><tr_type>02</tr_type><tr_code>120</tr_code><reference>REF2</reference></document>"""


def test_autodetectare_si_parsare():
    data = extras(DOC_OUT + DOC_IN)
    assert is_agroindbank_xml(data) and not is_agroindbank_xml(b"<ROWDATA><ROW/></ROWDATA>")
    # chiar cu un profil XML „generic” (rădăcină ROWDATA), fișierul băncii e recunoscut singur
    result = parse_statement(data, "xml", "utf-8", {"parser": "xml_rowdata", "row_tag": "ROW"}, OUR)
    assert result.errors == [] and result.control["count_doc"] == "2"
    out, inc = result.rows
    assert out.direction == PaymentDirection.outgoing and out.amount == Decimal("1250.50")
    assert out.counterparty_idno == "1003600000001" and out.counterparty_name == "Furnizor SRL"
    assert out.counterparty_iban == OTHER and out.doc_number == "101" and out.purpose == "Plata factura AA1"
    assert out.tx_code == "110" and out.account == OUR and out.tx_date.isoformat() == "2026-11-03"
    assert inc.direction == PaymentDirection.incoming and inc.amount == Decimal("5000.00")
    assert inc.counterparty_idno == "1002600000001" and inc.counterparty_iban == "MD77VI000000002250000001"


@pytest.mark.parametrize(
    "head, text",
    [
        ({"sold_end": "4749.00"}, "sold final"),
        ({"count_doc": "3"}, "3 documente"),
        ({"rulaj_debit": "1250.00", "sold_end": "4750.00"}, "rulaj debit"),
    ],
)
def test_controlul_soldurilor_si_al_documentelor(head, text):
    with pytest.raises(ParseError, match=text):
        parse_statement(extras(DOC_OUT + DOC_IN, **head), "xml", "utf-8", {"parser": "agroindbank_xml"}, OUR)


def test_alt_cont_si_document_fara_suma():
    with pytest.raises(ParseError, match="nu al celui ales"):
        parse_statement(extras(DOC_OUT + DOC_IN), "xml", "utf-8", {"parser": "agroindbank_xml"}, "MD99AG000000000000000001")
    bad = "<document><da_dok>2026-11-03</da_dok><s_d>0.00</s_d><s_c>0.00</s_c></document>"
    result = parse_statement(
        extras(bad, rulaj_debit="0.00", rulaj_credit="0.00", sold_end="1000.00", count_doc="1"),
        "xml", "utf-8", {"parser": "agroindbank_xml"}, OUR,
    )  # fmt: skip
    assert result.rows == [] and "exact una" in result.errors[0]["error"]


def test_import_prin_api_cu_profilul_agroindbank(client, db, ong):
    user, org, acc, grant, supplier, donor, bank = ong
    from tests.conftest import auth_headers

    h = auth_headers(user)
    fmt = db.scalars(select(BankFormat).where(BankFormat.bank_name == "Agroindbank")).one()
    assert fmt.layout == {"parser": "agroindbank_xml"} and fmt.file_type == "xml"
    content = base64.b64encode(extras(DOC_OUT + DOC_IN)).decode()
    r = do_import(client, h, org, bank, fmt.id, content)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["rows_created"] == 2 and body["rows_failed"] == 0
    assert do_import(client, h, org, bank, fmt.id, content).json()["rows_skipped"] == 2  # reimport: deduplicare
    r = do_import(client, h, org, bank, fmt.id, base64.b64encode(extras(DOC_OUT + DOC_IN, sold_end="1.00")).decode())
    assert r.status_code == 422 and "controlul extrasului" in r.json()["detail"]
