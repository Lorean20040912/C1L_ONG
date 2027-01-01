"""Lot L1: valute, articole de mișcare, casă în valută, transfer/conversie, registru de casă, documente bănești,
registratoare fiscale, formulare tipărite."""

from datetime import date
from decimal import Decimal

import pytest

from app.bank.models import BankAccount
from app.cashfin.words import amount_words
from app.catalogs.models import Counterparty
from app.payroll.models import Person
from tests.conftest import auth_headers, make_accounts, make_org, make_user


@pytest.fixture
def ong(db):
    user = make_user(db, "casier-l1@exemplu.md")
    org = make_org(db, user, "AO L1")
    acc = make_accounts(db, org, "211", "221", "225", "234", "241", "242", "243", "245", "425", "521", "537", "611",
                        "612", "712", "722")
    person = Person(organization_id=org.id, full_name="Maria Rusu", idnp_enc="x")
    sup = Counterparty(organization_id=org.id, name="Furnizor SRL", idno="1002600000009")
    mdl = BankAccount(organization_id=org.id, iban_enc="MD00AG0000000301", currency="MDL", account_id=acc["242"].id)
    eur = BankAccount(organization_id=org.id, iban_enc="MD00AG0000000302", currency="EUR", account_id=acc["243"].id)
    db.add_all([person, sup, mdl, eur])
    db.flush()
    return dict(user=user, org=org, acc=acc, person=person, sup=sup, mdl=mdl, eur=eur)


class Api:
    def __init__(self, client, ong):
        self.c, self.o = client, ong
        self.h = auth_headers(ong["user"])
        oid = ong["org"].id
        self.t = f"/organizations/{oid}/treasury"
        self.f = f"/organizations/{oid}/cashfin"

    def doc(self, **body):
        body.setdefault("doc_date", "2026-11-05")
        r = self.c.post(f"{self.t}/docs", json=body, headers=self.h)
        assert r.status_code == 201, r.text
        return r.json()["document_id"]

    def post(self, doc_id):
        r = self.c.post(f"{self.t}/docs/{doc_id}/post", headers=self.h)
        assert r.status_code == 200, r.text

    def entries(self, doc_id):
        rows = self.c.get(f"{self.f}/entries/{doc_id}", headers=self.h).json()
        return [(r["debit_account"], r["credit_account"], r["amount"]) for r in rows]

    def go(self, doc, **body):
        d = self.doc(**doc, **body)
        self.post(d)
        return d

    def get(self, path, **params):
        return self.c.get(f"{self.f}{path}", params=params, headers=self.h)

    def send(self, method, path, body):
        return self.c.request(method, f"{self.f}{path}", json=body, headers=self.h)


@pytest.fixture
def api(client, ong, db):
    a = Api(client, ong)
    a.db = db
    return a


def test_suma_in_litere():
    assert amount_words(Decimal("1234.50")) == "o mie două sute treizeci și patru de lei 50 bani"
    assert amount_words(Decimal("21000.07")) == "douăzeci și una de mii de lei 07 bani"
    assert amount_words(Decimal("1")) == "unu leu 00 bani"
    assert amount_words(Decimal("15.00"), "EUR").startswith("cincisprezece euro")


def test_valute_si_cursuri_manuale(api):
    cur = api.get("/currencies").json()
    assert cur[0]["code"] == "MDL" and cur[0]["is_main"]
    assert {"EUR", "USD", "RON"} <= {c["code"] for c in cur}
    assert api.send("POST", "/currencies", {"code": "eur", "name": "Dublura"}).status_code == 422
    assert api.send("POST", "/currencies", {"code": "bgn", "name": "Leva bulgărească"}).status_code == 201
    r = api.send("POST", "/exchange-rates/bulk", {"text": "2026-11-05;EUR;19.7543\n2026-11-05\tUSD\t17,1000"})
    assert r.status_code == 200 and r.json()["saved"] == 2
    assert api.send("POST", "/exchange-rates/bulk", {"text": "prost"}).status_code == 422
    eur = next(c for c in api.get("/currencies").json() if c["code"] == "EUR")
    assert Decimal(eur["last_rate"]) == Decimal("19.7543")
    conv = api.get("/convert", amount="100", from_currency="EUR", to_currency="MDL", on_date="2026-11-06").json()
    assert Decimal(conv["amount"]) == Decimal("1975.43")
    # MDL nu se dezactivează
    mdl = cur[0]
    assert api.send("PUT", f"/currencies/{mdl['id']}", {"code": "MDL", "name": "Leu", "is_active": False}).status_code == 422


