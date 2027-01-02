"""Finanțatori, surse finanțate în valută, fonduri fixe cu fond de imobilizări, cifre de control, pragul 12000."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.bank.models import ExchangeRate
from app.core.enums import UserRole
from app.catalogs.models import Account, Counterparty
from app.ffx.models import FfxDocument
from app.fixed_assets.models import FixedAsset
from app.posting.models import AccountingPolicy, EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user

CHART = ("121", "123", "124", "213", "242", "243", "341.2", "425", "521", "537", "211")


@pytest.fixture
def ctx(db):
    user = make_user(db, "ffx@test.md")
    org = make_org(db, user, "AO Finanțări")
    acc = make_accounts(db, org, *CHART)
    acc["243"].is_currency = True
    db.add(AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1)))
    supplier = Counterparty(organization_id=org.id, name="Xiaomi Moldova SRL", idno="1002600000009")
    db.add(supplier)
    db.flush()
    return user, org, acc, supplier, auth_headers(user), f"/organizations/{org.id}"


def rate(db, org, currency, day, value):
    db.add(ExchangeRate(organization_id=org.id, currency=currency, rate_date=day, rate=Decimal(value), source="manual"))
    db.flush()


def funder(client, base, h, code="ALDA", name="Austrian Development Agency"):
    r = client.post(f"{base}/funders", json={"code": code, "name": name}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def codes(db, doc_id):
    ids = {}
    out = []
    for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc_id).order_by(EntryLine.line_no)):
        for acc_id in (e.debit_account_id, e.credit_account_id):
            ids[acc_id] = ids.get(acc_id) or db.get(Account, acc_id).code
        out.append((ids[e.debit_account_id], ids[e.credit_account_id], e.amount))
    return out


# ───────────── nomenclator ─────────────


def test_nomenclatorul_finantatorilor(client, ctx, db):
    user, org, acc, _, h, base = ctx
    f = funder(client, base, h, "alda")
    assert f["code"] == "ALDA"
    assert client.post(f"{base}/funders", json={"code": "ALDA", "name": "Duplicat"}, headers=h).status_code == 409
    r = client.put(f"{base}/funders/{f['id']}", json={"code": "ALDA", "name": "ADA", "is_active": False}, headers=h)
    assert r.status_code == 200 and r.json()["is_active"] is False
    # finanțator dezactivat: nu primește documente
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-02",
                    "currency": "MDL", "amount": "100"}, headers=h)  # fmt: skip
    assert r.status_code == 422 and "dezactivat" in r.json()["detail"]


def test_izolarea_pe_organizatie(client, ctx, db):
    user, org, acc, _, h, base = ctx
    f = funder(client, base, h)
    other_user = make_user(db, "alt@test.md")
    other = make_org(db, other_user, "AO Alta")
    oh, obase = auth_headers(other_user), f"/organizations/{other.id}"
    assert client.get(f"{obase}/funders", headers=oh).json() == []
    assert client.put(f"{obase}/funders/{f['id']}", json={"code": "X", "name": "X"}, headers=oh).status_code == 404
    r = client.post(f"{obase}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-02",
                    "currency": "MDL", "amount": "100"}, headers=oh)  # fmt: skip
    assert r.status_code == 422 and "nu aparține" in r.json()["detail"]
    assert client.get(f"{obase}/ffx/documents", headers=oh).json() == []


def test_rolul_de_auditor_nu_inregistreaza(client, ctx, db):
    user, org, acc, _, h, base = ctx
    from app.auth.models import OrganizationMember

    viewer = make_user(db, "audit@test.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=viewer.id, role=UserRole.auditor))
    db.flush()
    r = client.post(f"{base}/funders", json={"code": "ERIX", "name": "ERIX"}, headers=auth_headers(viewer))
    assert r.status_code == 403
    assert client.get(f"{base}/ffx/control-figures", headers=auth_headers(viewer)).status_code == 200


# ───────────── 1. surse finanțate ─────────────


def test_intrare_in_cont_valutar_si_in_lei(client, ctx, db):
    user, org, acc, _, h, base = ctx
    f = funder(client, base, h)
    rate(db, org, "EUR", date(2026, 3, 2), "19.8000")
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-02",
                    "currency": "EUR", "amount": "1000"}, headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["amount"] == "19800.00" and body["rate"] == "19.8000"
    assert [(e["debit_account"], e["credit_account"], e["amount"], e["currency_amount"]) for e in body["entries"]] == [
        ("243", "537", "19800.00", "1000.00")
    ]
    # proiect finanțat în MDL: Dt 242 — Kt 537
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-03",
                    "currency": "MDL", "amount": "5000"}, headers=h)  # fmt: skip
    assert r.status_code == 201
    assert [(e["debit_account"], e["credit_account"]) for e in r.json()["entries"]] == [("242", "537")]
    # lipsă curs și lipsă cont → mesaje clare; cursul se poate introduce în document
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-08-20",
                    "currency": "USD", "amount": "100"}, headers=h)  # fmt: skip
    assert r.status_code == 422 and "curs" in r.json()["detail"].lower()
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-08-20",
                    "currency": "USD", "amount": "100", "rate": "17.5000"}, headers=h)  # fmt: skip
    assert r.status_code == 201 and r.json()["amount"] == "1750.00"
    # sursa pe termen lung: 425
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-03",
                    "currency": "MDL", "amount": "10", "source_account": "425"}, headers=h)  # fmt: skip
    assert r.json()["entries"][0]["credit_account"] == "425"
    # aceeași încasare de la același finanțator (±3 zile, aceeași sumă) → avertisment de dublură; „force” o înregistrează
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-04",
                    "currency": "MDL", "amount": "5000"}, headers=h)  # fmt: skip
    assert r.status_code == 422 and "deja înregistrată" in r.json()["detail"]
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-04",
                    "currency": "MDL", "amount": "5000", "force": True}, headers=h)  # fmt: skip
    assert r.status_code == 201
    # în valută: aceeași sumă în EUR altă zi (alt curs) tot se recunoaște ca dublură
    rate(db, org, "EUR", date(2026, 3, 4), "19.9000")
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": f["id"], "doc_date": "2026-03-04",
                    "currency": "EUR", "amount": "1000", "rate": "19.9000"}, headers=h)  # fmt: skip
    assert r.status_code == 422 and "1000 EUR" in r.json()["detail"]


def test_vanzare_valuta_pierdere_si_castig_pe_finantator(client, ctx, db):
    user, org, acc, _, h, base = ctx
    alda, erix = funder(client, base, h), funder(client, base, h, "ERIX", "ERIX Foundation")
    rate(db, org, "EUR", date(2026, 3, 2), "19.8000")
    for fid in (alda["id"], erix["id"]):
        assert client.post(f"{base}/ffx/funding-receipts", json={"funder_id": fid, "doc_date": "2026-03-02",
                           "currency": "EUR", "amount": "1000"}, headers=h).status_code == 201  # fmt: skip

    # pierdere: 400 EUR valorează în contabilitate 7920; în bancă se primesc 7700 → Dt 537 — Kt 243 220
    r = client.post(f"{base}/ffx/currency-sales", json={"funder_id": alda["id"], "doc_date": "2026-03-10",
                    "currency": "EUR", "currency_amount": "400", "received_amount": "7700"}, headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    assert r.json()["book_amount"] == "7920.00"
    ents = [(e["debit_account"], e["credit_account"], e["amount"]) for e in r.json()["entries"]]
    assert ents == [("242", "243", "7700.00"), ("537", "243", "220.00")]
    assert sum(Decimal(a) for d, c, a in ents if c == "243") == Decimal("7920.00")

    # câștig pe celălalt finanțator: 400 EUR → 8000 lei: Dt 242 — Kt 243 7920 și Dt 242 — Kt 537 80
    r = client.post(f"{base}/ffx/currency-sales", json={"funder_id": erix["id"], "doc_date": "2026-03-10",
                    "currency": "EUR", "currency_amount": "400", "received_amount": "8000"}, headers=h)  # fmt: skip
    ents = [(e["debit_account"], e["credit_account"], e["amount"]) for e in r.json()["entries"]]
    assert ents == [("242", "243", "7920.00"), ("242", "537", "80.00")]

    # soldul valutar al fiecărui finanțator e separat; nu se poate vinde mai mult decât are
    r = client.post(f"{base}/ffx/currency-sales", json={"funder_id": alda["id"], "doc_date": "2026-03-11",
                    "currency": "EUR", "currency_amount": "700", "received_amount": "13000"}, headers=h)  # fmt: skip
    assert r.status_code == 422 and "insuficient" in r.json()["detail"]

    # 537 pe finanțator: ALDA 19800 − 220, ERIX 19800 + 80
    cf = client.get(f"{base}/ffx/control-figures", headers=h).json()
    src = {x["code"]: Decimal(x["source_balance"]) for x in cf["funders"]}
    assert src == {"ALDA": Decimal("19580.00"), "ERIX": Decimal("19880.00")}
    hold = {x["code"]: x["currency_holdings"] for x in cf["funders"]}
    assert hold["ALDA"] == [{"currency": "EUR", "currency_balance": "600.00", "mdl_balance": "11880.00"}]


def test_reevaluarea_lunara_pe_finantator(client, ctx, db):
    user, org, acc, _, h, base = ctx
    alda = funder(client, base, h)
    rate(db, org, "EUR", date(2026, 3, 2), "19.8000")
    client.post(f"{base}/ffx/funding-receipts", json={"funder_id": alda["id"], "doc_date": "2026-03-02",
                "currency": "EUR", "amount": "1000"}, headers=h)  # fmt: skip
    # fără curs la sfârșitul lunii (ultimul e mai vechi de 5 zile)
    assert client.get(f"{base}/ffx/revaluations/plan?year=2026&month=3", headers=h).json()["errors"]
    assert client.post(f"{base}/ffx/revaluations", json={"year": 2026, "month": 3}, headers=h).status_code == 422
    # 1000 EUR × 20,0000 = 20000 → +200 (Dt 243 — Kt 537)
    rate(db, org, "EUR", date(2026, 3, 31), "20.0000")
    plan = client.get(f"{base}/ffx/revaluations/plan?year=2026&month=3", headers=h).json()
    assert plan["rows"][0]["difference"] == "200.00" and plan["rows"][0]["debit_account"] == "243"
    r = client.post(f"{base}/ffx/revaluations", json={"year": 2026, "month": 3}, headers=h)
    assert r.status_code == 201, r.text
    assert [(e["debit_account"], e["credit_account"], e["amount"]) for e in r.json()["entries"]] == [("243", "537", "200.00")]
    assert client.post(f"{base}/ffx/revaluations", json={"year": 2026, "month": 3}, headers=h).status_code == 409
    # luna următoare: 19,5000 → 1000 × 19,5 = 19500 → −500 (Dt 537 — Kt 243)
    rate(db, org, "EUR", date(2026, 4, 30), "19.5000")
    r = client.post(f"{base}/ffx/revaluations", json={"year": 2026, "month": 4}, headers=h)
    assert [(e["debit_account"], e["credit_account"], e["amount"]) for e in r.json()["entries"]] == [("537", "243", "500.00")]
    # după anulare se poate reface
    first = client.get(f"{base}/ffx/documents?kind=revaluation", headers=h).json()
    march = next(d for d in first if d["period_month"] == 3)
    assert client.post(f"{base}/ffx/documents/{march['id']}/cancel", headers=h).json()["status"] == "cancelled"
    assert client.post(f"{base}/ffx/revaluations", json={"year": 2026, "month": 3}, headers=h).status_code == 201


# ───────────── 2. fonduri fixe ─────────────


def phone_invoice(client, ctx, amount="20499.00", account="121.3", db=None):
    user, org, acc, supplier, h, base = ctx
    if "121.3" not in acc:
        sub = Account(organization_id=org.id, code="121.3", name="121.3", parent_id=acc["121"].id,
                      account_kind=acc["121"].account_kind)  # fmt: skip
        db.add(sub)
        db.flush()
        acc["121.3"] = sub
    r = client.post(f"{base}/invoices", json={"doc_number": "XM-2026-77", "doc_date": "2026-03-04",
                    "counterparty_id": str(supplier.id),
                    "lines": [{"description": "Telefon XIAOMI 14 Ultra", "amount": amount, "line_kind": "fixed_asset",
                               "account_id": str(acc["121.3"].id), "put_into_use": False}]}, headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    doc_id = r.json()["document_id"]
    r = client.post(f"{base}/invoices/{doc_id}/post", headers=h)
    assert r.status_code == 200, r.text
    return doc_id


def test_ciclul_complet_telefon_20499(client, ctx, db):
    user, org, acc, supplier, h, base = ctx
    alda = funder(client, base, h)
    phone_invoice(client, ctx, db=db)
    asset = db.scalar(select(FixedAsset).where(FixedAsset.organization_id == org.id))
    db.refresh(asset)
    assert asset.initial_cost == Decimal("20499.00") and asset.status == "suspended"
    assert db.get(Account, asset.account_id).code == "121.3"

    # actul cere norma de amortizare și finanțatorul
    body = {"fixed_asset_id": str(asset.id), "act_date": "2026-03-05", "funder_id": alda["id"]}
    r = client.post(f"{base}/ffx/commissioning-acts", json=body, headers=h)
    assert r.status_code == 422 and "norma" in r.json()["detail"]

    # norma se stabilește în fișa mijlocului fix
    r = client.patch(f"{base}/fixed-assets/{asset.id}", json={"depreciation_rate": "20"}, headers=h)
    assert r.status_code == 200 and Decimal(r.json()["depreciation_rate"]) == 20

    r = client.post(f"{base}/ffx/commissioning-acts", json=body, headers=h)
    assert r.status_code == 201, r.text
    act = r.json()
    assert [(e["debit_account"], e["credit_account"], e["amount"]) for e in act["entries"]] == [
        ("123.5", "121.3", "20499.00"),  # actul de dare în exploatare
        ("537", "341.2", "20499.00"),  # concomitent: formarea fondului de imobilizări
    ]
    assert act["kind"] == "commissioning_act" and act["doc_number"].startswith("AE-")
    db.refresh(asset)
    assert asset.status == "in_use" and asset.fund_managed and asset.depreciation_start == date(2026, 4, 1)
    assert db.get(Account, asset.account_id).code == "123.5"
    assert client.post(f"{base}/ffx/commissioning-acts", json=body, headers=h).status_code == 422  # a doua oară

    # cifra de control: 123 − 124 = 341 (20499 = 20499)
    cf = client.get(f"{base}/ffx/control-figures?as_of=2026-03-31", headers=h).json()
    main = cf["checks"][0]
    assert main["code"] == "book_value_equals_fund" and main["ok"]
    assert Decimal(main["left"]) == Decimal(main["right"]) == Decimal("20499.00")
    assert cf["ok"] and cf["assets"][0]["fund"] == "20499.00"
    inv = next(c for c in cf["checks"] if c["code"] == "invest_equals_not_in_use")
    assert inv["ok"] and Decimal(inv["left"]) == 0  # 121.3 s-a golit

    # amortizare lunară: 20499 × 20% / 12 = 341,65 (Dt 341 — Kt 124)
    plan = client.get(f"{base}/ffx/amortizations/plan?year=2026&month=4", headers=h).json()
    assert plan["rows"][0]["amount"] == "341.65" and plan["total"] == "341.65"
    assert client.get(f"{base}/ffx/amortizations/plan?year=2026&month=3", headers=h).json()["rows"] == []
    r = client.post(f"{base}/ffx/amortizations", json={"year": 2026, "month": 4}, headers=h)
    assert r.status_code == 201, r.text
    assert [(e["debit_account"], e["credit_account"], e["amount"]) for e in r.json()["entries"]] == [
        ("341.2", "124", "341.65")
    ]
    assert client.post(f"{base}/ffx/amortizations", json={"year": 2026, "month": 4}, headers=h).status_code == 409
    client.post(f"{base}/ffx/amortizations", json={"year": 2026, "month": 5}, headers=h)

    cf = client.get(f"{base}/ffx/control-figures?as_of=2026-05-31", headers=h).json()
    main = cf["checks"][0]
    assert main["ok"] and Decimal(main["left"]) == Decimal("19815.70") == Decimal(main["right"])  # 20499 − 683,30
    assert cf["assets"][0]["accumulated"] == "683.30" and cf["assets"][0]["book_value"] == "19815.70"
    # amortizarea lunară din închiderea lunii nu mai ia și aceste fișe (nu se dublează)
    from app.month_close.depreciation import plan as month_close_plan

    assert month_close_plan(db, org.id, 2026, 6).rows == []

    # fișa arată amortizarea acumulată
    listed = client.get(f"{base}/fixed-assets", headers=h).json()
    assert listed[0]["accumulated"] == "683.30" and listed[0]["fund_managed"] is True


def test_amortizare_pana_la_epuizare_si_casare(client, ctx, db):
    user, org, acc, supplier, h, base = ctx
    alda = funder(client, base, h)
    phone_invoice(client, ctx, amount="12000.01", db=db)
    asset = db.scalar(select(FixedAsset).where(FixedAsset.organization_id == org.id))
    client.patch(f"{base}/fixed-assets/{asset.id}", json={"depreciation_rate": "50"}, headers=h)
    assert client.post(f"{base}/ffx/commissioning-acts", json={"fixed_asset_id": str(asset.id), "act_date": "2026-03-05",
                       "funder_id": alda["id"]}, headers=h).status_code == 201  # fmt: skip
    # norma 50% → 24 luni; ultima lună ia restul
    for month in range(4, 12):
        assert client.post(f"{base}/ffx/amortizations", json={"year": 2026, "month": month}, headers=h).status_code == 201
    monthly = (Decimal("12000.01") * 50 / 1200).quantize(Decimal("0.01"))  # 500,00
    cf = client.get(f"{base}/ffx/control-figures?as_of=2026-12-31", headers=h).json()
    assert cf["assets"][0]["accumulated"] == str(monthly * 8) + "" or Decimal(cf["assets"][0]["accumulated"]) == monthly * 8
    assert cf["checks"][0]["ok"]

    # casarea cu fond: derecunoaște obiectul, regularizează 341; nu cere cont de cheltuieli
    r = client.post(f"{base}/fixed-assets/{asset.id}/writeoff", json={"writeoff_date": "2026-11-30", "reason": "Defect"}, headers=h)
    assert r.status_code == 201, r.text
    doc = db.get(FixedAsset, asset.id)
    assert doc.status == "written_off"
    ents = codes(db, r.json()["document_id"])
    assert ents == [("124", "123.5", Decimal("4000.00")), ("341.2", "123.5", Decimal("8000.01"))]
    cf = client.get(f"{base}/ffx/control-figures?as_of=2026-12-31", headers=h).json()
    assert cf["checks"][0]["ok"] and Decimal(cf["checks"][0]["left"]) == 0 and Decimal(cf["checks"][0]["right"]) == 0


def test_anularea_actului(client, ctx, db):
    user, org, acc, supplier, h, base = ctx
    alda = funder(client, base, h)
    phone_invoice(client, ctx, db=db)
    asset = db.scalar(select(FixedAsset).where(FixedAsset.organization_id == org.id))
    client.patch(f"{base}/fixed-assets/{asset.id}", json={"depreciation_rate": "20"}, headers=h)
    act = client.post(f"{base}/ffx/commissioning-acts", json={"fixed_asset_id": str(asset.id), "act_date": "2026-03-05",
                      "funder_id": alda["id"]}, headers=h).json()  # fmt: skip
    am = client.post(f"{base}/ffx/amortizations", json={"year": 2026, "month": 4}, headers=h).json()
    # cu amortizare calculată, actul nu se poate anula
    r = client.post(f"{base}/ffx/documents/{act['id']}/cancel", headers=h)
    assert r.status_code == 422 and "amortizarea" in r.json()["detail"]
    assert client.post(f"{base}/ffx/documents/{am['id']}/cancel", headers=h).status_code == 200
    r = client.post(f"{base}/ffx/documents/{act['id']}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    db.expire_all()
    asset = db.get(FixedAsset, asset.id)
    assert asset.status == "suspended" and not asset.fund_managed and db.get(Account, asset.account_id).code == "121.3"
    assert client.post(f"{base}/ffx/documents/{act['id']}/cancel", headers=h).status_code == 409
    # bilanțul revine: 121.3 plin, 123 / 341 goale
    cf = client.get(f"{base}/ffx/control-figures", headers=h).json()
    assert cf["checks"][0]["ok"] and Decimal(cf["checks"][0]["left"]) == 0
    assert [c for c in cf["checks"] if c["code"] == "invest_equals_not_in_use"][0]["ok"]


def test_formarea_separata_a_fondului(client, ctx, db):
    user, org, acc, supplier, h, base = ctx
    alda = funder(client, base, h)
    phone_invoice(client, ctx, db=db)
    asset = db.scalar(select(FixedAsset).where(FixedAsset.organization_id == org.id))
    client.patch(f"{base}/fixed-assets/{asset.id}", json={"depreciation_rate": "20"}, headers=h)
    client.post(f"{base}/ffx/commissioning-acts", json={"fixed_asset_id": str(asset.id), "act_date": "2026-03-05",
                "funder_id": alda["id"]}, headers=h)  # fmt: skip
    # fondul e deja format în întregime
    r = client.post(f"{base}/ffx/fund-formations", json={"fixed_asset_id": str(asset.id), "doc_date": "2026-03-06",
                    "funder_id": alda["id"]}, headers=h)  # fmt: skip
    assert r.status_code == 422 and "deja" in r.json()["detail"]
    # se reduce fondul (anulare act nu e posibilă la parțial): simulăm lipsa prin formare parțială pe un obiect nou
    second = Account(organization_id=org.id, code="123.9", name="x", account_kind=acc["123"].account_kind)
    db.add(second)
    db.flush()
    a2 = FixedAsset(organization_id=org.id, inventory_no="MF-X", name="Laptop", initial_cost=Decimal("15000"),
                    account_id=second.id, depreciation_account_id=acc["124"].id, depreciation_rate=Decimal(20),
                    status="in_use", fund_managed=True, depreciation_start=date(2026, 4, 1))  # fmt: skip
    db.add(a2)
    db.flush()
    r = client.post(f"{base}/ffx/fund-formations", json={"fixed_asset_id": str(a2.id), "doc_date": "2026-03-06",
                    "funder_id": alda["id"], "amount": "9000"}, headers=h)  # fmt: skip
    assert r.status_code == 201 and r.json()["entries"][0]["debit_account"] == "537"
    r = client.post(f"{base}/ffx/fund-formations", json={"fixed_asset_id": str(a2.id), "doc_date": "2026-03-06",
                    "funder_id": alda["id"], "amount": "7000"}, headers=h)  # fmt: skip
    assert r.status_code == 422 and "6000" in r.json()["detail"]
    r = client.post(f"{base}/ffx/fund-formations", json={"fixed_asset_id": str(a2.id), "doc_date": "2026-03-06",
                    "funder_id": alda["id"]}, headers=h)  # fmt: skip
    assert r.status_code == 201 and r.json()["amount"] == "6000.00"


# ───────────── 3. pragul mijlocului fix ─────────────


def invoice_213(client, ctx, amount, number="F-213"):
    user, org, acc, supplier, h, base = ctx
    r = client.post(f"{base}/invoices", json={"doc_number": number, "doc_date": "2026-03-04",
                    "counterparty_id": str(supplier.id),
                    "lines": [{"description": "Telefon XIAOMI 14 Ultra", "amount": amount, "line_kind": "low_value_item",
                               "account_id": str(acc["213"].id), "put_into_use": False}]}, headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    return r.json()["document_id"]


def test_pragul_213_avertisment_si_trecere_la_mijloace_fixe(client, ctx, db):
    user, org, acc, supplier, h, base = ctx
    doc_id = invoice_213(client, ctx, "20499.00")
    w = client.get(f"{base}/invoices/{doc_id}/threshold-check", headers=h).json()
    assert len(w) == 1 and w[0]["account"] == "213" and w[0]["threshold"] == "12000"
    assert "art. 261" in w[0]["message"] and "fondului de imobilizări" in w[0]["proposal"]
    # avertismentul nu blochează înregistrarea
    r = client.post(f"{base}/invoices/{doc_id}/post", json={}, headers=h)
    assert r.status_code == 200 and len(r.json()["threshold_warnings"]) == 1
    # sub prag: fără avertisment (11999 ≤ 12000; exact 12000 nu depășește)
    for i, ok in enumerate(("11999.99", "12000.00")):
        doc = invoice_213(client, ctx, ok, f"F-{i}")
        assert client.get(f"{base}/invoices/{doc}/threshold-check", headers=h).json() == []
    # propunerea: rândul trece la mijloace fixe (121.3); înregistrarea trebuie anulată întâi
    inv = client.get(f"{base}/invoices/{doc_id}", headers=h).json()
    line_id = inv["lines"][0]["id"]
    assert client.post(f"{base}/invoices/{doc_id}/lines/{line_id}/to-fixed-asset", headers=h).status_code == 409
    client.post(f"{base}/invoices/{doc_id}/unpost", headers=h)
    r = client.post(f"{base}/invoices/{doc_id}/lines/{line_id}/to-fixed-asset", headers=h)
    assert r.status_code == 200 and r.json()["line_kind"] == "fixed_asset"
    assert client.get(f"{base}/invoices/{doc_id}/threshold-check", headers=h).json() == []
    r = client.post(f"{base}/invoices/{doc_id}/post", headers=h)
    assert r.status_code == 200 and r.json()["threshold_warnings"] == []
    assert db.scalar(select(FixedAsset).where(FixedAsset.organization_id == org.id)).initial_cost == Decimal("20499.00")


def test_pragul_se_schimba_in_setari(client, ctx, db):
    user, org, acc, supplier, h, base = ctx
    doc_id = invoice_213(client, ctx, "20499.00")
    r = client.post(f"{base}/accounting-policies", json={"valid_from": "2026-02-01", "settings": {"fa_threshold": "25000"}}, headers=h)
    assert r.status_code == 201, r.text
    assert client.get(f"{base}/invoices/{doc_id}/threshold-check", headers=h).json() == []
    assert client.get(f"{base}/ffx/settings?on_date=2026-03-04", headers=h).json()["fa_threshold"] == "25000"
    bad = client.post(f"{base}/accounting-policies", json={"valid_from": "2026-03-01", "settings": {"fa_threshold": "-1"}}, headers=h)
    assert bad.status_code == 422
    bad = client.post(f"{base}/accounting-policies", json={"valid_from": "2026-03-01", "settings": {"acc_fa_fund": "abc"}}, headers=h)
    assert bad.status_code == 422


def test_conturile_se_schimba_in_setari(client, ctx, db):
    """Formulele citesc conturile din Setări: sursa 537 poate fi înlocuită, fondul ține contul ales."""
    user, org, acc, supplier, h, base = ctx
    make_accounts(db, org, "341.3", "535")
    r = client.post(f"{base}/accounting-policies", json={"valid_from": "2026-02-01",
                    "settings": {"acc_source": "535", "acc_fa_fund": "341.3"}}, headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    alda = funder(client, base, h)
    r = client.post(f"{base}/ffx/funding-receipts", json={"funder_id": alda["id"], "doc_date": "2026-03-02",
                    "currency": "MDL", "amount": "100"}, headers=h)  # fmt: skip
    assert [(e["debit_account"], e["credit_account"]) for e in r.json()["entries"]] == [("242", "535")]
    assert "341.3" in client.get(f"{base}/ffx/control-figures", headers=h).json()["checks"][0]["label"]


def test_documentele_lotului_in_lista(client, ctx, db):
    user, org, acc, supplier, h, base = ctx
    alda = funder(client, base, h)
    client.post(f"{base}/ffx/funding-receipts", json={"funder_id": alda["id"], "doc_date": "2026-03-02",
                "currency": "MDL", "amount": "100"}, headers=h)  # fmt: skip
    listed = client.get(f"{base}/ffx/documents?kind=funding_receipt", headers=h).json()
    assert len(listed) == 1 and listed[0]["kind_label"] == "Intrare de finanțare" and listed[0]["funder_code"] == "ALDA"
    one = client.get(f"{base}/ffx/documents/{listed[0]['id']}", headers=h).json()
    assert one["entries"][0]["debit_account"] == "242"
    assert db.scalar(select(FfxDocument).where(FfxDocument.organization_id == org.id)).status == "posted"


def test_intrarea_nu_dubleaza_transa_recunoscuta(client, ctx, db):
    """Tranșa recunoscută (Dt 234.4 — Kt 537): o „Intrare de finanțare” pe aceeași sumă ar credita 537 a doua oară."""
    from app.grants.models import Grant, GrantTranche

    user, org, acc, _, h, base = ctx
    f = funder(client, base, h)
    g = Grant(organization_id=org.id, code="T1", title="Proiect test", funding_type="grant", currency="MDL",
              total_amount=Decimal(10000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    db.add(g)
    db.flush()
    db.add(GrantTranche(grant_id=g.id, number=1, amount=Decimal(7770), currency="MDL", status="recognized"))
    db.flush()
    body = {"funder_id": f["id"], "doc_date": "2026-05-02", "currency": "MDL", "amount": "7770", "grant_id": str(g.id)}
    r = client.post(f"{base}/ffx/funding-receipts", json=body, headers=h)
    assert r.status_code == 422 and "recunoscută" in r.json()["detail"]
    assert client.post(f"{base}/ffx/funding-receipts", json={**body, "force": True}, headers=h).status_code == 201
