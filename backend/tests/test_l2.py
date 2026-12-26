"""Lotul L2: fișa contrapartidei, conturi bancare, acorduri, documente de achiziții / vânzări, TVA pe avansuri,
solduri, act de verificare / inventariere, e-Factura emisă."""

from datetime import date
from decimal import Decimal

import pytest

from app.catalogs.models import Counterparty
from tests.conftest import auth_headers, make_accounts, make_org, make_user


@pytest.fixture
def firm(db):
    user = make_user(db, "l2@exemplu.md")
    org = make_org(db, user, "AO L2")
    org.vat_payer_from = date(2025, 1, 1)
    org.vat_code = "0612345"
    acc = make_accounts(db, org, "217", "221", "224", "241", "242", "521", "523", "534.4", "617", "618", "712", "533", "716")
    sup = Counterparty(organization_id=org.id, name="SRL Furnizor", idno="1003600000011", vat_code="0600011")
    novat = Counterparty(organization_id=org.id, name="ÎI Fără TVA", idno="1003600000012")
    cli = Counterparty(organization_id=org.id, name="SRL Client", idno="1003600000021", vat_code="0600021")
    cli2 = Counterparty(organization_id=org.id, name="SA Client 2", idno="1003600000022")
    db.add_all([sup, novat, cli, cli2])
    db.flush()
    return dict(user=user, org=org, acc=acc, sup=sup, novat=novat, cli=cli, cli2=cli2)


class Api:
    def __init__(self, tc, f):
        self.c, self.f = tc, f
        self.h = auth_headers(f["user"])
        self.base = f"/organizations/{f['org'].id}/l2"

    def doc(self, kind, lines, cp="sup", date_="2026-11-10", **kw):
        body = dict(kind=kind, doc_date=date_, lines=lines)
        if cp:
            body["counterparty_id"] = str(self.f[cp].id)
        body.update(kw)
        return self.c.post(f"{self.base}/docs", json=body, headers=self.h)

    def posted(self, kind, lines, **kw):
        r = self.doc(kind, lines, **kw)
        assert r.status_code == 201, r.text
        did = r.json()["document_id"]
        p = self.c.post(f"{self.base}/docs/{did}/post", headers=self.h)
        assert p.status_code == 200, p.text
        return did

    def preview(self, did):
        r = self.c.post(f"{self.base}/docs/{did}/preview", headers=self.h)
        assert r.status_code == 200, r.text
        return [(x["debit_account"], x["credit_account"], Decimal(x["amount"])) for x in r.json()]


@pytest.fixture
def api(client, firm):
    return Api(client, firm)


def L(desc="Rând", amount="1000.00", **kw):
    return dict(description=desc, amount=amount, **kw)


# ───────────── contrapartide, bănci, acorduri ─────────────


def test_creare_rapida_si_fisa(api, firm):
    r = api.c.post(f"{api.base}/counterparties/quick", json={"name": "Furnizor nou"}, headers=api.h)
    assert r.status_code == 201 and r.json()["existing"] is False and r.json()["idno"] is None
    r = api.c.post(f"{api.base}/counterparties/quick", json={"idno": "1003600000011"}, headers=api.h)
    assert r.status_code == 201 and r.json()["existing"] is True and r.json()["name"] == "SRL Furnizor"
    assert api.c.post(f"{api.base}/counterparties/quick", json={}, headers=api.h).status_code == 422
    cid = firm["sup"].id
    r = api.c.patch(f"{api.base}/counterparties/{cid}", json={"director": "I. Popescu", "kind": "supplier"}, headers=api.h)
    assert r.status_code == 200 and r.json()["director"] == "I. Popescu" and r.json()["name"] == "SRL Furnizor"
    # IDNO duplicat
    r = api.c.patch(f"{api.base}/counterparties/{firm['cli'].id}", json={"idno": "1003600000011"}, headers=api.h)
    assert r.status_code == 409


