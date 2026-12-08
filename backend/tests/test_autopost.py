"""Înregistrarea automată pe regula furnizorului: motivul („De ce”), lista de verificat, corectura → regulă."""

from decimal import Decimal

from sqlalchemy import select

from app.autopost import service
from app.autopost.models import PostingRule
from app.core.enums import LineKind
from app.documents.models import Document, Invoice
from app.documents.posting import post_invoice
from tests.conftest import auth_headers, make_accounts
from tests.test_invoice_payment import entries, make_invoice, ong  # noqa: F401


def _line(db, doc, pos=0):
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    return next(x for x in inv.lines if x.position == pos)


def test_fara_regula_merge_la_verificare_corectura_devine_regula(db, ong):  # noqa: F811
    user, org, acc, project, bl, supplier, _ = ong
    acc2 = make_accounts(db, org, "713", "714")
    doc = make_invoice(db, org, supplier, [dict(description="Prânz de afaceri", amount=Decimal(640), line_kind=LineKind.service,
                                                 budget_line_id=bl["C1"].id)])  # fmt: skip
    [d] = service.apply_rules(db, org.id, doc.id, user.id)
    assert d.account_id is None and d.confidence == "low" and d.needs_review
    assert [v.id for v in service.review_queue(db, org.id)] == [d.id]
    # contabilul alege 714 → rândul se completează, decizia veche iese din listă, apare regula
    c = service.correct_line(db, org.id, doc.id, 0, acc2["714"].id, user.id, note="protocol")
    assert _line(db, doc).account_id == acc2["714"].id and c.rule_id is not None
    assert service.review_queue(db, org.id) == []
    # factura următoare de la același furnizor: direct pe 714, cu motivul regulii
    doc2 = make_invoice(db, org, supplier, [dict(description="Cină", amount=Decimal(300), line_kind=LineKind.service,
                                                  budget_line_id=bl["C1"].id)])  # fmt: skip
    [d2] = service.apply_rules(db, org.id, doc2.id, user.id)
    assert d2.confidence == "high" and _line(db, doc2).account_id == acc2["714"].id
    assert "după regula din" in d2.reason and "Birotica" in d2.reason
    assert db.get(PostingRule, c.rule_id).hits == 1
    hist = service.history(db, org.id, doc.id)
    assert [h.actor for h in hist] == ["auto", "user"] and "→" in hist[1].reason


def test_corectura_pe_factura_inregistrata_reface_inregistrarea(db, ong):  # noqa: F811
    user, org, acc, project, bl, supplier, _ = ong
    acc2 = make_accounts(db, org, "713", "714")
    doc = make_invoice(db, org, supplier, [dict(description="Hârtie", amount=Decimal(100), line_kind=LineKind.service,
                                                 budget_line_id=bl["C1"].id, account_id=acc2["713"].id)])  # fmt: skip
    post_invoice(db, org.id, doc.id, user.id)
    assert any(e[0] == "713" for e in entries(db, doc))
    service.correct_line(db, org.id, doc.id, 0, acc2["714"].id, user.id, make_rule=False)
    assert db.get(Document, doc.id).is_posted and any(e[0] == "714" for e in entries(db, doc))
    assert not any(e[0] == "713" for e in entries(db, doc))
    assert db.scalar(select(PostingRule.id)) is None


def test_istoricul_furnizorului_si_api(client, db, ong):  # noqa: F811
    user, org, acc, project, bl, supplier, _ = ong
    acc2 = make_accounts(db, org, "713")
    old = make_invoice(db, org, supplier, [dict(description="Toner", amount=Decimal(50), line_kind=LineKind.service,
                                                 budget_line_id=bl["C1"].id, account_id=acc2["713"].id)])  # fmt: skip
    old.doc_number = "AA1"
    doc = make_invoice(db, org, supplier, [dict(description="Hârtie A4", amount=Decimal(80), line_kind=LineKind.service,
                                                 budget_line_id=bl["C1"].id)])  # fmt: skip
    db.flush()
    h = auth_headers(user)
    base = f"/organizations/{org.id}/autopost"
    r = client.post(f"{base}/documents/{doc.id}/apply", headers=h)
    assert r.status_code == 200, r.text
    [d] = r.json()
    assert d["confidence"] == "medium" and d["needs_review"] and "AA1" in d["reason"]
    q = client.get(f"{base}/review", headers=h).json()
    assert q[0]["description"] == "Hârtie A4" and q[0]["counterparty"].startswith("„Birotica")
    assert client.post(f"{base}/decisions/{d['id']}/confirm", headers=h).status_code == 200
    assert client.get(f"{base}/review", headers=h).json() == []
    r = client.post(f"{base}/rules", json={"counterparty_id": str(supplier.id), "account_id": str(acc2["713"].id),
                                           "keyword": "toner"}, headers=h)  # fmt: skip
    assert r.status_code == 201 and client.get(f"{base}/rules", headers=h).json()[0]["keyword"] == "toner"
