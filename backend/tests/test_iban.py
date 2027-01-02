"""IBAN: banca recunoscută din IBAN, contul bancar al organizației doar pe 242/243/244 (241 e Casa),
conturile beneficiarului (Ministerul Finanțelor — IBAN pe fiecare impozit) în ordinul de plată și în plata cumulată."""

from app.core import iban as ib
from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base, contract_body, new_person  # noqa: F401

MAIB = "MD06AG000000022516842595"
TREZ_IV = "MD10TRPAAA142310D00442AA"
TREZ_CAS = "MD46TRPCCC518430B01231AA"


def test_banca_din_iban():
    i = ib.info("md06 ag00 0000 0225 1684 2595")
    assert i.valid and i.iban == MAIB and i.bic == "AGRNMD2X" and "maib" in i.bank_name
    assert ib.info(TREZ_IV).is_treasury and ib.info(TREZ_IV).bic == "TREZMD2X"
    assert "control" in ib.error("MD07AG000000022516842595")  # o cifră greșită
    assert "24" in ib.error("MD06AG00000002251684259")
    assert ib.pretty(MAIB) == "MD06 AG00 0000 0225 1684 2595"


def test_contul_organizatiei_doar_242_243(api, db):  # noqa: F811
    from sqlalchemy import select

    from app.catalogs.models import Account
    from tests.conftest import make_accounts

    client, h, org, *_ = api
    make_accounts(db, org, "241", "243")
    db.commit()
    acc = {a.code: str(a.id) for a in db.scalars(select(Account).where(Account.organization_id == org.id))}
    url = f"{base(org)}/bank-accounts"
    r = client.get(f"{base(org)}/iban/{MAIB}", headers=h).json()
    assert r["valid"] and r["bic"] == "AGRNMD2X"
    assert client.post(url, json={"iban": MAIB, "account_id": acc["241"]}, headers=h).status_code == 422  # Casa
    assert client.post(url, json={"iban": MAIB, "account_id": acc["243"]}, headers=h).status_code == 422  # MDL pe 243
    bad = client.post(url, json={"iban": "MD07AG000000022516842595", "account_id": acc["242"]}, headers=h)
    assert bad.status_code == 422 and "control" in bad.text
    ok = client.post(url, json={"iban": "md06 ag00 0000 0225 1684 2595", "account_id": acc["242"]}, headers=h)
    assert ok.status_code == 201, ok.text
    assert ok.json()["iban"] == MAIB and "maib" in ok.json()["bank_name"]
    assert client.post(url, json={"iban": MAIB, "account_id": acc["242"]}, headers=h).status_code == 409


def mf(client, h, org):
    """Ministerul Finanțelor cu două IBAN-uri: impozitul pe venit și CNAS."""
    cp = client.post(f"{base(org)}/l2/counterparties/quick", json={"name": "Ministerul Finanțelor — Trezoreria", "idno": "1005600000010"},
                     headers=h).json()  # fmt: skip
    url = f"{base(org)}/l2/counterparties/{cp['id']}/bank-accounts"
    a = client.post(url, json={"iban": TREZ_IV, "purpose": "Impozit pe venit", "tax_kind": "income_tax"}, headers=h)
    b = client.post(url, json={"iban": TREZ_CAS, "purpose": "Contribuții CNAS", "tax_kind": "cnas"}, headers=h)
    assert a.status_code == 201 and b.status_code == 201, a.text + b.text
    assert a.json()["is_main"] and not b.json()["is_main"]  # primul cont devine principal
    assert a.json()["bank_name"].startswith("Ministerul Finanțelor") and a.json()["bank_code"] == "TREZMD2X"
    bad = client.post(url, json={"iban": "MD11TRPAAA142310D00442AA"}, headers=h)
    assert bad.status_code == 422
    return cp["id"], a.json()["id"], b.json()["id"]