def test_conturi_bancare_un_singur_principal(api, firm):
    cid = firm["sup"].id
    url = f"{api.base}/counterparties/{cid}/bank-accounts"
    a = api.c.post(url, json={"iban": "md61 ag00 0000 0225 1000 0001", "bank_name": "BC Agro", "is_main": True}, headers=api.h)
    assert a.status_code == 201 and a.json()["iban"] == "MD61AG000000022510000001"
    b = api.c.post(url, json={"iban": "MD18VI000000000000000002", "currency": "EUR", "is_main": True}, headers=api.h)
    assert b.status_code == 201
    assert api.c.post(url, json={"iban": "MD18VI000000000000000002"}, headers=api.h).status_code == 409
    card = api.c.get(f"{api.base}/counterparties/{cid}", headers=api.h).json()
    assert [x["is_main"] for x in card["bank_accounts"]] == [True, False] and card["bank_accounts"][0]["currency"] == "EUR"
    assert api.c.delete(f"{url}/{b.json()['id']}", headers=api.h).status_code == 204


def test_acord_valuta_uc_si_conturi(api, firm):
    cid = firm["sup"].id
    url = f"{api.base}/counterparties/{cid}/agreements"
    r = api.c.post(url, json={"number": "C-1", "currency": "MDL", "conventional_units": True}, headers=api.h)
    assert r.status_code == 422  # u.c. cer valută
    r = api.c.post(url, json={"number": "C-1", "currency": "EUR", "conventional_units": True, "uc_reference_rate": "19.5",
                              "accounts": {"payable": "999"}}, headers=api.h)
    assert r.status_code == 422  # cont inexistent
    r = api.c.post(url, json={"number": "C-1", "currency": "EUR", "conventional_units": True, "uc_reference_rate": "19.5",
                              "is_default": True, "accounts": {"payable": "521"}}, headers=api.h)
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    c = api.c.post(f"{api.base}/agreements/{aid}/convert", json={"amount": "100"}, headers=api.h).json()
    assert Decimal(c["result"]) == Decimal("1950.00") and c["conventional_units"] is True
    c = api.c.post(f"{api.base}/agreements/{aid}/convert", json={"amount": "1950", "to": "currency"}, headers=api.h).json()
    assert Decimal(c["result"]) == Decimal("100.00")
    # al doilea acord implicit îl înlocuiește pe primul
    api.c.post(url, json={"number": "C-2", "currency": "MDL", "is_default": True}, headers=api.h)
    ags = api.c.get(url, headers=api.h).json()
    assert sorted(a["is_default"] for a in ags) == [False, True]


def test_setari_conturi_decontare(api, firm):
    assert api.c.get(f"{api.base}/settings", headers=api.h).json()["accounts"]["payable"] == "521"
    assert api.c.put(f"{api.base}/settings", json={"accounts": {"payable": "000"}}, headers=api.h).status_code == 422
    assert api.c.put(f"{api.base}/settings", json={"accounts": {"nu_exista": "521"}}, headers=api.h).status_code == 422
    r = api.c.put(f"{api.base}/settings", json={"accounts": {"bad_debt": "716"}}, headers=api.h)
    assert r.status_code == 200 and r.json()["accounts"]["bad_debt"] == "716"


# ───────────── achiziții ─────────────


def test_cheltuieli_suplimentare_cu_tva_deductibila(api):
    did = api.posted("additional_costs", [L("Transport", "500.00", vat_rate="20")])
    assert api.preview(did) == [("217", "521", Decimal("500.00")), ("534.4", "521", Decimal("100.00"))]


def test_tva_nedeductibila_intra_in_cost(api):
    did = api.posted("additional_costs", [L("Transport", "500.00", vat_rate="20", vat_deductible=False)])
    assert api.preview(did) == [("217", "521", Decimal("600.00"))]


def test_organizatie_neplatitoare_tva_nu_deduce(api, firm):
    firm["org"].vat_payer_from = None
    did = api.posted("additional_costs", [L("Transport", "500.00", vat_rate="20")])
    assert api.preview(did) == [("217", "521", Decimal("600.00"))]