def test_articole_de_miscare(api, ong):
    items = api.get("/cash-flow-items").json()
    assert any(i["is_target"] and i["direction"] == "in" for i in items)
    in_item = next(i for i in items if i["direction"] == "in" and not i["is_target"])
    out_item = next(i for i in items if i["direction"] == "out")
    bank = str(ong["mdl"].id)
    base = dict(kind="bank_receipt", operation="membership", amount="100.00", bank_account_id=bank)
    r = api.c.post(f"{api.t}/docs", json={**base, "doc_date": "2026-11-05", "cash_flow_item_id": out_item["id"]}, headers=api.h)
    assert r.status_code == 422  # articol de plată pe o încasare
    d = api.go(base, cash_flow_item_id=in_item["id"])
    rep = api.get("/cash-flow-report", date_from="2026-11-01", date_to="2026-11-30").json()
    row = next(x for x in rep["rows"] if x["item_id"] == in_item["id"])
    assert Decimal(row["receipts"]) == Decimal("100.00") and d
    assert api.send("DELETE", f"/cash-flow-items/{in_item['id']}", None).status_code == 422  # folosit


def test_operatiuni_noi_de_banca_si_casa(api, ong):
    a, bank = ong["acc"], str(ong["mdl"].id)
    assert api.entries(api.go(dict(kind="bank_receipt", operation="loan", amount="500.00", bank_account_id=bank,
                                   account_id=str(a["521"].id)))) == [("242", "521", "500.00")]
    assert api.entries(api.go(dict(kind="bank_payment", operation="bank_fee", amount="12.00", bank_account_id=bank,
                                  account_id=str(a["712"].id)))) == [("712", "242", "12.00")]
    d = api.go(dict(kind="bank_payment", operation="advance_issue", amount="200.00", bank_account_id=bank,
                    account_id=str(a["225"].id), person_id=str(ong["person"].id)))
    assert api.entries(d) == [("225", "242", "200.00")]
    d = api.go(dict(kind="cash_receipt", operation="fiscal_register", amount="300.00", account_id=str(a["611"].id)))
    assert api.entries(d) == [("241", "611", "300.00")]
    d = api.go(dict(kind="cash_receipt", operation="donation", amount="150.00", account_id=str(a["425"].id)))
    assert api.entries(d) == [("241", "425", "150.00")]


def test_casa_in_valuta_si_registru(api, ong):
    a = ong["acc"]
    d = api.go(dict(kind="cash_receipt", operation="other", amount="100.00", currency="EUR", exchange_rate="19.5000",
                    account_id=str(a["425"].id)))
    assert api.entries(d) == [("241", "425", "1950.00")]
    no_rate = api.c.post(f"{api.t}/docs", json=dict(kind="cash_receipt", operation="other", amount="10", currency="EUR",
                                                      doc_date="2026-11-05", account_id=str(a["425"].id)), headers=api.h)
    assert no_rate.status_code == 422
    # plata în valută peste sold: refuzată
    over = api.doc(kind="cash_payment", operation="other", amount="150.00", currency="EUR", exchange_rate="19.5000",
                   account_id=str(a["211"].id))
    assert api.c.post(f"{api.t}/docs/{over}/post", headers=api.h).status_code in (409, 422)
    api.go(dict(kind="cash_payment", operation="other", amount="40.00", currency="EUR", exchange_rate="19.6000",
                account_id=str(a["211"].id)))
    api.go(dict(kind="cash_receipt", operation="other", amount="200.00", account_id=str(a["425"].id), doc_date="2026-11-06"))
    book_eur = api.get("/cash-book", date_from="2026-11-01", date_to="2026-11-30", currency="EUR").json()
    assert Decimal(book_eur["closing"]) == Decimal("60.00")
    book = api.get("/cash-book", date_from="2026-11-01", date_to="2026-11-30").json()
    assert [d["day"] for d in book["days"]] == ["2026-11-06"] and Decimal(book["closing"]) == Decimal("200.00")
    html = api.get("/cash-book/print", date_from="2026-11-01", date_to="2026-11-30")
    assert html.status_code == 200 and "REGISTRU DE CASĂ" in html.text and "200,00" in html.text