def test_ordin_de_plata_contul_beneficiarului(api):  # noqa: F811
    client, h, org, grants, _lines, bank = api
    cp, iv, cas = mf(client, h, org)
    url = f"{base(org)}/payment-orders"
    body = {"doc_number": "1", "doc_date": "2026-12-05", "amount": "100", "bank_account_id": str(bank.id), "counterparty_id": cp,
            "purpose": "Plata", "lines": [{"grant_id": str(grants["own"].id), "amount": "100"}]}  # fmt: skip
    r = client.post(url, json=body, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["beneficiary_iban"] == TREZ_IV and r.json()["counterparty_bank_account_id"] == iv  # cel principal
    r = client.put(f"{url}/{r.json()['document_id']}", json={**body, "counterparty_bank_account_id": cas}, headers=h)
    assert r.status_code == 200 and r.json()["beneficiary_iban"] == TREZ_CAS
    # un IBAN nou scris în ordin se salvează la beneficiar
    new = "MD24AG000225100013104168"
    r = client.post(url, json={**body, "doc_number": "2", "beneficiary_iban": new}, headers=h)
    assert r.status_code == 201 and r.json()["beneficiary_iban"] == new
    card = client.get(f"{base(org)}/l2/counterparties/{cp}", headers=h).json()
    assert new in [b["iban"] for b in card["bank_accounts"]]
    assert client.post(url, json={**body, "doc_number": "3", "beneficiary_iban": "MD25AG000225100013104168"}, headers=h).status_code == 422
    # contul altei contrapartide
    other = client.post(f"{base(org)}/l2/counterparties/quick", json={"name": "Alt SRL"}, headers=h).json()
    assert client.post(url, json={**body, "doc_number": "4", "counterparty_id": other["id"], "counterparty_bank_account_id": cas},
                       headers=h).status_code == 422  # fmt: skip


def test_plata_cumulata_ia_iban_ul_dupa_impozit(api):  # noqa: F811
    client, h, org, grants, lines, bank = api
    cp, iv, _cas = mf(client, h, org)
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    url = f"{base(org)}/payroll/2026/11/grouped-payments"
    gp = {"bank_account_id": str(bank.id), "doc_date": "2026-12-03", "counterparty_id": cp}
    r = client.post(url, json={**gp, "tax_kind": "cnas", "doc_number": "10"}, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["beneficiary_iban"] == TREZ_CAS and r.json()["beneficiary_name"].startswith("Ministerul")
    r = client.post(url, json={**gp, "tax_kind": "income_tax", "doc_number": "11"}, headers=h)
    assert r.json()["beneficiary_iban"] == TREZ_IV
    po = client.get(f"{base(org)}/payment-orders/{r.json()['document_id']}", headers=h).json()
    assert po["counterparty_id"] == cp and po["counterparty_bank_account_id"] == iv
    # CNAM: beneficiarul nu are IBAN pentru CNAM — nu se ia IBAN-ul altui impozit
    r = client.post(url, json={**gp, "tax_kind": "cnam", "doc_number": "12"}, headers=h)
    assert r.status_code == 201 and r.json()["beneficiary_iban"] is None


def test_plata_cumulata_creata_fara_beneficiar_primeste_iban(api):  # noqa: F811
    """Ordinul cumulat creat fără IBAN (ca în ecranul utilizatorului): beneficiarul și IBAN-ul se pun în ordin;
    suma și rândurile pe persoane rămân din calculul salariului."""
    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org)
    client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h)
    client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h)
    r = client.post(f"{base(org)}/payroll/2026/11/grouped-payments", headers=h,
                    json={"tax_kind": "income_tax", "bank_account_id": str(bank.id), "doc_date": "2026-12-03", "doc_number": "202"})  # fmt: skip
    doc_id = r.json()["document_id"]
    po = client.get(f"{base(org)}/payment-orders/{doc_id}", headers=h).json()
    assert po["beneficiary_iban"] is None
    cp, _iv, cas = mf(client, h, org)
    put = {**po, "counterparty_id": cp, "amount": "1", "purpose": "alt text", "bank_account_id": str(bank.id)}
    r = client.put(f"{base(org)}/payment-orders/{doc_id}", json=put, headers=h)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["beneficiary_iban"] == TREZ_IV and got["beneficiary_name"].startswith("Ministerul")
    assert got["amount"] == po["amount"] and got["purpose"] == po["purpose"]  # restul nu se schimbă
    r = client.put(f"{base(org)}/payment-orders/{doc_id}", json={**put, "version": got["version"], "counterparty_bank_account_id": cas}, headers=h)
    assert r.json()["beneficiary_iban"] == TREZ_CAS
    assert client.post(f"{base(org)}/payment-orders/{doc_id}/post", headers=h).status_code == 200
    r = client.put(f"{base(org)}/payment-orders/{doc_id}", json={**put, "version": r.json()["version"]}, headers=h)
    assert r.status_code == 409  # înregistrat