def test_furnizor_fara_tva_nu_cere_tva(api):
    did = api.posted("additional_costs", [L("Transport", "500.00")], cp="novat")
    assert api.preview(did) == [("217", "521", Decimal("500.00"))]
    r = api.doc("additional_costs", [L("Transport", "500.00", vat_rate="20")], cp="novat")
    did = r.json()["document_id"]
    p = api.c.post(f"{api.base}/docs/{did}/post", headers=api.h)
    assert p.status_code == 422 and "plătitor de TVA" in p.json()["detail"]


def test_returnare_catre_furnizor(api):
    did = api.posted("supplier_return", [L("Marfă returnată", "300.00", vat_rate="20")])
    assert api.preview(did) == [("521", "217", Decimal("300.00")), ("521", "534.4", Decimal("60.00"))]


def test_ajustare_intrare_plus_si_minus(api):
    base = api.posted("additional_costs", [L("Transport", "500.00")])
    r = api.doc("intake_adjustment", [L("Diferență preț", "-50.00")])
    assert r.status_code == 422  # cere documentul de bază
    did = api.posted("intake_adjustment", [L("Diferență preț", "-50.00"), L("Suplimentar", "20.00")], related_document_id=base)
    assert api.preview(did) == [("521", "217", Decimal("50.00")), ("217", "521", Decimal("20.00"))]


def test_import_cu_valuta_taxa_vamala_si_tva(api, firm):
    body = dict(currency="EUR", exchange_rate="20.0000",
                payload={"customs_duty": "100.00", "import_vat": "420.00", "customs_account_id": str(firm["acc"]["533"].id)})
    r = api.doc("import_goods", [L("Marfă A", "100.00"), L("Marfă B", "300.00")], **body)
    assert r.status_code == 201, r.text
    did = r.json()["document_id"]
    api.c.post(f"{api.base}/docs/{did}/post", headers=api.h)
    pv = api.preview(did)
    assert ("217", "521", Decimal("2000.00")) in pv and ("217", "521", Decimal("6000.00")) in pv
    assert ("217", "533", Decimal("25.00")) in pv and ("217", "533", Decimal("75.00")) in pv  # taxa repartizată 1:3
    assert ("534.4", "533", Decimal("420.00")) in pv
    # fără curs
    r = api.doc("import_goods", [L("Marfă", "100.00")], currency="EUR")
    assert r.status_code == 422
    # fără contul vamal
    r = api.doc("import_goods", [L("Marfă", "100.00")], currency="EUR", exchange_rate="20", payload={"customs_duty": "10"})
    p = api.c.post(f"{api.base}/docs/{r.json()['document_id']}/post", headers=api.h)
    assert p.status_code == 422


def test_achizitie_prin_comision(api, firm):
    did = api.posted("commission_purchase", [L("Marfă comitent", "1000.00", vat_rate="20")],
                     payload={"principal_id": str(firm["cli"].id)})
    assert api.preview(did) == [("221", "521", Decimal("1200.00"))]
    assert api.doc("commission_purchase", [L("x")]).status_code == 422  # fără comitent


# ───────────── decontări ─────────────


def test_tva_pe_avans_si_compensare(api, firm):
    # avans primit 1200 cu TVA 20% → TVA 200
    va = api.posted("vat_advance_received", [L("Avans", "1200.00", vat_rate="20")], cp="cli")
    assert api.preview(va) == [("523", "534.4", Decimal("200.00"))]
    off = api.posted("advance_offset_received", [L("Compensare", "1000.00", vat_rate="20")], cp="cli")
    assert api.preview(off) == [("523", "221", Decimal("1200.00")), ("534.4", "523", Decimal("200.00"))]
    giv = api.posted("advance_offset_given", [L("Compensare", "500.00")])
    assert api.preview(giv) == [("521", "224", Decimal("500.00"))]
    vg = api.posted("vat_advance_given", [L("Avans", "600.00", vat_rate="20")])
    assert api.preview(vg) == [("534.4", "224", Decimal("100.00"))]


def test_tva_pe_avans_primit_cere_platitor(api, firm):
    firm["org"].vat_payer_from = None
    r = api.doc("vat_advance_received", [L("Avans", "1200.00", vat_rate="20")], cp="cli")
    p = api.c.post(f"{api.base}/docs/{r.json()['document_id']}/post", headers=api.h)
    assert p.status_code == 422


