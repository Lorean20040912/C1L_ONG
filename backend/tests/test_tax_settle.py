"""Decontările cu bugetul pe salarii: ordinul de impozit greșit se recunoaște, se reclasifică și se plătește diferența."""

from datetime import date
from decimal import Decimal

from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.documents.posting import post_payment
from app.month_close.service import run_step
from app.payroll import tax_settle
from tests.conftest import auth_headers
from tests.test_payroll import M, Y, ong, setup_staff  # noqa: F401


def _row(rows, kind, month=M):
    return next(r for r in rows if r.tax_kind == kind and r.month == month)


def test_classify_destinatia():
    assert tax_settle.classify("Impozit pe venit din salarii 11.2026") == "income_tax"
    assert tax_settle.classify("Contributii de asigurari sociale (CNAS) noiembrie") == "cnas"
    assert tax_settle.classify("Prime de asigurare obligatorie de asistenta medicala") == "cnam"
    assert tax_settle.classify("Servicii de curatenie") is None


def test_ordin_gresit_se_recunoaste_se_reclasifica_si_diferenta(client, db, ong):
    user, org, acc, g, _, bank = ong
    setup_staff(db, ong)
    run_step(db, org.id, Y, M, "payroll", user.id)
    due = _row(tax_settle.settlements(db, org.id, Y), "income_tax").calculated
    assert due == Decimal("1341.00")
    # ordinul introdus de mână (ca în 1C), cu suma greșită, înregistrat ca plată obișnuită
    doc = Document(organization_id=org.id, type=DocumentType.payment_order, doc_number="55", doc_date=date(2026, 12, 5),
                   total_amount=Decimal("1300.00"), currency="MDL")  # fmt: skip
    db.add(doc)
    db.flush()
    db.add(PaymentOrder(document_id=doc.id, direction=PaymentDirection.outgoing, bank_account_id=bank.id,
                        purpose="Impozit pe venit din salarii 11.2026"))  # fmt: skip
    db.flush()
    r = _row(tax_settle.settlements(db, org.id, Y), "income_tax")
    assert r.orders and r.orders[0].kind == "regular" and any("reclasificați" in i for i in r.issues)
    # corectarea: devine plată de impozit pe noiembrie, repartizată pe persoane și granturi
    h = auth_headers(user)
    base = f"/organizations/{org.id}/tax-settlements"
    resp = client.post(f"{base}/reclassify", json={"document_id": str(doc.id), "tax_kind": "income_tax", "year": Y, "month": M}, headers=h)
    assert resp.status_code == 200, resp.text
    db.expire_all()
    post_payment(db, org.id, doc.id, user.id)
    db.flush()
    r = _row(tax_settle.settlements(db, org.id, Y), "income_tax")
    assert r.paid == Decimal("1300.00") and r.difference == Decimal("-41.00") and any("Lipsesc 41.00" in i for i in r.issues)
    # ordinul pentru diferență: exact ce lipsește
    resp = client.post(f"{base}/difference", json={"tax_kind": "income_tax", "year": Y, "month": M, "bank_account_id": str(bank.id),
                                                   "doc_date": "2026-12-10"}, headers=h)  # fmt: skip
    assert resp.status_code == 201, resp.text and resp.json()["amount"] == "41.00"
    assert resp.json()["amount"] == "41.00"
    lst = client.get(f"{base}/{Y}", headers=h).json()
    assert any(x["tax_kind"] == "income_tax" and x["month"] == M for x in lst)
