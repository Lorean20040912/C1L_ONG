"""Ordinul de plată cu tipul operațiunii (ca în 1C), numărul automat, jurnalul băncii și recunoașterea
operațiunii din destinația extrasului (comisioane, Trezorerie, salarii, carduri)."""

from datetime import date
from decimal import Decimal

from app.bank.classify import guess_operation
from app.bank.models import BankAccount
from app.catalogs.models import Counterparty
from app.posting.models import AccountingPolicy
from tests.conftest import auth_headers, make_accounts, make_org, make_user


def test_recunoasterea_operatiunii_din_extras():
    cases = [
        ("outgoing", "Com.Plati PJ trez.Internet-Banking", "BC MAIB", "bank_fee"),
        ("outgoing", "Comision pachet ONG Activ", "", "bank_fee"),
        ("outgoing", "Retinerea comisionului-operatiunile acceptare carduri", "BC MAIB", "bank_fee"),
        ("outgoing", "/P/587.90/M//1099000000011/AO EXEMPLU// Prime de asigu rare obligatorie de asistenta medic ala",
         "MF - Trezoreria de Stat", "social"),
        ("outgoing", "/P/713.32/M//1099000000011/AO EXEMPLU// Impozit pe ven itul retinut din salariu", "MF", "budget"),
        ("outgoing", "/P/1567.74/M//1099000000011/ /Contributii d e asigurari sociale de stat", "MF", "social"),
        ("outgoing", "Plata pentru servicii conform factura 102", "SRL Furnizor", "supplier"),
        ("outgoing", "Transfer salariu noiembrie", "", "salary"),
        ("incoming", "Transfer pentru operatiuni de accep tare a cardurilor", "SRL Client", "pos_card"),
        ("incoming", "Achitare factura 15", "SRL Client", "customer"),
        ("incoming", "Transa 2 conform contractului de grant", "Fundatia X", "customer"),
    ]
    for direction, purpose, name, expected in cases:
        assert guess_operation(direction, purpose, name) == expected, purpose
    assert guess_operation("incoming", "Transa 2", "Fundatia X", has_grant=True) == "tranche"


def test_ordin_cu_operatiune_numar_automat_si_jurnal(client, db):
    user = make_user(db, "banca@exemplu.md")
    org = make_org(db, user, "SRL Exemplu")
    acc = make_accounts(db, org, "221", "242", "521", "531", "533", "534", "713")
    db.add(AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1)))
    bank = BankAccount(organization_id=org.id, iban_enc="MD00AG0000000225", currency="MDL", account_id=acc["242"].id)
    maib = Counterparty(organization_id=org.id, name="BC Exemplu Bank SA", idno="1099000000028")
    db.add_all([bank, maib])
    db.flush()
    h = auth_headers(user)
    base = f"/organizations/{org.id}/payment-orders"

    ops = client.get(f"{base}/operations", headers=h).json()
    fee = next(o for o in ops["outgoing"] if o["code"] == "bank_fee")
    assert fee["default_account"] == "713.5" and fee["explicit"] == "D"
    assert {o["code"] for o in ops["incoming"]} >= {"customer", "pos_card", "interest", "other"}

    assert client.get(f"{base}/next-number", headers=h).json()["doc_number"] == "1"
    common = {"doc_date": "2026-12-05", "bank_account_id": str(bank.id)}
    r = client.post(base, headers=h, json={**common, "direction": "outgoing", "operation": "bank_fee", "amount": "111.00",
                                           "counterparty_id": str(maib.id), "purpose": "Comision pachet"})  # fmt: skip
    assert r.status_code == 201, r.text
    fee_doc = r.json()
    assert fee_doc["doc_number"] == "1" and fee_doc["operation"] == "bank_fee"
    preview = client.post(f"{base}/{fee_doc['document_id']}/preview", headers=h).json()
    assert [(p["debit_account"], p["credit_account"]) for p in preview] == [("713", "242")]
    assert any(a.startswith("Cont bancar:") for a in preview[0]["credit_analytics"])
    assert client.post(f"{base}/{fee_doc['document_id']}/post", headers=h).status_code == 200

    r = client.post(base, headers=h, json={**common, "direction": "outgoing", "operation": "budget", "amount": "500.00",
                                           "purpose": "Impozit pe venit"})  # fmt: skip
    tax = r.json()
    assert tax["doc_number"] == "2"
    assert [(p["debit_account"], p["credit_account"]) for p in
            client.post(f"{base}/{tax['document_id']}/preview", headers=h).json()] == [("534", "242")]
    r = client.post(base, headers=h, json={**common, "direction": "incoming", "operation": "customer", "amount": "2000.00",
                                           "counterparty_id": str(maib.id)})  # fmt: skip
    receipt = r.json()
    assert client.post(f"{base}/{receipt['document_id']}/post", headers=h).status_code == 200
    # tipul operațiunii trebuie să se potrivească cu direcția
    bad = client.post(base, headers=h, json={**common, "direction": "incoming", "operation": "bank_fee", "amount": "1"})
    assert bad.status_code == 422

    j = client.get(f"{base}/journal", headers=h, params={"bank_account_id": str(bank.id), "date_from": "2026-12-01",
                                                         "date_to": "2026-12-31"}).json()  # fmt: skip
    by_nr = {row["doc_number"]: row for row in j["rows"]}
    assert (by_nr["1"]["debit_account"], by_nr["1"]["credit_account"], by_nr["1"]["operation_label"]) == ("713", "242", "Comision bancar")
    assert by_nr["2"]["is_posted"] is False and by_nr["2"]["debit_account"] == "534"
    assert Decimal(j["opening"]) == 0 and Decimal(j["receipts"]) == Decimal("2000.00") and Decimal(j["payments"]) == Decimal("111.00")
    assert Decimal(j["closing"]) == Decimal("1889.00")
    only_out = client.get(f"{base}/journal", headers=h, params={"direction": "outgoing", "q": "comision"}).json()
    assert [row["doc_number"] for row in only_out["rows"]] == ["1"]
