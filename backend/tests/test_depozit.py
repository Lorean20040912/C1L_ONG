"""Lotul L3: depozit și producție (nomenclator, acte, inventariere, OMVSD, transport, producție)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.catalogs.models import Account
from app.posting.models import EntryLine
from app.grants.models import Grant
from tests.conftest import auth_headers, make_accounts, make_org, make_user

D = date(2026, 3, 10)
CODES = ("000", "211", "211.1", "213", "214", "216", "217", "218", "221", "225", "521", "535", "537", "611", "616", "623", "711", "713",
         "716", "811", "812", "913")  # fmt: skip


@pytest.fixture
def env(client, db):
    user = make_user(db, "depozit@exemplu.md")
    org = make_org(db, user, "AO Depozit")
    acc = make_accounts(db, org, *CODES)
    grant = Grant(organization_id=org.id, code="ALDA", title="Proiect ALDA", funding_type="grant", currency="MDL",
                  total_amount=Decimal(100000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    db.add(grant)
    db.flush()
    h, base = auth_headers(user), f"/organizations/{org.id}"
    return client, db, h, base, acc, grant, org


def codes(db, document_id):
    names = dict(db.execute(select(Account.id, Account.code)).all())
    rows = db.scalars(select(EntryLine).where(EntryLine.document_id == document_id).order_by(EntryLine.line_no))
    return sorted((names[e.debit_account_id], names[e.credit_account_id], e.amount) for e in rows)


def mk_item(env, code="A1", **kw):
    client, db, h, base, acc, *_ = env
    r = client.post(f"{base}/stocks/items", json={"code": code, "name": f"Art {code}", "unit": "buc", **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def doc(env, kind, lines, **kw):
    client, db, h, base, *_ = env
    body = {"kind": kind, "doc_date": str(kw.pop("doc_date", D)), "lines": lines, **kw}
    r = client.post(f"{base}/depozit/docs", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def post(env, d, expect=200):
    client, db, h, base, *_ = env
    r = client.post(f"{base}/depozit/docs/{d['id']}/post", headers=h)
    assert r.status_code == expect, r.text
    return r.json()


def intake(env, item, qty, amount):
    """Intrare în stoc pe 211 cu cantitate (act de intrare existent)."""
    client, db, h, base, acc, grant, org = env
    r = client.post(f"{base}/stocks/docs", json={"kind": "intake", "doc_date": str(D), "lines": [{"stock_item_id": item["id"], "quantity": str(qty), "amount": str(amount), "account_id": str(acc["211"].id)}]}, headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    p = client.post(f"{base}/stocks/docs/{r.json()['id']}/post", headers=h)
    assert p.status_code == 200, p.text


def test_grupa_mosteneste_contul_si_preturile(env):
    client, db, h, base, acc, *_ = env
    g = client.post(f"{base}/depozit/groups", json={"code": "G1", "name": "Birotică", "stock_account_id": str(acc["211.1"].id)}, headers=h)
    assert g.status_code == 201, g.text
    sub = client.post(f"{base}/depozit/groups", json={"code": "G1.1", "name": "Hârtie", "parent_id": g.json()["id"]}, headers=h).json()
    item = mk_item(env)
    r = client.put(f"{base}/depozit/items/{item['id']}", json={"group_id": sub["id"], "item_kind": "material", "barcode": "123", "vat_rate": "20"}, headers=h)
    assert r.status_code == 200 and r.json()["effective_account_id"] == str(acc["211.1"].id)
    # ciclu interzis
    assert client.put(f"{base}/depozit/groups/{g.json()['id']}", json={"code": "G1", "name": "x", "parent_id": sub["id"]}, headers=h).status_code == 422
    pt = client.post(f"{base}/depozit/price-types", json={"name": "Amănunt", "is_retail": True}, headers=h).json()
    for dt_, price in (("2026-01-01", "10"), ("2026-03-01", "12.5")):
        assert client.post(f"{base}/depozit/prices", json={"stock_item_id": item["id"], "price_type_id": pt["id"], "valid_from": dt_, "price": price}, headers=h).status_code == 201  # fmt: skip
    cur = client.get(f"{base}/depozit/prices", params={"current_on": "2026-02-15"}, headers=h).json()
    assert [Decimal(p["price"]) for p in cur] == [Decimal(10)]
    # actul de intrare existent folosește contul grupei
    r = client.post(f"{base}/stocks/docs", json={"kind": "intake", "doc_date": str(D), "lines": [{"stock_item_id": item["id"], "amount": "100"}]}, headers=h)
    assert client.post(f"{base}/stocks/docs/{r.json()['id']}/post", headers=h).status_code == 200


def test_reevaluare_amanunt(env):
    client, db, h, base, acc, *_ = env
    item = mk_item(env)
    up = post(env, doc(env, "reprice", [{"stock_item_id": item["id"], "quantity": "10", "price": "5", "price2": "7"}]))
    assert codes(db, up["document_id"]) == [("217", "218", Decimal("20.00"))]
    down = post(env, doc(env, "reprice", [{"stock_item_id": item["id"], "quantity": "10", "price": "7", "price2": "6"}]))
    assert codes(db, down["document_id"]) == [("218", "217", Decimal("10.00"))]


def test_casare_cu_si_fara_proiect(env):
    client, db, h, base, acc, grant, _ = env
    item = mk_item(env, account_id=str(acc["211"].id))
    d = post(env, doc(env, "writeoff_req", [{"stock_item_id": item["id"], "quantity": "2", "amount": "50"}]))
    assert codes(db, d["document_id"]) == [("811", "211", Decimal("50.00"))]
    p = post(env, doc(env, "writeoff_req", [{"stock_item_id": item["id"], "amount": "30"}], grant_id=str(grant.id)))
    assert codes(db, p["document_id"]) == [("537", "616", Decimal("30.00")), ("716", "211", Decimal("30.00"))]


def test_miscare_complinire_ambalaje(env):
    client, db, h, base, acc, *_ = env
    a, b = mk_item(env, "A"), mk_item(env, "B")
    same = post(env, doc(env, "movement", [{"stock_item_id": a["id"], "account_id": str(acc["211"].id), "quantity": "1", "amount": "10"}]))
    assert same["memo_posted"] and codes(db, same["document_id"]) == []
    diff = post(env, doc(env, "movement", [{"stock_item_id": a["id"], "account_id": str(acc["211"].id), "account2_id": str(acc["217"].id), "amount": "10"}]))
    assert codes(db, diff["document_id"]) == [("217", "211", Decimal("10.00"))]
    r = client.post(f"{base}/depozit/docs/{same['id']}/unpost", headers=h)
    assert r.status_code == 200 and not r.json()["is_posted"]
    kit = post(env, doc(env, "kitting", [{"stock_item_id": a["id"], "amount": "6"}, {"stock_item_id": b["id"], "amount": "4"}], params={"out_account_id": str(acc["216"].id)}))
    assert codes(db, kit["document_id"]) == [("216", "211", Decimal("4.00")), ("216", "211", Decimal("6.00"))]
    pk = mk_item(env, "PK", item_kind="packaging")
    for kind, exp in (("pack_in", ("211", "521")), ("pack_return_supplier", ("521", "211")), ("pack_to_buyer", ("221", "211")), ("pack_return_buyer", ("211", "221"))):  # fmt: skip
        d = post(env, doc(env, kind, [{"stock_item_id": pk["id"], "amount": "15"}]))
        assert codes(db, d["document_id"]) == [(*exp, Decimal("15.00"))], kind


def test_inventariere_excedent_deficit_si_proiect(env):
    client, db, h, base, acc, grant, _ = env
    item = mk_item(env)
    intake(env, item, 10, 100)
    lines = client.get(f"{base}/depozit/inventory/lines", params={"on_date": str(D)}, headers=h).json()
    assert len(lines) == 1 and Decimal(lines[0]["book"]) == 10 and Decimal(lines[0]["price"]) == 10
    sid = item["id"]
    sur = post(env, doc(env, "inventory", [{"stock_item_id": sid, "price": "10", "extra": {"book": "10", "fact": "12"}}]))
    assert codes(db, sur["document_id"]) == [("211", "623", Decimal("20.00"))]
    de = post(env, doc(env, "inventory", [{"stock_item_id": sid, "price": "10", "extra": {"book": "12", "fact": "11"}}]))
    assert codes(db, de["document_id"]) == [("713", "211", Decimal("10.00"))]
    imp = post(env, doc(env, "inventory", [{"stock_item_id": sid, "price": "10", "extra": {"book": "12", "fact": "11", "imputed": True}}]))
    assert codes(db, imp["document_id"]) == [("225", "211", Decimal("10.00"))]
    gd = post(env, doc(env, "inventory", [{"stock_item_id": sid, "price": "10", "extra": {"book": "11", "fact": "10"}}], grant_id=str(grant.id)))
    assert codes(db, gd["document_id"]) == [("537", "616", Decimal("10.00")), ("716", "211", Decimal("10.00"))]
    gs = post(env, doc(env, "inventory", [{"stock_item_id": sid, "price": "10", "extra": {"book": "10", "fact": "11"}}], grant_id=str(grant.id)))
    assert codes(db, gs["document_id"]) == [("211", "535", Decimal("10.00"))]


def asset(env, **kw):
    client, db, h, base, *_ = env
    body = {"kind": "omvsd", "inventory_no": "OM-1", "name": "Scaun", "cost": "1200", "method": "full", **kw}
    r = client.post(f"{base}/depozit/assets", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_omvsd_integral_si_liniar(env):
    client, db, h, base, acc, *_ = env
    full = asset(env)
    line = [{"asset_id": full["id"], "amount": "0"}]
    i = post(env, doc(env, "omvsd_intake", line))
    assert codes(db, i["document_id"]) == [("213", "521", Decimal("1200.00"))]
    c = post(env, doc(env, "omvsd_commission", line))
    assert codes(db, c["document_id"]) == [("811", "213", Decimal("1200.00"))]
    assert client.get(f"{base}/depozit/assets", headers=h).json()[0]["status"] == "in_use"
    r = post(env, doc(env, "omvsd_return", line))
    assert codes(db, r["document_id"]) == [("213", "811", Decimal("1200.00"))]
    # liniar: fără note la dare în exploatare, uzură lunară, retragere
    lin = asset(env, inventory_no="OM-2", cost="1200", method="linear", norm_months=12)
    lline = [{"asset_id": lin["id"], "amount": "0"}]
    post(env, doc(env, "omvsd_intake", lline))
    cm = post(env, doc(env, "omvsd_commission", lline))
    assert cm["memo_posted"]
    lines = client.get(f"{base}/depozit/assets-amortization/lines", headers=h).json()
    assert len(lines) == 1 and Decimal(lines[0]["amount"]) == 100
    am = post(env, doc(env, "omvsd_amort", [{"asset_id": lin["id"], "amount": lines[0]["amount"]}]))
    assert codes(db, am["document_id"]) == [("811", "214", Decimal("100.00"))]
    ret = post(env, doc(env, "omvsd_retire", lline))
    assert codes(db, ret["document_id"]) == [("214", "213", Decimal("100.00")), ("811", "213", Decimal("1100.00"))]
    a = [x for x in client.get(f"{base}/depozit/assets", headers=h).json() if x["inventory_no"] == "OM-2"][0]
    assert a["status"] == "retired"
    client.post(f"{base}/depozit/docs/{ret['id']}/unpost", headers=h)
    a = [x for x in client.get(f"{base}/depozit/assets", headers=h).json() if x["inventory_no"] == "OM-2"][0]
    assert a["status"] == "in_use" and Decimal(a["amortized"]) == 100


def test_anvelope_foaie_de_parcurs(env):
    client, db, h, base, acc, *_ = env
    fuel = mk_item(env, "CB", account_id=str(acc["211"].id))
    t = asset(env, kind="tire", inventory_no="AN-1", name="Anvelopă", cost="2000", method="linear", norm_km="40000", vehicle="ABC123")
    post(env, doc(env, "omvsd_intake", [{"asset_id": t["id"]}]))
    post(env, doc(env, "omvsd_commission", [{"asset_id": t["id"]}]))
    w = post(env, doc(env, "waybill", [{"stock_item_id": fuel["id"], "quantity": "30", "amount": "600", "extra": {"role": "fuel"}},
                                       {"asset_id": t["id"], "quantity": "1000", "extra": {"role": "wear"}}], params={"vehicle": "ABC123"}))  # fmt: skip
    assert codes(db, w["document_id"]) == [("811", "211", Decimal("600.00")), ("811", "214", Decimal("50.00"))]
    a = client.get(f"{base}/depozit/assets", headers=h).json()[0]
    assert Decimal(a["used_km"]) == 1000 and Decimal(a["amortized"]) == 50


def test_productie_si_materia_clientului(env):
    client, db, h, base, acc, *_ = env
    mat, prod = mk_item(env, "M"), mk_item(env, "P")
    r = post(env, doc(env, "prod_report", [
        {"stock_item_id": prod["id"], "amount": "500", "extra": {"role": "output"}},
        {"stock_item_id": mat["id"], "amount": "300", "extra": {"role": "material"}},
        {"amount": "50", "account_id": str(acc["812"].id), "account2_id": str(acc["811"].id), "extra": {"role": "service"}},
        {"stock_item_id": mat["id"], "amount": "20", "extra": {"role": "waste"}}]))  # fmt: skip
    assert codes(db, r["document_id"]) == [("211", "811", Decimal("20.00")), ("216", "811", Decimal("500.00")), ("811", "211", Decimal("300.00")), ("811", "812", Decimal("50.00"))]  # fmt: skip
    ci = post(env, doc(env, "client_intake", [{"amount": "800", "account_id": str(acc["913"].id)}]))
    assert codes(db, ci["document_id"]) == [("913", "000", Decimal("800.00"))]
    ct = post(env, doc(env, "client_transfer", [{"amount": "800", "account_id": str(acc["913"].id)}]))
    assert codes(db, ct["document_id"]) == [("000", "913", Decimal("800.00"))]
    sv = post(env, doc(env, "client_service", [{"amount": "1000", "account_id": str(acc["611"].id), "extra": {"role": "revenue"}}, {"amount": "700", "extra": {"role": "cost"}}]))  # fmt: skip
    assert codes(db, sv["document_id"]) == [("221", "611", Decimal("1000.00")), ("711", "811", Decimal("700.00"))]
    pc = post(env, doc(env, "proc_send", [{"stock_item_id": mat["id"], "amount": "100"}]))
    assert codes(db, pc["document_id"]) == [("811", "211", Decimal("100.00"))]
    pr = post(env, doc(env, "proc_return", [{"stock_item_id": prod["id"], "amount": "150"}]))
    assert codes(db, pr["document_id"]) == [("216", "811", Decimal("150.00"))]
    wip = post(env, doc(env, "wip", [{"amount": "90"}]))
    assert wip["memo_posted"]


def test_izolare_si_roluri(env, client, db):
    _, _, h, base, acc, grant, org = env
    item = mk_item(env)
    d = doc(env, "reprice", [{"stock_item_id": item["id"], "quantity": "1", "price": "1", "price2": "2"}])
    other_user = make_user(db, "altul@exemplu.md")
    other = make_org(db, other_user, "AO Altă")
    h2, base2 = auth_headers(other_user), f"/organizations/{other.id}"
    assert client.get(f"{base2}/depozit/docs/{d['id']}", headers=h2).status_code == 404
    assert client.post(f"{base2}/depozit/docs/{d['id']}/post", headers=h2).status_code == 404
    assert client.get(f"{base2}/depozit/docs", headers=h2).json() == []
    # articol străin într-un act al altei organizații
    r = client.post(f"{base2}/depozit/docs", json={"kind": "reprice", "doc_date": str(D), "lines": [{"stock_item_id": item["id"], "quantity": "1", "price": "1", "price2": "2"}]}, headers=h2)  # fmt: skip
    assert r.status_code == 404
    # ruta generică refuză documentul dedicat
    assert client.post(f"{base}/documents/{d['document_id']}/post", json={"operations": []}, headers=h).status_code in (409, 404, 422)
    # setări: cheie necunoscută
    assert client.put(f"{base}/depozit/settings", json={"nimic": "211"}, headers=h).status_code == 422
    assert client.put(f"{base}/depozit/settings", json={"goods": "217"}, headers=h).status_code == 200


def test_fisa_ov2_pe_angajat(env):
    """Fișa OV-2: eliberat (dare în exploatare pe persoană), restituit, proces-verbal de scoatere din uz."""
    from app.payroll.models import Person

    client, db, h, base, acc, grant, org = env
    p = Person(organization_id=org.id, full_name="Ionescu Ana (fictiv)", tab_number="T-7", idnp_enc="x")
    db.add(p)
    db.flush()
    a1, a2 = asset(env, name="Scaun ergonomic"), asset(env, inventory_no="OM-9", name="Lampă", method="linear", norm_months=24)
    for a in (a1, a2):
        ln = [{"asset_id": a["id"], "amount": "0", "quantity": "1"}]
        post(env, doc(env, "omvsd_intake", ln))
        post(env, doc(env, "omvsd_commission", ln, params={"person_id": str(p.id)}, doc_date=date(2026, 4, 1)))
    post(env, doc(env, "omvsd_return", [{"asset_id": a1["id"], "amount": "0", "quantity": "1"}], doc_date=date(2026, 5, 5)))
    post(env, doc(env, "omvsd_retire", [{"asset_id": a2["id"], "amount": "0", "quantity": "1"}], doc_date=date(2026, 6, 6)))
    r = client.get(f"{base}/depozit/ov2/{p.id}", headers=h)
    assert r.status_code == 200
    t = r.text
    assert "Nr. OV-2" in t and "Ionescu Ana (fictiv)" in t and "T-7" in t
    assert "Scaun ergonomic" in t and "01.04.2026" in t and "05.05.2026" in t and "06.06.2026" in t and "24 luni" in t
    import uuid as _u

    assert client.get(f"{base}/depozit/ov2/{_u.uuid4()}", headers=h).status_code == 404
    # obiectul returnat e eliberat altui angajat: restituirea primului nu apare pe fișa celui de-al doilea
    p2 = Person(organization_id=org.id, full_name="Rusu Dan (fictiv)", idnp_enc="x")
    db.add(p2)
    db.flush()
    post(env, doc(env, "omvsd_commission", [{"asset_id": a1["id"], "amount": "0", "quantity": "1"}],
                  params={"person_id": str(p2.id)}, doc_date=date(2026, 7, 1)))  # fmt: skip
    t2 = client.get(f"{base}/depozit/ov2/{p2.id}", headers=h).text
    assert "01.07.2026" in t2 and "05.05.2026" not in t2
