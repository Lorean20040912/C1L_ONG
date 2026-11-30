"""Stocuri pe material (intrare neutilizată → 535, casare 716/616) și „Verificări contabile”."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.catalogs.models import Account
from app.grants.models import Grant
from app.posting.models import EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user

D = date(2026, 3, 10)


@pytest.fixture
def ong(db):
    user = make_user(db, "contabil@exemplu.md")
    org = make_org(db, user, "AO Alfa")
    acc = make_accounts(
        db, org, "123", "124", "211", "211.1", "211.9", "213", "224", "242", "341", "357", "521", "535", "537", "616", "716", "717"
    )
    grant = Grant(
        organization_id=org.id, code="ALDA", title="Proiect ALDA", funding_type="grant", currency="MDL",
        total_amount=Decimal(100000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
    )  # fmt: skip
    other = Grant(
        organization_id=org.id, code="INCRES", title="Proiect INCRES", funding_type="grant", currency="MDL",
        total_amount=Decimal(50000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
    )  # fmt: skip
    db.add_all([grant, other])
    db.flush()
    return user, org, acc, grant, other


def codes(db, document_id):
    names = dict(db.execute(select(Account.id, Account.code)).all())
    rows = db.scalars(select(EntryLine).where(EntryLine.document_id == document_id).order_by(EntryLine.line_no))
    return [(names[e.debit_account_id], names[e.credit_account_id], e.amount) for e in rows]


def make_item(client, h, base, code="CRT", name="Cartele", account_id=None):
    r = client.post(f"{base}/stocks/items", json={"code": code, "name": name, "unit": "buc", "account_id": account_id}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def stock_doc(client, h, base, kind, grant, item, amount, **extra):
    body = {"kind": kind, "doc_date": str(extra.pop("doc_date", D)), "grant_id": str(grant.id),
            "lines": [{"stock_item_id": item["id"], "amount": str(amount), **extra.pop("line", {})}], **extra}  # fmt: skip
    r = client.post(f"{base}/stocks/docs", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_intrare_neutilizata_si_casare(client, db, ong):
    user, org, acc, grant, _ = ong
    h, base = auth_headers(user), f"/organizations/{org.id}"
    item = make_item(client, h, base, account_id=str(acc["211.1"].id))
    intake = stock_doc(client, h, base, "intake", grant, item, 1000, unused_in_month=True)
    assert Decimal(intake["lines"][0]["deferred_amount"]) == 1000  # tot stocul rămâne neutilizat
    assert client.post(f"{base}/stocks/docs/{intake['id']}/post", headers=h).status_code == 200
    # Dt 211.1 / Kt 521 și, concomitent, Dt 537 / Kt 535
    assert codes(db, intake["document_id"]) == [("211.1", "521", Decimal(1000)), ("537", "535", Decimal(1000))]
    bal = client.get(f"{base}/stocks/balances", headers=h).json()[0]
    assert (Decimal(bal["stock"]), Decimal(bal["deferred"])) == (1000, 1000)

    # casare: 400 lei → Dt 716 / Kt 211.1 și Dt 535 / Kt 616
    out = stock_doc(client, h, base, "writeoff", grant, item, 400)
    assert client.post(f"{base}/stocks/docs/{out['id']}/post", headers=h).status_code == 200
    assert codes(db, out["document_id"]) == [("716", "211.1", Decimal(400)), ("535", "616", Decimal(400))]
    bal = client.get(f"{base}/stocks/balances", headers=h).json()[0]
    assert (Decimal(bal["stock"]), Decimal(bal["deferred"])) == (600, 600)

    # cifra de control: 616 = 716
    c = client.get(f"{base}/stocks/control-616-716", params={"date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h).json()
    assert c["ok"] and Decimal(c["expense"]) == 400 and Decimal(c["income"]) == 400 and c["rows"][0]["grant_code"] == "ALDA"

    # nu se poate casa mai mult decât stocul
    too_much = stock_doc(client, h, base, "writeoff", grant, item, 700)
    assert client.post(f"{base}/stocks/docs/{too_much['id']}/post", headers=h).status_code == 422
    # anulare: soldul revine
    assert client.post(f"{base}/stocks/docs/{out['id']}/unpost", headers=h).status_code == 200
    assert Decimal(client.get(f"{base}/stocks/balances", headers=h).json()[0]["stock"]) == 1000


def test_intrare_utilizata_in_luna_si_casare_pe_537(client, db, ong):
    user, org, acc, grant, _ = ong
    h, base = auth_headers(user), f"/organizations/{org.id}"
    item = make_item(client, h, base, account_id=str(acc["211.1"].id))
    intake = stock_doc(client, h, base, "intake", grant, item, 500)  # utilizat în luna procurării: fără 535
    client.post(f"{base}/stocks/docs/{intake['id']}/post", headers=h)
    assert codes(db, intake["document_id"]) == [("211.1", "521", Decimal(500))]
    out = stock_doc(client, h, base, "writeoff", grant, item, 500)
    client.post(f"{base}/stocks/docs/{out['id']}/post", headers=h)
    assert codes(db, out["document_id"]) == [("716", "211.1", Decimal(500)), ("537", "616", Decimal(500))]
    # „neutilizat” fără bifă nu trece pe 535
    bad = {"kind": "intake", "doc_date": str(D), "grant_id": str(grant.id), "lines": [{"stock_item_id": item["id"], "amount": "10", "deferred_amount": "10"}]}
    assert client.post(f"{base}/stocks/docs", json=bad, headers=h).status_code == 422


def test_acte_izolate_pe_organizatii(client, db, ong):
    user, org, acc, grant, _ = ong
    stranger = make_user(db, "altul@exemplu.md")
    other_org = make_org(db, stranger, "AO Beta")
    h, base = auth_headers(user), f"/organizations/{org.id}"
    item = make_item(client, h, base)
    doc = stock_doc(client, h, base, "intake", grant, item, 100)
    hs, other = auth_headers(stranger), f"/organizations/{other_org.id}"
    assert client.get(f"{other}/stocks/docs/{doc['id']}", headers=hs).status_code == 404
    assert client.post(f"{other}/stocks/docs/{doc['id']}/post", headers=hs).status_code == 404
    assert client.get(f"{other}/stocks/items", headers=hs).json() == []
    assert client.get(f"{base}/stocks/items", headers=hs).status_code == 404
    body = {"kind": "intake", "doc_date": str(D), "grant_id": str(grant.id), "lines": [{"stock_item_id": item["id"], "amount": "5"}]}
    assert client.post(f"{other}/stocks/docs", json=body, headers=hs).status_code == 404  # proiect străin


# ───────────────────────── Verificări contabile ─────────────────────────

from app.core.enums import DocumentType, SubcontoType  # noqa: E402
from app.documents.models import Document  # noqa: E402
from app.posting.engine import AnalyticsInput, LineInput, post_document  # noqa: E402
from app.treasury.models import InvoiceSettlement  # noqa: E402


def post(db, org, user, debit, credit, amount, on=D, grant=None, cp=None, doc_type=DocumentType.other, number="DOC"):
    doc = Document(organization_id=org.id, type=doc_type, doc_number=number, doc_date=on, total_amount=Decimal(amount), counterparty_id=cp)
    db.add(doc)
    db.flush()
    analytics = [AnalyticsInput(side="D" if debit.code.startswith(("224", "521")) else "K", subconto_type=SubcontoType.counterparty, ref_id=cp)] if cp else []
    post_document(
        db, organization_id=org.id, document_id=doc.id, user_id=user.id,
        lines=[LineInput(debit_account_id=debit.id, credit_account_id=credit.id, amount=Decimal(amount), entry_date=on, grant_id=grant.id if grant else None, analytics=analytics)],
    )  # fmt: skip
    return doc


def verify(client, h, org, date_from="2026-01-01", date_to="2026-12-31"):
    r = client.get(f"/organizations/{org.id}/verifications", params={"date_from": date_from, "date_to": date_to}, headers=h)
    assert r.status_code == 200, r.text
    return {c["code"]: c for c in r.json()["checks"]}


def test_casare_pe_211_9_si_corectia_in_act(client, db, ong):
    user, org, acc, grant, _ = ong
    h, base = auth_headers(user), f"/organizations/{org.id}"
    item = make_item(client, h, base, name="Cartele 25 lei", account_id=str(acc["211.9"].id))
    intake = stock_doc(client, h, base, "intake", grant, item, 25)
    out = stock_doc(client, h, base, "writeoff", grant, item, 25)
    for d in (intake, out):
        assert client.post(f"{base}/stocks/docs/{d['id']}/post", headers=h).status_code == 200
    check = verify(client, h, org)["stock_wrong_account"]
    assert check["severity"] == "error" and check["count"] == 1
    action = check["items"][0]["action"]
    assert action["kind"] == "fix_stock_account" and check["items"][0]["document_id"] == out["document_id"]

    r = client.post(f"{base}/verifications/actions/fix-stock-account", json={"document_id": action["document_id"]}, headers=h)
    assert r.status_code == 200 and r.json()["lines_fixed"] == 1
    assert codes(db, out["document_id"])[0] == ("716", "211.1", Decimal(25))
    assert verify(client, h, org)["stock_wrong_account"]["count"] == 0
    # a doua corecție nu mai are ce schimba
    assert client.post(f"{base}/verifications/actions/fix-stock-account", json={"document_id": action["document_id"]}, headers=h).status_code == 422


def test_sold_negativ_pe_211_9(client, db, ong):
    user, org, acc, grant, _ = ong
    post(db, org, user, acc["716"], acc["211.9"], 40, grant=grant)
    check = verify(client, auth_headers(user), org)["stock_wrong_account"]
    assert any("sold negativ" in i["message"] for i in check["items"])


def test_prag_mijloc_fix_pe_213(client, db, ong):
    user, org, acc, grant, _ = ong
    post(db, org, user, acc["213"], acc["521"], 13000, number="F1")
    post(db, org, user, acc["213"], acc["521"], 11000, number="F2")
    h = auth_headers(user)
    check = verify(client, h, org)["fixed_asset_threshold"]
    assert check["count"] == 1 and Decimal(check["items"][0]["amount"]) == 13000 and "123" in check["items"][0]["message"]
    # pragul se schimbă din Setări
    base = f"/organizations/{org.id}/verifications/settings"
    s = client.get(base, headers=h).json()
    s["fixed_asset_threshold"] = "10000"
    assert client.put(base, json=s, headers=h).status_code == 200
    assert verify(client, h, org)["fixed_asset_threshold"]["count"] == 2


def test_bunuri_fara_act_si_creante_vechi(client, db, ong):
    user, org, acc, grant, _ = ong
    cp = None
    from app.catalogs.models import Counterparty

    furn = Counterparty(organization_id=org.id, name="Furnizor SRL")
    db.add(furn)
    db.flush()
    post(db, org, user, acc["211"], acc["521"], 500, on=date(2026, 1, 5), grant=grant, number="A1")
    post(db, org, user, acc["211"], acc["521"], 300, on=date(2026, 2, 5), grant=grant, number="A2")
    post(db, org, user, acc["521"], acc["211"], 500, on=date(2026, 3, 1), grant=grant, number="C1")  # casare: stinge întâi cea mai veche
    post(db, org, user, acc["224"], acc["242"], 700, on=date(2026, 1, 10), grant=grant, cp=furn.id, number="AV1")
    post(db, org, user, acc["242"], acc["224"], 200, on=date(2026, 6, 10), grant=grant, cp=furn.id, number="AV2")
    h = auth_headers(user)
    checks = verify(client, h, org, date_to="2026-12-31")
    stock = checks["stock_without_act"]
    assert stock["count"] == 1 and Decimal(stock["items"][0]["amount"]) == 300
    old = checks["old_receivables"]
    assert old["count"] == 1 and Decimal(old["items"][0]["amount"]) == 500 and old["items"][0]["counterparty_id"] == str(furn.id)
    # într-o perioadă scurtă (sub prag) nu se semnalează nimic
    short = verify(client, h, org, date_to="2026-02-20")
    assert short["stock_without_act"]["count"] == 0 and short["old_receivables"]["count"] == 0


def test_factura_platita_din_alt_proiect_si_cartea_521(client, db, ong):
    user, org, acc, grant, other = ong
    from app.catalogs.models import Counterparty

    furn = Counterparty(organization_id=org.id, name="Furnizor SRL")
    db.add(furn)
    db.flush()
    inv = post(db, org, user, acc["716"], acc["521"], 1000, on=date(2026, 2, 1), grant=other, cp=furn.id, doc_type=DocumentType.invoice, number="F-77")
    pay = post(db, org, user, acc["521"], acc["242"], 1000, on=date(2026, 2, 20), grant=grant, cp=furn.id, doc_type=DocumentType.payment_order, number="OP-5")
    db.add(InvoiceSettlement(organization_id=org.id, invoice_document_id=inv.id, payment_document_id=pay.id, amount=Decimal(1000)))
    db.flush()
    h = auth_headers(user)
    check = verify(client, h, org)["cross_project_payments"]
    assert check["count"] == 1
    item = check["items"][0]
    assert Decimal(item["amount"]) == 1000 and item["suggestion"]["document"] == "Regularizare între proiecte"
    assert item["suggestion"]["debit_grant_id"] == str(other.id) and item["suggestion"]["credit_grant_id"] == str(grant.id)
    # aceeași factură plătită din același proiect: fără constatare
    pay2 = post(db, org, user, acc["521"], acc["242"], 500, on=date(2026, 3, 1), grant=other, cp=furn.id, doc_type=DocumentType.payment_order, number="OP-6")
    inv2 = post(db, org, user, acc["716"], acc["521"], 500, on=date(2026, 2, 2), grant=other, cp=furn.id, doc_type=DocumentType.invoice, number="F-78")
    db.add(InvoiceSettlement(organization_id=org.id, invoice_document_id=inv2.id, payment_document_id=pay2.id, amount=Decimal(500)))
    db.flush()
    assert verify(client, h, org)["cross_project_payments"]["count"] == 1
    # cartea contului 521 pe contrapartidă + proiect
    book = client.get(f"/organizations/{org.id}/verifications/payables-book", params={"date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h).json()
    rows = {r["grant"]: r for r in book["rows"]}
    assert Decimal(rows["INCRES"]["credit"]) == 1500 and Decimal(rows["INCRES"]["closing"]) == -1000  # 1500 facturi − 500 plătit din același proiect
    assert Decimal(rows["ALDA"]["debit"]) == 1000 and rows["ALDA"]["counterparty"] == "Furnizor SRL"


def test_242_fata_de_357_si_cifrele_de_control(client, db, ong):
    user, org, acc, grant, other = ong
    h = auth_headers(user)
    post(db, org, user, acc["242"], acc["537"], 1000, grant=grant, number="T1")
    checks = verify(client, h, org)
    assert checks["bank_vs_sources"]["count"] == 1 and "ALDA" in checks["bank_vs_sources"]["items"][0]["message"]
    post(db, org, user, acc["357"], acc["537"], 1000, grant=grant, number="T2")
    assert verify(client, h, org)["bank_vs_sources"]["count"] == 0
    # 616 ≠ 716 → cifra de control semnalează diferența pe proiect
    post(db, org, user, acc["716"], acc["521"], 300, grant=grant, number="C1")
    ctl = verify(client, h, org)["controls"]
    assert ctl["severity"] == "error" and any("ALDA" in i["message"] and "300" in i["message"] for i in ctl["items"])
    post(db, org, user, acc["537"], acc["616"], 300, grant=grant, number="C2")
    assert not any("ALDA" in i["message"] for i in verify(client, h, org)["controls"]["items"])
    # 123 − 124 ≠ 341 (doar raportare)
    post(db, org, user, acc["123"], acc["521"], 5000, number="M1")
    assert any("123" in i["message"] and "341" in i["message"] for i in verify(client, h, org)["controls"]["items"])


def test_setari_verificari_roluri_si_izolare(client, db, ong):
    user, org, acc, grant, _ = ong
    h, url = auth_headers(user), f"/organizations/{org.id}/verifications/settings"
    s = client.get(url, headers=h).json()
    assert s["fixed_asset_threshold"] in ("12000", "12000.00") and s["accounts"]["stock_wrong"] == "211.9"
    s["accounts"]["stock_right"] = "211.2"  # cont inexistent în plan
    assert client.put(url, json=s, headers=h).status_code == 422
    s["accounts"] = {"nu_exista": "x"}
    assert client.put(url, json=s, headers=h).status_code == 422
    s["accounts"] = {"stock_right": "211.1", "advances": ["224"]}
    assert client.put(url, json=s, headers=h).status_code == 200
    from app.core.enums import UserRole

    accountant = make_user(db, "contabil2@exemplu.md")
    from app.auth.models import OrganizationMember

    db.add(OrganizationMember(organization_id=org.id, user_id=accountant.id, role=UserRole.accountant))
    db.flush()
    assert client.put(url, json=s, headers=auth_headers(accountant)).status_code == 403
    assert client.get(url, headers=auth_headers(accountant)).status_code == 200
    stranger = make_user(db, "altul@exemplu.md")
    assert client.get(url, headers=auth_headers(stranger)).status_code == 404
    assert client.get(f"/organizations/{org.id}/verifications", params={"date_from": "2026-02-01", "date_to": "2026-01-01"}, headers=h).status_code == 422