def test_ajustarea_creantei(api, firm):
    assert api.preview(api.posted("receivable_adjustment", [L("Creanță veche", "300.00")], cp="cli",
                                  payload={"subtype": "write_off"})) == [("712", "221", Decimal("300.00"))]
    assert api.preview(api.posted("receivable_adjustment", [L("Compensare", "100.00")], cp="cli",
                                  payload={"subtype": "offset"})) == [("521", "221", Decimal("100.00"))]
    r = api.doc("receivable_adjustment", [L("x", "10.00")], cp="cli", payload={"subtype": "reclass"})
    assert api.c.post(f"{api.base}/docs/{r.json()['document_id']}/post", headers=api.h).status_code == 422
    assert api.preview(api.posted("receivable_adjustment", [L("Reclasificare", "10.00")], cp="cli",
                                  payload={"subtype": "reclass", "debit_account_id": str(firm["acc"]["224"].id),
                                           "credit_account_id": str(firm["acc"]["221"].id)})) == [("224", "221", Decimal("10.00"))]
    # tip lipsă
    r = api.doc("receivable_adjustment", [L("x", "10.00")], cp="cli")
    assert api.c.post(f"{api.base}/docs/{r.json()['document_id']}/post", headers=api.h).status_code == 422


# ───────────── vânzări ─────────────


def test_prestari_mai_multe_contrapartide(api, firm):
    lines = [L("Training A", "1000.00", vat_rate="20", counterparty_id=str(firm["cli"].id)),
             L("Training B", "500.00", counterparty_id=str(firm["cli2"].id), revenue_type="organization")]
    did = api.posted("multi_service_sale", lines, cp=None)
    assert api.preview(did) == [("221", "618", Decimal("1000.00")), ("221", "534.4", Decimal("200.00")),
                                ("221", "617", Decimal("500.00"))]
    # fără client pe rând
    r = api.doc("multi_service_sale", [L("x")], cp=None)
    assert api.c.post(f"{api.base}/docs/{r.json()['document_id']}/post", headers=api.h).status_code == 422


def test_ajustare_vanzare_cu_semn(api):
    d0 = api.doc("multi_service_sale", [L("x")], cp=None).json()["document_id"]
    did = api.posted("sales_adjustment", [L("Reducere", "-100.00", vat_rate="20")], cp="cli", related_document_id=d0)
    assert api.preview(did) == [("618", "221", Decimal("100.00")), ("534.4", "221", Decimal("20.00"))]


def test_vanzare_prin_comision(api, firm):
    did = api.posted("commission_sale", [L("Marfă comitent", "1000.00")], cp="cli",
                     payload={"principal_id": str(firm["cli2"].id), "commission_rate": "10", "commission_vat_rate": "20"})
    assert api.preview(did) == [("221", "521", Decimal("1000.00")), ("521", "618", Decimal("100.00")),
                                ("521", "534.4", Decimal("20.00"))]
    r = api.doc("commission_sale", [L("x")], cp="cli", payload={"principal_id": str(firm["cli2"].id)})
    assert api.c.post(f"{api.base}/docs/{r.json()['document_id']}/post", headers=api.h).status_code == 422  # fără %


def test_comert_cu_amanuntul_tva_inclusa(api, firm):
    did = api.posted("retail_sale", [L("Vânzări ziua", "1200.00", vat_rate="20")], cp=None)
    assert api.preview(did) == [("241", "618", Decimal("1000.00")), ("241", "534.4", Decimal("200.00"))]
    did = api.posted("retail_sale", [L("Card", "500.00")], cp=None, payload={"receipt_account_id": str(firm["acc"]["242"].id)})
    assert api.preview(did) == [("242", "618", Decimal("500.00"))]


def test_acord_cu_conturi_proprii_inlocuieste_setarea(api, firm):
    cid = firm["sup"].id
    a = api.c.post(f"{api.base}/counterparties/{cid}/agreements",
                   json={"number": "X", "accounts": {"payable": "533"}}, headers=api.h).json()
    did = api.posted("additional_costs", [L("Transport", "100.00")], agreement_id=a["id"])
    assert api.preview(did) == [("217", "533", Decimal("100.00"))]