def test_transfer_si_conversie(api, ong):
    a = ong["acc"]
    api.go(dict(kind="bank_receipt", operation="other", amount="1000.00", bank_account_id=str(ong["eur"].id),
                exchange_rate="19.0000", account_id=str(a["425"].id)))
    d = api.doc(kind="bank_transfer", operation="conversion", amount="1000.00", bank_account_id=str(ong["eur"].id),
                exchange_rate="19.0000", bank_account_to_id=str(ong["mdl"].id), amount_to="19100.00")
    r = api.c.post(f"{api.t}/docs/{d}/post", headers=api.h)
    assert r.status_code in (409, 422)  # diferența de curs cere cont
    d = api.go(dict(kind="bank_transfer", operation="conversion", amount="1000.00", bank_account_id=str(ong["eur"].id),
                    exchange_rate="19.0000", bank_account_to_id=str(ong["mdl"].id), amount_to="19100.00",
                    account_id=str(a["537"].id)))
    assert api.entries(d) == [("242", "243", "19000.00"), ("242", "537", "100.00")]
    # câștigul e pe 242 (MDL): rândul diferenței nu ține valută
    from app.posting.models import EntryLine

    db = api.db
    assert [x.currency for x in db.query(EntryLine).filter(EntryLine.document_id == d).order_by(EntryLine.amount.desc())] == ["EUR", None]
    # cumpărare de EUR cu pierdere: diferența Dt 537 / Kt 242 — tot fără valută; vânzare cu pierdere: Kt 243 în EUR
    d = api.go(dict(kind="bank_transfer", operation="conversion", amount="1950.00", bank_account_id=str(ong["mdl"].id),
                    bank_account_to_id=str(ong["eur"].id), amount_to="100.00", exchange_rate_to="19.0000",
                    account_id=str(a["537"].id)))
    assert api.entries(d) == [("243", "242", "1900.00"), ("537", "242", "50.00")]
    assert [x.currency for x in db.query(EntryLine).filter(EntryLine.document_id == d).order_by(EntryLine.amount.desc())] == ["EUR", None]
    d = api.go(dict(kind="bank_transfer", operation="conversion", amount="100.00", bank_account_id=str(ong["eur"].id),
                    exchange_rate="19.0000", bank_account_to_id=str(ong["mdl"].id), amount_to="1850.00",
                    account_id=str(a["537"].id)))
    rows = db.query(EntryLine).filter(EntryLine.document_id == d).order_by(EntryLine.amount.desc()).all()
    assert [(x.currency, x.currency_amount) for x in rows] == [("EUR", Decimal("100.00")), ("EUR", Decimal("0.00"))]
    same = api.c.post(f"{api.t}/docs", json=dict(kind="bank_transfer", operation="own_accounts", amount="10",
                                                  amount_to="10", doc_date="2026-11-05",
                                                  bank_account_id=str(ong["mdl"].id),
                                                  bank_account_to_id=str(ong["mdl"].id)), headers=api.h)
    assert same.status_code == 422


def test_registru_extras_avansuri_si_tipar(api, ong):
    a, bank = ong["acc"], str(ong["mdl"].id)
    api.go(dict(kind="bank_receipt", operation="membership", amount="500.00", bank_account_id=bank))
    d = api.go(dict(kind="cash_receipt", operation="from_bank", amount="100.00", bank_account_id=bank, payee_name="Casa"))
    api.go(dict(kind="bank_payment", operation="advance_issue", amount="80.00", bank_account_id=bank,
                account_id=str(a["225"].id), person_id=str(ong["person"].id)))
    reg = api.get("/register", date_from="2026-11-01", date_to="2026-11-30").json()
    assert len(reg["rows"]) == 3 and Decimal(reg["total_receipts"]) == Decimal("600.00")
    st = api.get("/bank-statement", bank_account_id=bank, date_from="2026-11-01", date_to="2026-11-30").json()
    assert Decimal(st["closing"]) == Decimal("500.00") - Decimal("100.00") - Decimal("80.00")
    adv = api.get("/advances-outstanding", on_date="2026-12-15").json()
    assert adv[0]["person_name"] == "Maria Rusu" and Decimal(adv[0]["balance"]) == Decimal("80.00")
    assert adv[0]["days_outstanding"] == 40
    pko = api.c.get(f"{api.f}/print/{d}", headers=api.h)
    assert pko.status_code == 200 and "DISPOZIȚIE DE ÎNCASARE" in pko.text and "o sută de lei" in pko.text


