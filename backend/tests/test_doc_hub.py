"""Pagina universală „Bancă și casă”: plățile din bancă și documentele de casă într-o listă, cu intrări / ieșiri,
stările și ciclul complet al ștergerii: marcare → lista „Marcate” → readucere sau ștergere definitivă."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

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


def test_decontul_de_avans_nu_e_iesire_si_anulatele_raman(db, client):
    from app.sales.models import SalesInvoice

    user = make_user(db, "dochub3@test.md")
    org = make_org(db, user, "SRL Avans")
    adv = Document(organization_id=org.id, type=DocumentType.other, doc_number="DA-1", doc_date=date(2026, 12, 4), total_amount=Decimal("300"))
    paid = Document(organization_id=org.id, type=DocumentType.other, doc_number="PN-1", doc_date=date(2026, 12, 1), total_amount=Decimal("300"))
    sold = Document(organization_id=org.id, type=DocumentType.invoice, doc_number="AA1", doc_date=date(2026, 12, 1), deletion_mark=True)
    db.add_all([adv, paid, sold])
    db.flush()
    db.add(TreasuryDoc(organization_id=org.id, document_id=adv.id, kind="advance_report"))
    db.add(TreasuryDoc(organization_id=org.id, document_id=paid.id, kind="cash_payment"))
    db.add(SalesInvoice(organization_id=org.id, document_id=sold.id, number="AA1", status="cancelled"))
    db.flush()
    h = auth_headers(user)
    out = client.get(f"/organizations/{org.id}/doc-hub?area=money", headers=h).json()
    assert Decimal(out["total_out"]) == 300 and {r["number"]: r["direction"] for r in out["rows"]}["DA-1"] == "move"
    # factura de vânzare anulată nu apare la „Marcate” și nu se șterge nici cu „șterge toate”
    assert all(m["entity_id"] != str(sold.id) for m in client.get(f"/organizations/{org.id}/service/marked", headers=h).json())
    assert client.post(f"/organizations/{org.id}/service/marked/delete", json={}, headers=h).json()["deleted"] == 0
    assert db.get(Document, sold.id) is not None


def test_toate_documentele_reunite(db, client):
    from app.documents.models import Invoice, InvoiceLine

    user = make_user(db, "dochub4@test.md")
    org = make_org(db, user, "SRL Toate")
    pay = Document(organization_id=org.id, type=DocumentType.payment_order, doc_number="P9", doc_date=date(2026, 12, 2), total_amount=Decimal("50"))
    inv = Document(organization_id=org.id, type=DocumentType.invoice, doc_number="F9", doc_date=date(2026, 12, 3), total_amount=Decimal("70"))
    db.add_all([pay, inv])
    db.flush()
    db.add(PaymentOrder(document_id=pay.id, direction=PaymentDirection.outgoing))
    i = Invoice(document_id=inv.id)
    i.lines = [InvoiceLine(position=0, description="x", amount=Decimal("70"))]
    db.add(i)
    db.flush()
    out = client.get(f"/organizations/{org.id}/doc-hub?area=all", headers=auth_headers(user)).json()
    by = {r["number"]: r for r in out["rows"]}
    assert by["F9"]["route"] == "invoices" and by["F9"]["open"]["kind"] == "invoice" and by["P9"]["route"] == "payment-orders"
    assert set(out["kinds"]) == {"purchase", "bank_payment"}


def test_stergerea_definitiva_nu_rupe_legaturile(db, client):
    from app.documents.models import Invoice, InvoiceLine
    from app.sales.models import SalesInvoice
    from app.stocks.models import StockDoc

    user = make_user(db, "dochub5@test.md")
    org = make_org(db, user, "SRL Legaturi")
    h = auth_headers(user)

    def invoice(nr):
        d = Document(organization_id=org.id, type=DocumentType.invoice, doc_number=nr, doc_date=date(2026, 12, 1), deletion_mark=True)
        db.add(d)
        db.flush()
        i = Invoice(document_id=d.id)
        i.lines = [InvoiceLine(position=0, description="x", amount=Decimal("10"))]
        db.add(i)
        db.flush()
        return d, i

    paid, paid_inv = invoice("F-PLATA")
    stocked, _ = invoice("F-STOC")
    free, _ = invoice("F-LIBER")
    pay = Document(organization_id=org.id, type=DocumentType.payment_order, doc_number="P1", doc_date=date(2026, 12, 2))
    act = Document(organization_id=org.id, type=DocumentType.other, doc_number="AS-1", doc_date=date(2026, 12, 2))
    db.add_all([pay, act])
    db.flush()
    db.add(PaymentOrder(document_id=pay.id, direction=PaymentDirection.outgoing, invoice_id=paid_inv.id))
    db.add(StockDoc(organization_id=org.id, document_id=act.id, kind="intake", invoice_document_id=stocked.id))
    db.flush()
    ids = {"paid": paid.id, "free": free.id, "pay": pay.id}
    stock_row = client.get(f"/organizations/{org.id}/doc-hub?area=stock", headers=h).json()["rows"][0]
    assert stock_row["id"] == str(act.id) and stock_row["op_id"] != stock_row["id"]  # ruta actelor cere id-ul actului
    listed = {m["entity_id"]: m for m in client.get(f"/organizations/{org.id}/service/marked", headers=h).json()}
    assert listed[str(paid.id)]["deletable"] is False and listed[str(free.id)]["deletable"] is True
    res = client.post(f"/organizations/{org.id}/service/marked/delete", json={}, headers=h).json()
    assert res["deleted"] == 1 and len(res["blocked"]) == 2
    assert any("o plată" in b["label"] for b in res["blocked"]) and any("un act de stoc" in b["label"] for b in res["blocked"])
    db.expire_all()
    assert db.get(Document, ids["free"]) is None and db.get(Document, ids["paid"]) is not None
    assert db.scalar(select(PaymentOrder.id).where(PaymentOrder.document_id == ids["pay"])) is not None  # plata rămâne întreagă
    # factura de vânzare nu se marchează (se șterge sau se anulează din fișa ei)
    sd = Document(organization_id=org.id, type=DocumentType.invoice, doc_number="AA9", doc_date=date(2026, 12, 1))
    db.add(sd)
    db.flush()
    db.add(SalesInvoice(organization_id=org.id, document_id=sd.id, number="AA9", status="active"))
    db.flush()
    assert client.post(f"/organizations/{org.id}/documents/{sd.id}/deletion-mark", json={"mark": True}, headers=h).status_code == 409