def test_document_valuta_inregistreaza_suma_in_valuta(api, db):
    from sqlalchemy import select
    from app.posting.models import EntryLine

    did = api.posted("additional_costs", [L("Transport", "100.00")], currency="USD", exchange_rate="17.5")
    row = db.scalars(select(EntryLine).where(EntryLine.document_id == did)).one()
    assert row.amount == Decimal("1750.00") and row.currency == "USD" and row.currency_amount == Decimal("100.00")


# ───────────── documente fără înregistrări ─────────────


def test_factura_de_plata_se_converteste(api, firm):
    r = api.doc("payment_invoice_in", [L("Servicii", "800.00", vat_rate="20")])
    did = r.json()["document_id"]
    assert api.c.post(f"{api.base}/docs/{did}/post", headers=api.h).status_code == 422  # nu se înregistrează
    c = api.c.post(f"{api.base}/docs/{did}/convert-to-invoice", headers=api.h)
    assert c.status_code == 201 and c.json()["kind"] == "invoice_received"
    assert api.c.post(f"{api.base}/docs/{did}/convert-to-invoice", headers=api.h).status_code == 409
    r = api.doc("payment_invoice_out", [L("Training", "900.00", vat_rate="20")], cp="cli")
    c = api.c.post(f"{api.base}/docs/{r.json()['document_id']}/convert-to-invoice", headers=api.h)
    assert c.status_code == 201 and c.json()["kind"] == "sales_invoice"
    inv = api.c.get(f"/organizations/{firm['org'].id}/sales/invoices/{c.json()['document_id']}", headers=api.h).json()
    assert Decimal(inv["net"]) == 900 and Decimal(inv["vat"]) == 180


def test_procura(api):
    assert api.doc("power_of_attorney", [], cp="sup").status_code == 422
    r = api.doc("power_of_attorney", [L("Hârtie A4", "1.00")], cp="sup", payload={"person_name": "A. Ionescu", "valid_until": "2026-12-31"})
    assert r.status_code == 201 and r.json()["doc_number"].startswith("PR-2026-")


def test_document_inregistrat_nu_se_modifica_si_generic_refuzat(api):
    did = api.posted("additional_costs", [L("Transport", "100.00")])
    body = dict(doc_date="2026-11-10", counterparty_id=str(api.f["sup"].id), lines=[L("x", "5.00")])
    assert api.c.put(f"{api.base}/docs/{did}", json=body, headers=api.h).status_code == 409
    assert api.c.delete(f"{api.base}/docs/{did}", headers=api.h).status_code == 409
    g = api.c.post(f"/organizations/{api.f['org'].id}/documents/{did}/post", json={"operations": []}, headers=api.h)
    assert g.status_code in (409, 422, 404, 405)
    assert api.c.post(f"{api.base}/docs/{did}/unpost", headers=api.h).status_code == 204
    assert api.c.put(f"{api.base}/docs/{did}", json=body, headers=api.h).status_code == 200


# ───────────── solduri, verificare, inventariere ─────────────