def test_documente_banesti(api, ong):
    a = ong["acc"]
    t = api.send("POST", "/money-doc-types", {"name": "Bon valoric carburant", "unit_value": "50.00",
                                               "account_id": str(a["245"].id)})
    assert t.status_code == 201, t.text
    tid = t.json()["id"]
    out_first = api.send("POST", "/money-doc-movements", {"type_id": tid, "movement": "out", "doc_date": "2026-11-05",
                                                           "quantity": 5, "person_id": str(ong["person"].id)})
    assert out_first.status_code == 422  # stoc insuficient
    mv = api.send("POST", "/money-doc-movements", {"type_id": tid, "movement": "in", "doc_date": "2026-11-05",
                                                    "quantity": 20, "counter_account_id": str(a["241"].id)})
    assert mv.status_code == 201, mv.text
    doc_id = mv.json()["document_id"]
    p = api.c.post(f"{api.f}/money-doc-movements/{doc_id}/post", headers=api.h)
    assert p.status_code == 200, p.text
    assert api.entries(doc_id) == [("245", "241", "1000.00")]
    out = api.send("POST", "/money-doc-movements", {"type_id": tid, "movement": "out", "doc_date": "2026-11-06",
                                                     "quantity": 5, "person_id": str(ong["person"].id)})
    assert out.status_code == 201
    stock = next(x for x in api.get("/money-doc-types").json() if x["id"] == tid)
    assert stock["quantity"] == 15 and Decimal(stock["amount"]) == Decimal("750.00")
    assert api.send("PUT", f"/money-doc-movements/{doc_id}", {"type_id": tid, "movement": "in",
                                                               "doc_date": "2026-11-05", "quantity": 1}).status_code == 422
    assert len(api.get("/money-doc-movements", type_id=tid).json()) == 2


def test_registrator_fiscal_raport_z(api, ong):
    a = ong["acc"]
    reg = api.send("POST", "/fiscal-registers", {"name": "Casa 1", "serial_no": "CM-001",
                                                  "revenue_account_id": str(a["611"].id),
                                                  "bank_account_id": str(ong["mdl"].id)})
    assert reg.status_code == 201, reg.text
    z = api.send("POST", "/fiscal-reports", {"register_id": reg.json()["id"], "report_date": "2026-11-07",
                                              "cash_amount": "120.00", "card_amount": "80.00", "report_no": "Z-15"})
    assert z.status_code == 201, z.text
    zid = z.json()["document_id"]
    assert api.c.post(f"{api.f}/fiscal-reports/{zid}/post", headers=api.h).status_code == 200
    assert api.entries(zid) == [("241", "611", "120.00"), ("242", "611", "80.00")]
    assert api.c.post(f"{api.f}/fiscal-reports/{zid}/unpost", headers=api.h).status_code == 204
    assert api.send("DELETE", f"/fiscal-reports/{zid}", None).status_code == 204
    assert api.get("/fiscal-reports").json() == []


def test_verificare_sold_creditor_casa(api, ong, db):
    from datetime import date as d
    from app.verifications import checks
    from app.verifications.settings import load_config
    from app.posting.engine import LineInput, post_document
    from app.documents.models import Document
    from app.core.enums import DocumentType

    doc = Document(organization_id=ong["org"].id, type=DocumentType.other, doc_date=d(2026, 11, 5), total_amount=Decimal(10))
    db.add(doc)
    db.flush()
    post_document(db, organization_id=ong["org"].id, document_id=doc.id, user_id=ong["user"].id,
                  lines=[LineInput(debit_account_id=ong["acc"]["211"].id, credit_account_id=ong["acc"]["241"].id,
                                   amount=Decimal(10), entry_date=d(2026, 11, 5))])
    rep = checks.run_all(db, ong["org"].id, load_config(db, ong["org"].id), d(2026, 11, 1), d(2026, 11, 30))
    chk = next(c for c in rep.checks if c.code == "cash_bank_negative")
    assert chk.count == 1 and "241" in chk.items[0].message


