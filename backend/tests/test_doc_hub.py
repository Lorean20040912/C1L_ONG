"""Pagina universală „Bancă și casă”: plățile din bancă și documentele de casă într-o listă, cu intrări / ieșiri,
stările și ciclul complet al ștergerii: marcare → lista „Marcate” → readucere sau ștergere definitivă."""

from datetime import date
from decimal import Decimal

from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.treasury.models import TreasuryDoc
from tests.conftest import auth_headers, make_org, make_user


def test_bani_lista_unica_si_stergerea(db, client):
    user = make_user(db, "dochub@test.md")
    org = make_org(db, user, "SRL Bani")
    pay = Document(organization_id=org.id, type=DocumentType.payment_order, doc_number="P1", doc_date=date(2026, 12, 2), total_amount=Decimal("500"))
    cash = Document(organization_id=org.id, type=DocumentType.other, doc_number="ÎN-1", doc_date=date(2026, 12, 3), total_amount=Decimal("200"))
    db.add_all([pay, cash])
    db.flush()
    db.add(PaymentOrder(document_id=pay.id, direction=PaymentDirection.outgoing, purpose="Chirie decembrie"))
    db.add(TreasuryDoc(organization_id=org.id, document_id=cash.id, kind="cash_receipt", purpose="Încasare de la client"))
    db.flush()
    h, url = auth_headers(user), f"/organizations/{org.id}/doc-hub?area=money"
    out = client.get(url, headers=h).json()
    by = {r["number"]: r for r in out["rows"]}
    assert by["P1"]["direction"] == "out" and by["P1"]["route"] == "payment-orders" and by["P1"]["open"]["kind"] == "payment"
    assert by["ÎN-1"]["direction"] == "in" and by["ÎN-1"]["open"]["params"]["kind"] == "cash_receipt"
    assert Decimal(out["total_in"]) == 200 and Decimal(out["total_out"]) == 500 and out["counts"]["unposted"] == 2
    assert [r["number"] for r in client.get(url + "&q=chirie", headers=h).json()["rows"]] == ["P1"]
    # marcare: dispare din listă, apare la „Marcate”, se readuce, apoi se șterge definitiv
    assert client.post(f"/organizations/{org.id}/documents/{cash.id}/deletion-mark", json={"mark": True}, headers=h).status_code == 200
    out = client.get(url, headers=h).json()
    assert [r["number"] for r in out["rows"]] == ["P1"] and out["counts"]["marked"] == 1
    assert [r["number"] for r in client.get(url + "&state=marked", headers=h).json()["rows"]] == ["ÎN-1"]
    res = client.post(f"/organizations/{org.id}/service/marked/delete", json={"ids": [f"doc:{cash.id}"]}, headers=h).json()
    assert res["deleted"] == 1
    assert client.get(url, headers=h).json()["counts"]["marked"] == 0
    assert client.get(f"/organizations/{org.id}/doc-hub?area=stock", headers=h).json()["rows"] == []


def test_facturi_marcate_apar_separat(db, client):
    user = make_user(db, "dochub2@test.md")
    org = make_org(db, user, "SRL Marcaj")
    d = Document(organization_id=org.id, type=DocumentType.invoice, doc_number="X1", doc_date=date(2026, 12, 1), deletion_mark=True)
    db.add(d)
    db.flush()
    from app.documents.models import Invoice, InvoiceLine

    inv = Invoice(document_id=d.id)
    inv.lines = [InvoiceLine(position=0, description="x", amount=Decimal("10"))]
    db.add(inv)
    db.flush()
    h = auth_headers(user)
    out = client.get(f"/organizations/{org.id}/invoice-hub?side=purchase", headers=h).json()
    assert out["rows"] == [] and out["counts"]["marked"] == 1 and out["all"] == 0
    assert client.get(f"/organizations/{org.id}/invoice-hub?side=purchase&state=marked", headers=h).json()["rows"][0]["number"] == "X1"