def test_solduri_avansuri_verificare_si_inventariere(api, firm):
    api.posted("additional_costs", [L("Transport", "500.00")])  # Kt 521 furnizor
    api.posted("vat_advance_received", [L("Avans", "1200.00", vat_rate="20")], cp="cli")  # Dt 523 cli 200
    api.posted("multi_service_sale", [L("Training", "1000.00", counterparty_id=str(firm["cli"].id))], cp=None)  # Dt 221 cli 1000
    b = api.c.get(f"{api.base}/balances?date_to=2026-11-30", headers=api.h).json()
    by = {(r["counterparty"], r["account_code"]): Decimal(r["closing"]) for r in b["rows"]}
    assert by[("SRL Furnizor", "521")] == Decimal("-500.00") and by[("SRL Client", "221")] == Decimal("1000.00")
    adv = api.c.get(f"{api.base}/advances?as_of=2026-11-30", headers=api.h).json()
    assert adv["given"] == [] and [Decimal(r["closing"]) for r in adv["received"]] == [Decimal("-200.00")]  # doar TVA (Dt 523)
    rec = api.c.get(f"{api.base}/reconciliation?counterparty_id={firm['cli'].id}&date_from=2026-11-01&date_to=2026-11-30", headers=api.h).json()
    assert Decimal(rec["net_balance"]) == Decimal("1200.00") and Decimal(rec["they_owe"]) == Decimal("1200.00")
    row221 = next(x for x in rec["lines"] if x["account_code"] == "221")
    assert Decimal(row221["opening"]) == 0 and Decimal(row221["debit"]) == Decimal("1000.00")
    inv = api.c.get(f"{api.base}/inventory?as_of=2026-11-30", headers=api.h).json()
    assert Decimal(inv["total_payable"]) == Decimal("500.00") and Decimal(inv["total_receivable"]) == Decimal("1200.00")
    # actul de inventariere → ajustări pentru creanța nerecuperabilă
    r = api.doc("inventory_act", [dict(description="SRL Client", amount="1000.00", counterparty_id=str(firm["cli"].id),
                                       extra={"uncollectible": True, "receivable": "1000.00"})], cp=None)
    assert r.status_code == 201, r.text
    g = api.c.post(f"{api.base}/docs/{r.json()['document_id']}/generate-adjustments", headers=api.h)
    assert g.status_code == 201 and len(g.json()["adjustments"]) == 1
    assert api.c.post(f"{api.base}/docs/{r.json()['document_id']}/generate-adjustments", headers=api.h).status_code == 409
    adj_id = g.json()["adjustments"][0]
    assert api.c.post(f"{api.base}/docs/{adj_id}/post", headers=api.h).status_code == 200


def test_act_de_verificare_se_salveaza(api, firm):
    r = api.doc("reconciliation_act", [], cp="cli",
                payload={"date_from": "2026-11-01", "date_to": "2026-11-30", "our_balance": "1000.00",
                         "their_balance": "900.00", "difference": "100.00", "status": "disputed"})
    assert r.status_code == 201 and r.json()["payload"]["status"] == "disputed"


# ───────────── izolare și roluri ─────────────


def test_izolare_intre_organizatii(client, db, firm):
    other_user = make_user(db, "alta@exemplu.md")
    org2 = make_org(db, other_user, "Altă organizație")
    h2 = auth_headers(other_user)
    base2 = f"/organizations/{org2.id}/l2"
    api = Api(client, firm)
    did = api.doc("additional_costs", [L("x")]).json()["document_id"]
    assert client.get(f"{base2}/docs/{did}", headers=h2).status_code == 404
    assert client.put(f"{base2}/docs/{did}", json=dict(doc_date="2026-11-10", lines=[L("x")]), headers=h2).status_code == 404
    assert client.post(f"{base2}/docs/{did}/post", headers=h2).status_code == 404
    assert client.get(f"{base2}/counterparties/{firm['sup'].id}", headers=h2).status_code == 404
    assert client.patch(f"{base2}/counterparties/{firm['sup'].id}", json={"phone": "1"}, headers=h2).status_code == 404
    assert client.post(f"{base2}/counterparties/{firm['sup'].id}/agreements", json={"number": "1"}, headers=h2).status_code == 404
    # referințe străine în corpul documentului
    r = client.post(f"{base2}/docs", json=dict(kind="additional_costs", doc_date="2026-11-10", counterparty_id=str(firm["sup"].id),
                                               lines=[L("x")]), headers=h2)
    assert r.status_code == 422
    assert client.get(f"{base2}/docs", headers=h2).json() == []
    assert client.get(f"{base2}/balances", headers=h2).json()["rows"] == []


def test_rol_auditor_nu_scrie(client, db, firm):
    from app.core.enums import UserRole
    from app.auth.models import OrganizationMember
    from sqlalchemy import select

    aud = make_user(db, "audit@exemplu.md")
    db.add(OrganizationMember(organization_id=firm["org"].id, user_id=aud.id, role=UserRole.auditor))
    db.flush()
    h = auth_headers(aud)
    base = f"/organizations/{firm['org'].id}/l2"
    assert client.get(f"{base}/docs", headers=h).status_code == 200
    assert client.post(f"{base}/docs", json=dict(kind="additional_costs", doc_date="2026-11-10", counterparty_id=str(firm["sup"].id),
                                                 lines=[L("x")]), headers=h).status_code == 403
    assert client.put(f"{base}/settings", json={"accounts": {}}, headers=h).status_code == 403


