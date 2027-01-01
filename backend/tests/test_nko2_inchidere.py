"""Pașii ONG ai „Închiderii lunii” (nk2): distribuire 824.2, reevaluare 243 / 425.x pe finanțator, închidere 537,
cifre de control 616 = 716 și 123 − 124 = 341 — cu cifre."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.bank.models import ExchangeRate
from app.catalogs.models import Account
from app.ffx import service as ffx
from app.ffx.models import Funder
from app.month_close import service as mc
from app.nko.models import BudgetLineRate
from app.posting.engine import PostingError
from app.posting.models import AccountingPolicy, EntryLine
from tests.conftest import make_accounts, make_org, make_user
from tests.test_nko import common_cost, ong, receipt, spend  # noqa: F401  (fixture `ong`)


def test_pasii_ong_distribuire_inchidere_537_si_control(db, ong):  # noqa: F811
    user, org, acc, (a, b, _), bl, (item, _) = ong
    db.add(BudgetLineRate(organization_id=org.id, budget_line_id=bl["A1"].id, valid_from=date(2026, 1, 1), rate=Decimal("20")))
    db.flush()
    receipt(db, org, user, acc, a, "5000")
    receipt(db, org, user, acc, b, "5000")
    common_cost(db, org, user, acc, item, "1000")
    spend(db, org, user, acc, a, bl["A1"], "600")
    spend(db, org, user, acc, b, bl["B1"], "400")

    # 1. distribuirea: A 600 / B 400 (cheltuieli directe) din 1000 aflate în 824.2
    prev = mc.preview_step(db, org.id, 2026, 4, "nko_distribution")
    assert sorted(r.amount for r in prev.rows) == [Decimal("400.00"), Decimal("600.00")]
    mc.run_step(db, org.id, 2026, 4, "nko_distribution", user.id)
    # repetarea nu dublează
    mc.run_step(db, org.id, 2026, 4, "nko_distribution", user.id)
    assert sorted(r.amount for r in mc.preview_step(db, org.id, 2026, 4, "nko_distribution").rows) == [Decimal(400), Decimal(600)]
    # 716 = 616 = 400 + 600 + 1000 = 2000
    ctrl = mc.preview_step(db, org.id, 2026, 4, "nko_checks")
    assert not ctrl.errors and ctrl.rows[0].amount == Decimal("2000.00")

    # 2. închiderea 537: A 1200 (600 direct + 600 distribuit), B 800
    plan = mc.preview_step(db, org.id, 2026, 4, "nko_closing_537")
    assert sorted((r.label, r.amount) for r in plan.rows) == [("A / A1", Decimal("1200.00")), ("B / B1", Decimal("800.00"))]
    mc.run_step(db, org.id, 2026, 4, "nko_closing_537", user.id)
    run = mc.get_run(db, org.id, 2026, 4)
    done = {s["step"]: s for s in run.steps}
    assert done["nko_closing_537"]["status"] == "done" and done["nko_closing_537"]["total"] == "2000.00"
    # 537 s-a închis: Dt 425 — Kt 537 → soldul Dt 537 al proiectelor = 0 (537 era Dt 2000, acum 0)
    acc537 = acc["537"].id
    d = db.scalar(select(func.sum(EntryLine.amount)).where(EntryLine.debit_account_id == acc537))
    k = db.scalar(select(func.sum(EntryLine.amount)).where(EntryLine.credit_account_id == acc537))
    assert d - k == 0

    # anularea în ordine inversă restabilește soldul și permite refacerea
    mc.revert_step(db, org.id, 2026, 4, "nko_closing_537", user.id)
    assert sorted(r.amount for r in mc.preview_step(db, org.id, 2026, 4, "nko_closing_537").rows) == [Decimal(800), Decimal(1200)]
    mc.revert_step(db, org.id, 2026, 4, "nko_distribution", user.id)
    assert sorted(r.amount for r in mc.preview_step(db, org.id, 2026, 4, "nko_distribution").rows) == [Decimal(400), Decimal(600)]


def test_cifra_de_control_616_716_semnaleaza_diferenta(db, ong):  # noqa: F811
    user, org, acc, (a, b, _), bl, _ = ong
    from app.posting.engine import LineInput
    from tests.test_nko import post

    post(db, org, user, "X", [LineInput(debit_account_id=acc["716"].id, credit_account_id=acc["521"].id, amount=Decimal(100), grant_id=a.id, budget_line_id=bl["A1"].id)])
    r = mc.preview_step(db, org.id, 2026, 4, "nko_checks")
    assert r.errors and "616 = 716" in r.errors[0] and "diferență -100" in r.errors[0]


def test_cifra_de_control_616_716_scade_stornarile(db, ong):  # noqa: F811
    """O cheltuială stornată (Kt 716) și venitul ei stornat (Dt 616) nu strică cifra de control."""
    user, org, acc, (a, _b, _), bl, _ = ong
    from app.posting.engine import LineInput
    from tests.test_nko import post

    line = dict(grant_id=a.id, budget_line_id=bl["A1"].id)
    post(db, org, user, "C", [LineInput(debit_account_id=acc["716"].id, credit_account_id=acc["521"].id, amount=Decimal(100), **line)])
    post(db, org, user, "S", [LineInput(debit_account_id=acc["521"].id, credit_account_id=acc["716"].id, amount=Decimal(40), **line)])
    mc.run_step(db, org.id, 2026, 4, "special_purpose_income", user.id)
    r = mc.preview_step(db, org.id, 2026, 4, "nko_checks")
    assert not r.errors and r.rows[0].amount == Decimal("60.00")


def test_reevaluarea_243_si_425_pe_finantator(db):
    user = make_user(db, "nk2@test.md")
    org = make_org(db, user, "AO NK2")
    acc = make_accounts(db, org, "242", "243", "425", "537")
    acc["243"].is_currency = True
    db.add(AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1)))
    f = Funder(organization_id=org.id, code="ALDA", name="ADA")
    db.add(f)
    for day, value in ((date(2026, 3, 2), "19.8000"), (date(2026, 3, 31), "20.0000")):
        db.add(ExchangeRate(organization_id=org.id, currency="EUR", rate_date=day, rate=Decimal(value), source="manual"))
    db.flush()
    # 1000 EUR × 19,80 pe sursă pe termen lung: Dt 243 — Kt 425 19800
    ffx.create_funding_receipt(db, org.id, user.id, funder_id=f.id, doc_date=date(2026, 3, 2), currency="EUR",
                               amount=Decimal(1000), source_account="425")  # fmt: skip
    prev = mc.preview_step(db, org.id, 2026, 3, "nko_reval")
    assert [(r.debit_account, r.credit_account, r.amount) for r in prev.rows] == [
        ("243", "537", Decimal("200.00")), ("537", "425", Decimal("200.00"))
    ]  # fmt: skip
    mc.run_step(db, org.id, 2026, 3, "nko_reval", user.id)
    bal = {}
    for e in db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id)):
        for side, sign in ((e.debit_account_id, 1), (e.credit_account_id, -1)):
            code = db.get(Account, side).code
            bal[code] = bal.get(code, Decimal(0)) + sign * e.amount
    # 243 = 20000, 425 = −20000, 537 = 0 (diferențele se compensează pe finanțator)
    assert bal["243"] == Decimal("20000.00") and bal["425"] == Decimal("-20000.00") and bal["537"] == 0
    # al doilea rulaj nu dublează (soldurile corespund cursului)
    assert mc.preview_step(db, org.id, 2026, 3, "nko_reval").rows[0].amount == Decimal("200.00")  # exclude propriul doc
    mc.run_step(db, org.id, 2026, 3, "nko_reval", user.id)
    mc.revert_step(db, org.id, 2026, 3, "nko_reval", user.id)
    assert mc.preview_step(db, org.id, 2026, 3, "nko_reval").rows[0].amount == Decimal("200.00")
    # pasul generic nu mai reevaluează 243 / 425 când există finanțatori
    r = mc.preview_step(db, org.id, 2026, 3, "fx_difference")
    assert not r.lines and not r.errors


def test_lista_platilor_pe_proiect(client, db, ong):  # noqa: F811
    from app.core.enums import PaymentDirection
    from app.documents.models import PaymentOrder
    from app.posting.engine import LineInput
    from tests.conftest import auth_headers
    from tests.test_nko import post

    user, org, acc, (a, b, _), bl, _ = ong
    pay = post(db, org, user, "PL1", [LineInput(debit_account_id=acc["521"].id, credit_account_id=acc["242"].id, amount=Decimal("120"))])
    pay.total_amount = Decimal("120")
    db.add(PaymentOrder(document_id=pay.id, direction=PaymentDirection.outgoing, beneficiary_name="Chirie SRL"))
    db.flush()
    h, base = auth_headers(user), f"/organizations/{org.id}/nko"
    rows = client.get(f"{base}/payments", params={"marked": "false"}, headers=h).json()
    assert [(r["doc_number"], r["amount"], r["grant_id"]) for r in rows] == [("PL1", "120.00", None)]
    assert client.get(f"{base}/payments", params={"marked": "true"}, headers=h).json() == []
    client.put(f"{base}/payments/{pay.id}/project", json={"grant_id": str(b.id), "budget_line_id": str(bl["B1"].id)}, headers=h)
    rows = client.get(f"{base}/payments", params={"marked": "true"}, headers=h).json()
    assert rows[0]["grant_id"] == str(b.id) and rows[0]["budget_line_id"] == str(bl["B1"].id)
