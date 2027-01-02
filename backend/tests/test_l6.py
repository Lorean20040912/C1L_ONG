"""Lotul L6: operațiuni manuale + stornare + șabloane + certificate, TVA fiscală, casări liniare, adaos, anul."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.catalogs.models import Counterparty
from app.core.enums import AccountKind
from app.core.enums import UserRole
from app.posting.models import AccountingPolicy, AccountTurnover, EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user

CHART = ("221", "521", "523", "224", "534.4", "713", "711", "211", "213", "214", "216", "217", "218", "226",
         "331", "336", "333", "611", "711", "716", "242", "341.3")


@pytest.fixture
def ctx(db):
    user = make_user(db, "l6@test.md")
    org = make_org(db, user, "AO L6")
    acc = make_accounts(db, org, *dict.fromkeys(CHART))
    db.add(AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1)))
    cp = Counterparty(organization_id=org.id, name="Client SRL", idno="1002600000011")
    db.add(cp)
    db.flush()
    return user, org, acc, cp, auth_headers(user), f"/organizations/{org.id}"


def pairs(db, doc_id):
    from app.catalogs.models import Account

    return [(db.get(Account, e.debit_account_id).code, db.get(Account, e.credit_account_id).code, e.amount)
            for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc_id).order_by(EntryLine.line_no))]


def op(client, base, h, lines, kind="manual", day="2026-03-10", **extra):
    r = client.post(f"{base}/manual-operations", json={"kind": kind, "doc_date": day, "lines": lines, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_operatiune_manuala_storno_si_anulare(client, ctx, db):
    _, _, acc, _, h, base = ctx
    o = op(client, base, h, [{"debit": "211", "credit": "521", "amount": "100.00"}], note="intrare")
    assert pairs(db, o["document_id"]) == [("211", "521", Decimal("100.00"))]
    s = client.post(f"{base}/manual-operations/{o['id']}/storno", json={"note": "greșit"}, headers=h)
    assert s.status_code == 201, s.text
    assert pairs(db, s.json()["document_id"]) == [("521", "211", Decimal("100.00"))]
    # soldurile se anulează reciproc
    assert client.post(f"{base}/manual-operations/{o['id']}/storno", json={}, headers=h).status_code == 422
    assert client.post(f"{base}/manual-operations/{o['id']}/cancel", json={}, headers=h).status_code == 422  # are storno
    assert client.post(f"{base}/manual-operations/{s.json()['id']}/storno", json={}, headers=h).status_code == 422
    assert client.post(f"{base}/manual-operations/{s.json()['id']}/cancel", headers=h).status_code == 200
    assert client.post(f"{base}/manual-operations/{o['id']}/cancel", headers=h).status_code == 200
    kinds = [x["kind"] for x in client.get(f"{base}/manual-operations", headers=h).json()]
    assert sorted(kinds) == ["manual", "storno"]


def test_sablon_si_certificat_de_decontare(client, ctx, db):
    _, _, acc, cp, h, base = ctx
    t = client.post(f"{base}/operation-templates", headers=h, json={
        "name": "Compensare", "lines": [{"debit": "521", "credit": "221", "description": "Compensare"}]})
    assert t.status_code == 201, t.text
    assert client.post(f"{base}/operation-templates", headers=h, json={"name": "Compensare", "lines": [{"debit": "521", "credit": "221"}]}).status_code == 409
    no_amount = client.post(f"{base}/operation-templates/{t.json()['id']}/apply", json={"doc_date": "2026-03-31"}, headers=h)
    assert no_amount.status_code == 422
    ok = client.post(f"{base}/operation-templates/{t.json()['id']}/apply", json={"doc_date": "2026-03-31", "amount": "250"}, headers=h)
    assert ok.status_code == 201 and ok.json()["template_id"] == t.json()["id"]
    cert = op(client, base, h, [{"debit": "521", "credit": "221", "amount": "80", "counterparty_id": str(cp.id)}],
              kind="certificate", counterparty_id=str(cp.id), basis="Act de compensare nr. 5")
    assert cert["kind"] == "certificate" and cert["basis"].startswith("Act")
    assert client.delete(f"{base}/operation-templates/{t.json()['id']}", headers=h).status_code == 204


def test_contul_inexistent_si_izolarea(client, ctx, db):
    user, org, acc, cp, h, base = ctx
    r = client.post(f"{base}/manual-operations", headers=h, json={"doc_date": "2026-03-10", "lines": [{"debit": "999", "credit": "521", "amount": "1"}]})
    assert r.status_code == 422
    other = make_user(db, "alt@test.md")
    other_org = make_org(db, other, "Alt AO")
    assert client.get(f"/organizations/{other_org.id}/manual-operations", headers=h).status_code in (403, 404)
    aud = make_user(db, "aud@test.md")
    from app.auth.models import OrganizationMember

    db.add(OrganizationMember(organization_id=org.id, user_id=aud.id, role=UserRole.auditor))
    db.flush()
    r = client.post(f"{base}/manual-operations", headers=auth_headers(aud),
                    json={"doc_date": "2026-03-10", "lines": [{"debit": "211", "credit": "521", "amount": "1"}]})
    assert r.status_code == 403


def vat_invoice(client, url, h, **body):
    r = client.post(f"{url}/vat/invoices?post=true", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_tva_avans_si_reglementare_cu_proportie(client, ctx, db):
    _, _, acc, cp, h, base = ctx
    # avans primit 1200 cu TVA 20% → TVA 200: Dt 523 / Kt 534.4
    adv = vat_invoice(client, base, h, direction="issued", kind="advance", number="A1", issue_date="2026-03-05",
                      base="1200", vat_rate="20", counterparty_id=str(cp.id))
    assert Decimal(adv["vat_amount"]) == Decimal("200.00")
    assert pairs(db, adv["document_id"]) == [("523", "534.4", Decimal("200.00"))]
    vat_invoice(client, base, h, direction="issued", kind="regular", number="V1", issue_date="2026-03-06", base="1000", vat_rate="20")
    vat_invoice(client, base, h, direction="issued", kind="exempt", number="V2", issue_date="2026-03-07", base="1000", vat_rate="0")
    vat_invoice(client, base, h, direction="issued", kind="advance_applied", number="A1", issue_date="2026-03-08", base="1200", vat_rate="20")
    # achiziție cu folosire mixtă, TVA 100 → 50% nedeductibil (proporția 1000/2000)
    vat_invoice(client, base, h, direction="received", kind="regular", number="P1", issue_date="2026-03-09",
                base="500", vat_rate="20", common_use=True)
    p = client.get(f"{base}/vat/settlement/2026/3", headers=h).json()
    assert p["closed"] is False
    assert Decimal(p["collected"]) == Decimal("200.00")  # 200 avans + 200 livrare − 200 avans stins
    assert Decimal(p["ratio"]) == Decimal("0.5000") and Decimal(p["nondeductible"]) == Decimal("50.00")
    assert Decimal(p["payable"]) == Decimal("150.00")  # 200 − (100 − 50)
    c = client.post(f"{base}/vat/settlement/2026/3/close", headers=h)
    assert c.status_code == 200, c.text
    assert client.post(f"{base}/vat/settlement/2026/3/close", headers=h).status_code == 422
    # factură din lună închisă nu se anulează
    inv = client.get(f"{base}/vat/invoices", headers=h).json()[0]
    assert client.post(f"{base}/vat/invoices/{inv['id']}/cancel", headers=h).status_code == 422
    assert client.post(f"{base}/vat/settlement/2026/3/reopen", headers=h).status_code == 204
    assert client.get(f"{base}/vat/settlement/2026/3", headers=h).json()["closed"] is False


def test_tva_excedent_se_reporteaza(client, ctx, db):
    _, _, acc, cp, h, base = ctx
    vat_invoice(client, base, h, direction="received", kind="regular", number="P1", issue_date="2026-03-09", base="1000", vat_rate="20")
    assert client.post(f"{base}/vat/settlement/2026/3/close", headers=h).status_code == 200
    apr = client.get(f"{base}/vat/settlement/2026/4", headers=h).json()
    assert Decimal(apr["carry_in"]) == Decimal("200.00")


def writeoff(client, base, h, **body):
    r = client.post(f"{base}/writeoff-items", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_pasii_noi_ai_inchiderii_lunii(client, ctx, db):
    _, _, acc, cp, h, base = ctx
    writeoff(client, base, h, kind="omvsd", name="Scaune", cost="1000", start_date="2026-02-15", months=3,
             asset_account="214", expense_account="713")
    writeoff(client, base, h, kind="deferred", name="Asigurare", cost="1200", start_date="2026-01-10", months=12,
             asset_account="226", expense_account="713")
    p = client.post(f"{base}/month-close/2026/3/steps/omvsd_writeoff/preview", headers=h).json()
    assert Decimal(p["total"]) == Decimal("333.33")
    # prima lună: martie; ultima (mai) ia restul
    assert Decimal(client.post(f"{base}/month-close/2026/5/steps/omvsd_writeoff/preview", headers=h).json()["total"]) == Decimal("333.34")
    assert Decimal(client.post(f"{base}/month-close/2026/6/steps/omvsd_writeoff/preview", headers=h).json()["total"]) == 0
    r = client.post(f"{base}/month-close/2026/3/steps/omvsd_writeoff/run", headers=h)
    assert r.status_code == 200, r.text
    # conturile 6/7 nu se închid înaintea pașilor opționali cu rânduri
    blocked = client.post(f"{base}/month-close/2026/3/steps/account_closing/run", headers=h)
    assert blocked.status_code == 422 and "cheltuielilor anticipate" in blocked.text
    assert client.post(f"{base}/month-close/2026/3/steps/deferred_expenses/run", headers=h).status_code == 200
    assert client.post(f"{base}/month-close/2026/3/steps/omvsd_writeoff/revert", headers=h).status_code == 200


def test_adaos_comercial(client, ctx, db):
    _, _, acc, cp, h, base = ctx
    # marfă 217 cu preț de vânzare 1500 (adaos 218: 500), vândut 600 (Kt 217) → rata 500/(900+600)
    op(client, base, h, [{"debit": "217", "credit": "521", "amount": "1000"}, {"debit": "217", "credit": "218", "amount": "500"}])
    op(client, base, h, [{"debit": "221", "credit": "217", "amount": "600"}], day="2026-03-20")
    p = client.post(f"{base}/month-close/2026/3/steps/trade_markup/preview", headers=h).json()
    assert p["errors"] == [] and Decimal(p["total"]) == Decimal("200.00")
    assert (p["rows"][0]["debit_account"], p["rows"][0]["credit_account"]) == ("218", "711")


def test_inchiderea_anului(client, ctx, db):
    _, _, acc, cp, h, base = ctx
    op(client, base, h, [{"debit": "242", "credit": "611", "amount": "500"}], day="2026-06-01")
    op(client, base, h, [{"debit": "711", "credit": "242", "amount": "200"}], day="2026-06-02")
    y = client.get(f"{base}/year-close/2026", headers=h).json()
    assert y["errors"] and "nu este închis" in y["errors"][0]
    assert client.post(f"{base}/year-close/2026/run", headers=h).status_code == 422
    assert client.post(f"{base}/month-close/2026/12/depreciation/run", headers=h).status_code == 200
    for step in ("payroll", "fx_difference", "special_purpose_income"):
        r = client.post(f"{base}/month-close/2026/12/steps/{step}/run", headers=h)
        assert r.status_code == 200, r.text
    r = client.post(f"{base}/month-close/2026/12/steps/account_closing/run", headers=h)
    assert r.status_code == 200, r.text
    y = client.get(f"{base}/year-close/2026", headers=h).json()
    assert y["errors"] == [] and Decimal(y["result"]["result"]) == Decimal("300.00") and y["result"]["kind"] == "excedent"
    r = client.post(f"{base}/year-close/2026/run", headers=h)
    assert r.status_code == 200, r.text
    assert client.post(f"{base}/year-close/2026/run", headers=h).status_code == 422
    bal = db.scalar(select(AccountTurnover).where(AccountTurnover.account_id == acc["333"].id))
    assert bal.credit == Decimal("300.00")
    assert client.post(f"{base}/year-close/2026/revert", headers=h).status_code == 200


def test_sabloane_ong_standard(client, ctx):
    _, org, acc, cp, h, base = ctx
    r = client.post(f"{base}/operation-templates/load-ong", headers=h)
    assert r.status_code == 200 and len(r.json()) == 10
    assert client.post(f"{base}/operation-templates/load-ong", headers=h).json() == r.json()  # a doua oară nu dublează
    t = next(x for x in r.json() if "restituirea mijloacelor neutilizate (MDL)" in x["name"])
    assert t["lines"][0]["debit"] == "537" and t["lines"][0]["credit"] == "242"