# ───────────── e-Factura emisă ─────────────


def test_efactura_emisa_xml_tva_storno_lot_si_registru(client, db, firm):
    import io
    import zipfile

    h = auth_headers(firm["user"])
    org = f"/organizations/{firm['org'].id}"
    ef = f"{org}/efactura"
    sales = f"{org}/sales"
    r = client.post(f"{sales}/invoices", headers=h, json=dict(doc_date="2026-11-05", counterparty_id=str(firm["cli"].id),
                    lines=[dict(description="Training", amount="1000.00", vat_rate="20")]))
    assert r.status_code == 201, r.text
    did = r.json()["document_id"]
    chk = client.get(f"{ef}/sales/{did}/check", headers=h).json()
    assert chk["ok"] is False and "Factura nu este înregistrată" in chk["problems"]
    assert client.post(f"{ef}/sales/{did}/export", headers=h).status_code == 422
    assert client.post(f"{sales}/invoices/{did}/post", headers=h).status_code == 200
    chk = client.get(f"{ef}/sales/{did}/check", headers=h).json()
    assert chk["ok"] is True, chk
    m = client.post(f"{ef}/sales/{did}/export", headers=h)
    assert m.status_code == 201, m.text
    xml = client.get(f"{ef}/messages/{m.json()['id']}/xml", headers=h).text
    assert "<cbc:InvoiceTypeCode>380" in xml and 'TaxAmount currencyID="MDL">200.00' in xml and "PayableAmount>1200.00" in xml
    # regenerare cât e „draft”, apoi blocat după trimitere
    assert client.post(f"{ef}/sales/{did}/export", headers=h).status_code == 201
    # nota de stornare → cod 381
    cn = client.post(f"{sales}/invoices/{did}/credit-note", headers=h, json=dict(doc_date="2026-11-12"))
    assert cn.status_code == 201, cn.text
    cdid = cn.json()["document_id"]
    assert client.post(f"{sales}/invoices/{cdid}/post", headers=h).status_code == 200
    zr = client.post(f"{ef}/sales/export-batch", headers=h, json={"document_ids": [did, cdid]})
    assert zr.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(zr.content)).namelist()
    assert len(names) == 2
    xml2 = zipfile.ZipFile(io.BytesIO(zr.content)).read(names[0]).decode() + zipfile.ZipFile(io.BytesIO(zr.content)).read(names[1]).decode()
    assert "<cbc:InvoiceTypeCode>381" in xml2 and "BillingReference" in xml2
    out = client.get(f"{ef}/outbox", headers=h).json()
    assert len(out) == 2 and {o["status"] for o in out} == {"draft"}
    assert client.put(f"{ef}/messages/{m.json()['id']}/status", json={"status": "sent"}, headers=h).status_code == 200
    assert client.post(f"{ef}/sales/{did}/export", headers=h).status_code == 422
    assert len(client.get(f"{ef}/outbox?status_filter=sent", headers=h).json()) == 1


def test_efactura_izolare(client, db, firm):
    h = auth_headers(firm["user"])
    r = client.post(f"/organizations/{firm['org'].id}/sales/invoices", headers=h, json=dict(
        doc_date="2026-11-05", counterparty_id=str(firm["cli"].id), lines=[dict(description="x", amount="10.00")]))
    did = r.json()["document_id"]
    other = make_user(db, "alt2@exemplu.md")
    org2 = make_org(db, other, "Org2")
    h2 = auth_headers(other)
    assert client.get(f"/organizations/{org2.id}/efactura/sales/{did}/check", headers=h2).json()["ok"] is False
    assert client.post(f"/organizations/{org2.id}/efactura/sales/{did}/export", headers=h2).status_code == 422
    assert client.get(f"/organizations/{org2.id}/efactura/outbox", headers=h2).json() == []