def test_comisionul_bancar_pe_linia_de_buget(api, ong, db):
    from app.grants.models import BudgetLine, Grant
    from app.posting.models import EntryLine

    org, bank = ong["org"], str(ong["mdl"].id)
    g = Grant(organization_id=org.id, code="P-1", title="Proiect", funding_type="grant", currency="MDL",
              total_amount=Decimal(1000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    other = Grant(organization_id=org.id, code="P-2", title="Alt proiect", funding_type="grant", currency="MDL",
                  total_amount=Decimal(1000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    db.add_all([g, other])
    db.flush()
    line = BudgetLine(grant_id=g.id, code="6.1", name="Servicii bancare", planned_amount=Decimal(100))
    db.add(line)
    db.flush()
    fee = dict(kind="bank_payment", operation="bank_fee", amount="12.00", bank_account_id=bank, account_id=str(ong["acc"]["712"].id))
    r = api.c.post(f"{api.t}/docs", json={**fee, "doc_date": "2026-11-05", "grant_id": str(other.id), "budget_line_id": str(line.id)}, headers=api.h)
    assert r.status_code == 422 and "nu aparține grantului" in r.text
    d = api.go(fee, budget_line_id=str(line.id))  # proiectul vine din linie
    out = api.c.get(f"{api.t}/docs/{d}", headers=api.h).json()
    assert out["budget_line_id"] == str(line.id) and out["grant_id"] == str(g.id)
    rows = db.query(EntryLine).filter(EntryLine.document_id == d).all()
    assert [(x.grant_id, x.budget_line_id) for x in rows] == [(g.id, line.id)]


def test_articole_de_miscare_srl_fara_granturi(client, db):
    from app.workspaces.models import EntityType

    user = make_user(db, "casier-srl@exemplu.md")
    org = make_org(db, user, "SRL L1")
    org.entity_type = EntityType.srl
    db.flush()
    items = client.get(f"/organizations/{org.id}/cashfin/cash-flow-items", headers=auth_headers(user)).json()
    names = " ".join(i["name"] for i in items).lower()
    assert "clienți" in names and not any(i["is_target"] for i in items)
    assert not any(w in names for w in ("grant", "cotizații", "surse țintă", "donații"))


def test_operatiunile_ong_nu_apar_la_srl(client, db):
    from app.workspaces.models import EntityType

    user = make_user(db, "casier-srl2@exemplu.md")
    org = make_org(db, user, "SRL L1 bis")
    org.entity_type = EntityType.srl
    db.flush()
    h = auth_headers(user)
    meta = client.get(f"/organizations/{org.id}/treasury/meta", headers=h).json()
    codes = {o["code"] for k in meta for o in k["operations"]}
    assert "customer" in codes and not codes & {"tranche", "membership", "grant_refund", "donation"}
    assert not any("grant" in o["optional"] for k in meta for o in k["operations"])
    ops = client.get(f"/organizations/{org.id}/payment-orders/operations", headers=h).json()
    assert "tranche" not in {o["code"] for o in ops["incoming"]}


def test_articole_de_miscare_ii_fara_dividende(client, db):
    from app.workspaces.models import EntityType

    user = make_user(db, "casier-ii@exemplu.md")
    org = make_org(db, user, "ÎI L1")
    org.entity_type = EntityType.ii
    db.flush()
    items = client.get(f"/organizations/{org.id}/cashfin/cash-flow-items", headers=auth_headers(user)).json()
    names = " | ".join(i["name"] for i in items)
    assert "titular" in names and "Dividende" not in names and "fondatorilor" not in names


def test_comisionul_pe_proiect_merge_pe_cheltuielile_cu_destinatie_speciala(api, ong, db):
    from app.grants.models import Grant

    org, bank = ong["org"], str(ong["mdl"].id)
    make_accounts(db, org, "713", "713.5", "716", "716.1")
    g = Grant(organization_id=org.id, code="P-9", title="Proiect", funding_type="grant", currency="MDL",
              total_amount=Decimal(1000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    db.add(g)
    db.flush()
    fee = dict(kind="bank_payment", operation="bank_fee", amount="5.00", bank_account_id=bank)
    assert api.entries(api.go(fee, grant_id=str(g.id))) == [("716.1", "242", "5.00")]
    assert api.entries(api.go(fee)) == [("713.5", "242", "5.00")]
