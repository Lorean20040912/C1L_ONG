"""Numărul facturii se scrie cum e tipărit („EAA1234567”): seria (literele) se păstrează separat, pentru registrul TVA,
iar pe ecran și la căutare apare numărul întreg. Date inventate."""

import base64

from app.fix6.models import ScannedFile
from app.fix6.scans import full_number, split_number
from tests.conftest import auth_headers, make_org, make_user

PDF = base64.b64encode(b"%PDF-1.4 seria").decode()


def test_seria_si_numarul():
    assert split_number("EAA1234567") == ("EAA", "1234567")
    assert split_number("eaa 1234567") == ("EAA", "1234567")
    assert split_number("ABC-000123") == ("ABC", "000123")
    assert split_number("1234567") == (None, "1234567")
    assert split_number("Factura") == (None, "Factura")
    assert full_number("EAA", "1234567") == "EAA1234567"
    assert full_number("EAA", "EAA1234567") == "EAA1234567"
    assert full_number(None, "1234567") == "1234567"


def test_scanul_arata_si_pastreaza_seria(db, client):
    user = make_user(db, "seria@test.md")
    org = make_org(db, user, "SRL Seria")
    h, url = auth_headers(user), f"/organizations/{org.id}/scanned-documents"
    scan = client.post(url, json={"file_name": "f.pdf", "mime_type": "application/pdf", "content_base64": PDF}, headers=h).json()
    # AI a citit seria separat de număr: fișa arată numărul întreg, cum e pe factură
    sf = db.get(ScannedFile, scan["id"])
    sf.ai_fields = {"series": "EAA", "doc_number": "7734521"}
    db.flush()
    r = client.patch(f"{url}/{scan['id']}", json={"doc_number": "7734521"}, headers=h).json()
    assert r["doc_number"] == "7734521"  # contabilul a scris fără serie: rămâne fără
    r = client.patch(f"{url}/{scan['id']}", json={"doc_number": "EAB 7734521"}, headers=h).json()
    assert r["doc_number"] == "EAB7734521"
    db.expire_all()
    assert db.get(ScannedFile, scan["id"]).ai_fields["series"] == "EAA"  # ce a citit AI rămâne, pentru comparare
    hub = client.get(f"/organizations/{org.id}/invoice-hub?side=purchase&q=EAB7734521", headers=h).json()
    assert [x["number"] for x in hub["rows"]] == ["EAB7734521"]


def test_numerele_cu_bara_nu_se_confunda(db, client):
    from datetime import date

    from app.catalogs.models import Counterparty
    from app.core.enums import DocumentType
    from app.documents.duplicates import duplicate_invoice
    from app.documents.models import Document

    user = make_user(db, "bara@test.md")
    org = make_org(db, user, "SRL Bara")
    cp = Counterparty(organization_id=org.id, name="Furnizor Bara SRL", idno="1099600000777")
    db.add(cp)
    db.flush()
    db.add(Document(organization_id=org.id, type=DocumentType.invoice, counterparty_id=cp.id, doc_number="1/12",
                    doc_date=date(2026, 3, 1)))  # fmt: skip
    db.flush()
    kw = {"organization_id": org.id, "counterparty_id": cp.id, "doc_date": date(2026, 5, 1)}
    assert duplicate_invoice(db, doc_number="11/2", **kw) is None
    assert duplicate_invoice(db, doc_number="1 / 12".replace(" ", ""), **kw) is not None
    assert duplicate_invoice(db, doc_number="S-77", **kw) is None
