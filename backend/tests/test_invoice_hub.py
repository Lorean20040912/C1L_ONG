"""Pagina unică a facturilor: scanurile încă neconvertite și facturile din ele apar o singură dată, cu starea și
numărul pe stări; vânzările vin cu soldul de încasat."""

from datetime import date
from decimal import Decimal

from app.catalogs.models import Counterparty
from app.core.enums import DocumentStatus, DocumentType
from app.documents.models import Document, Invoice, InvoiceLine
from app.efactura.models import EfacturaMessage
from app.fix6.models import ScannedFile
from tests.conftest import auth_headers, make_org, make_user


def test_lista_unica_cumparari(db, client):
    user = make_user(db, "hub@test.md")
    org = make_org(db, user, "SRL Hub")
    cp = Counterparty(organization_id=org.id, name="Furnizor Test SRL", idno="1099000000123")
    db.add(cp)
    db.flush()
    scan = Document(organization_id=org.id, type=DocumentType.other, status=DocumentStatus.ai_processed, file_name="poza.jpg",
                    doc_number="A1", total_amount=Decimal("100"))  # fmt: skip
    rejected = Document(organization_id=org.id, type=DocumentType.other, status=DocumentStatus.rejected, file_name="x.pdf")
    contract = Document(organization_id=org.id, type=DocumentType.contract, file_name="contract.pdf")
    ef = Document(organization_id=org.id, type=DocumentType.invoice, doc_number="EAA1", doc_date=date(2026, 12, 1),
                  counterparty_id=cp.id, total_amount=Decimal("1200"), is_posted=True)  # fmt: skip
    db.add_all([scan, rejected, contract, ef])
    db.flush()
    for d in (scan, rejected, contract):
        db.add(ScannedFile(document_id=d.id, organization_id=org.id, content=b"%PDF"))
    inv = Invoice(document_id=ef.id)
    inv.lines = [InvoiceLine(position=0, description="Servicii", amount=Decimal("1200"))]
    db.add(inv)
    db.add(EfacturaMessage(organization_id=org.id, direction="received", efactura_id="1:EAA1", status="accepted", document_id=ef.id))
    db.flush()
    h = auth_headers(user)
    out = client.get(f"/organizations/{org.id}/invoice-hub?side=purchase", headers=h).json()
    by = {r["number"]: r for r in out["rows"]}
    assert set(by) == {"A1", "EAA1"}  # fără respinse și fără contracte
    assert by["A1"]["state"] == "draft" and by["A1"]["source"] == "scan" and by["A1"]["has_file"]
    assert by["EAA1"]["state"] == "posted" and by["EAA1"]["source"] == "efactura" and by["EAA1"]["efactura"] == "acceptată"
    assert out["counts"] == {"draft": 1, "unposted": 0, "posted": 1, "marked": 0}
    only = client.get(f"/organizations/{org.id}/invoice-hub?side=purchase&state=posted&q=furnizor", headers=h).json()
    assert [r["number"] for r in only["rows"]] == ["EAA1"] and Decimal(only["total_mdl"]) == 1200
    sales = client.get(f"/organizations/{org.id}/invoice-hub?side=sales", headers=h).json()
    assert sales["rows"] == [] and "unpaid" in sales["counts"]


def test_nota_achitat_numerar_transfer(db, client):
    """„Achitat: numerar / transfer” se pune pe mai multe facturi odată, și pe cele înregistrate; se poate șterge;
    nu schimbă starea; facturile altei firme nu se ating."""
    user = make_user(db, "paid@test.md")
    org = make_org(db, user, "SRL Achitat")
    other = make_org(db, make_user(db, "paid2@test.md"), "SRL Alta")
    docs = [Document(organization_id=org.id, type=DocumentType.invoice, doc_number=f"F{i}", doc_date=date(2026, 5, i + 1),
                     total_amount=Decimal("10"), is_posted=i == 0) for i in range(2)]  # fmt: skip
    foreign = Document(organization_id=other.id, type=DocumentType.invoice, doc_number="X1", doc_date=date(2026, 5, 1))
    db.add_all([*docs, foreign])
    db.flush()
    for d in docs:
        db.add(Invoice(document_id=d.id))
    db.flush()
    h, base = auth_headers(user), f"/organizations/{org.id}/invoice-hub"
    before = client.get(f"{base}?side=purchase", headers=h).json()["counts"]
    r = client.put(f"{base}/paid-method", json={"ids": [str(d.id) for d in docs], "value": "cash"}, headers=h)
    assert r.status_code == 200 and r.json()["updated"] == 2
    out = client.get(f"{base}?side=purchase", headers=h).json()
    assert {x["number"]: x["paid_method"] for x in out["rows"]} == {"F0": "cash", "F1": "cash"} and out["counts"] == before
    client.put(f"{base}/paid-method", json={"ids": [str(docs[1].id)], "value": None}, headers=h)
    out = client.get(f"{base}?side=purchase", headers=h).json()
    assert {x["number"]: x["paid_method"] for x in out["rows"]} == {"F0": "cash", "F1": None}
    assert client.put(f"{base}/paid-method", json={"ids": [str(foreign.id)], "value": "transfer"}, headers=h).status_code == 404
    assert client.put(f"{base}/paid-method", json={"ids": [str(docs[0].id)], "value": "card"}, headers=h).status_code == 422
    db.refresh(foreign)
    assert foreign.paid_method is None
