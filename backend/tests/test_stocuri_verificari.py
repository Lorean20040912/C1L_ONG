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
