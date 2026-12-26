"""Modelul ONG (NKO, instrucțiunea 1C): distribuirea cheltuielilor, închiderea 537, datoria de finanțare,
linia salariilor, registrele proiectelor (de casă / angajamente) și fișa pe proiecte — cu exemple numerice."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.bank.models import ExchangeRate
from app.catalogs.models import Account
from app.core.enums import DocumentType
from app.documents.models import Document
from app.grants.models import BudgetLine, CostItem, Donor, Grant, GrantDonor
from app.nko import service
from app.nko.models import BudgetLineRate, PayrollBudgetLine
from app.posting.engine import LineInput, PostingError, post_document
from app.posting.models import AccountingPolicy, EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user

D = date(2026, 4, 10)
CHART = ("234.4", "234.4.1", "242", "425", "521", "537", "616", "716", "824.2")


@pytest.fixture
def ong(db):
    user = make_user(db, "nko@test.md")
    org = make_org(db, user, "AO NKO")
    acc = make_accounts(db, org, *CHART)
    db.add(AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1), settings={}))
    item = CostItem(organization_id=org.id, name="Chirie")
    other_item = CostItem(organization_id=org.id, name="Transport")
    db.add_all([item, other_item])
    db.flush()

    def grant(code, currency="MDL", closed=False):
        g = Grant(
            organization_id=org.id, code=code, title=code, funding_type="grant", currency=currency,
            total_amount=Decimal(100000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
            account_id=acc["425"].id, is_closed=closed,
        )  # fmt: skip
        db.add(g)
        db.flush()
        return g

    a, b, c = grant("A", "EUR"), grant("B"), grant("C", closed=True)
    lines = {
        "A1": BudgetLine(grant_id=a.id, code="A1", name="Chirie A", planned_amount=Decimal(9000), cost_item_id=item.id),
        "A2": BudgetLine(grant_id=a.id, code="A2", name="Transport A", planned_amount=Decimal(9000), cost_item_id=other_item.id),
        "B1": BudgetLine(grant_id=b.id, code="B1", name="Chirie B", planned_amount=Decimal(9000), cost_item_id=item.id),
        "C1": BudgetLine(grant_id=c.id, code="C1", name="Chirie C", planned_amount=Decimal(9000), cost_item_id=item.id),
    }
    db.add_all(lines.values())
    db.flush()
    return user, org, acc, (a, b, c), lines, (item, other_item)


def post(db, org, user, number, lines, doc_date=D):
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number=number, doc_date=doc_date)
    db.add(doc)
    db.flush()
    post_document(db, organization_id=org.id, document_id=doc.id, lines=lines, user_id=user.id)
    return doc


def receipt(db, org, user, acc, grant, amount, n="R"):
    return post(db, org, user, f"{n}-{grant.code}", [
        LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["425"].id, amount=Decimal(amount), grant_id=grant.id)
    ])  # fmt: skip


def spend(db, org, user, acc, grant, line, amount, n="C"):
    """Cheltuiala din grant: Dt 716 — Kt 521 și, în aceeași sumă, Dt 537 — Kt 616."""
    amount = Decimal(amount)
    return post(db, org, user, f"{n}-{line.code}", [
        LineInput(debit_account_id=acc["716"].id, credit_account_id=acc["521"].id, amount=amount, grant_id=grant.id, budget_line_id=line.id),
        LineInput(debit_account_id=acc["537"].id, credit_account_id=acc["616"].id, amount=amount, grant_id=grant.id),
    ])  # fmt: skip


def common_cost(db, org, user, acc, item, amount):
    return post(db, org, user, "CH", [
        LineInput(debit_account_id=acc["824.2"].id, credit_account_id=acc["521"].id, amount=Decimal(amount), cost_item_id=item.id)
    ])  # fmt: skip


def codes(db, document_id):
    names = dict(db.execute(select(Account.id, Account.code)).all())
    rows = db.scalars(select(EntryLine).where(EntryLine.document_id == document_id).order_by(EntryLine.line_no))
    return [(names[e.debit_account_id], names[e.credit_account_id], e.amount) for e in rows]


# ───────────── distribuirea cheltuielilor pe proiecte ─────────────


def test_distribuire_proportional_cu_cheltuielile_directe_pe_articol(db, ong):
    user, org, acc, (a, b, c), bl, (item, _) = ong
    common_cost(db, org, user, acc, item, "1000")
    spend(db, org, user, acc, a, bl["A1"], "600")
    spend(db, org, user, acc, b, bl["B1"], "400")
    spend(db, org, user, acc, c, bl["C1"], "9999")  # proiect închis: exclus
    h = service.distribute(db, org.id, 2026, 4, item.id, "direct_expenses_item", user.id)
    assert h.amount == Decimal("1000.00")
    assert codes(db, h.document_id) == [
        ("716", "824.2", Decimal("600.00")), ("537", "616", Decimal("600.00")),
        ("716", "824.2", Decimal("400.00")), ("537", "616", Decimal("400.00")),
    ]  # fmt: skip
    assert service.distribution_pool(db, org.id, date(2026, 4, 30), item.id, None) == 0
    # linia bugetară poartă Dt 716; Dt 537 / Kt 616 nu repetă linia
    d716 = db.scalars(select(EntryLine).where(EntryLine.document_id == h.document_id, EntryLine.budget_line_id.is_not(None))).all()
    assert {e.budget_line_id for e in d716} == {bl["A1"].id, bl["B1"].id}


def test_distribuire_egal_intre_proiectele_cu_incasari(db, ong):
    user, org, acc, (a, b, c), bl, (item, _) = ong
    common_cost(db, org, user, acc, item, "1000")
    receipt(db, org, user, acc, a, "3000")
    receipt(db, org, user, acc, b, "1000")
    plan = service.distribution_plan(db, org.id, 2026, 4, item.id, "equal_receipts_month")
    assert [(r.line.code, r.base, r.amount) for r in plan.rows] == [
        ("A1", Decimal("3000.00"), Decimal("750.00")), ("B1", Decimal("1000.00"), Decimal("250.00")),
    ]  # fmt: skip
    # nu există încasări în luna următoare, dar cumulat da
    assert service.distribution_plan(db, org.id, 2026, 5, item.id, "equal_receipts_month").errors
    cumulative = service.distribution_plan(db, org.id, 2026, 5, item.id, "equal_receipts_cumulative")
    assert [r.amount for r in cumulative.rows] == [Decimal("750.00"), Decimal("250.00")]


def test_distribuire_cheltuieli_directe_fara_articol_si_refacere(db, ong):
    user, org, acc, (a, b, _), bl, (item, other) = ong
    common_cost(db, org, user, acc, item, "900")
    spend(db, org, user, acc, a, bl["A2"], "200")  # pe alt articol: contează la metoda „fără articol”
    spend(db, org, user, acc, b, bl["B1"], "100")
    h = service.distribute(db, org.id, 2026, 4, item.id, "direct_expenses", user.id)
    # A (200) are o singură linie cu articolul Chirie (A1) → 600, B (100) → 300
    assert [r.amount for r in service.distribution_plan(db, org.id, 2026, 4, item.id, "direct_expenses", None, h.document_id).rows] == [
        Decimal("600.00"), Decimal("300.00")
    ]  # fmt: skip
    again = service.distribute(db, org.id, 2026, 4, item.id, "direct_expenses", user.id)  # refacerea nu dublează
    assert again.amount == Decimal("900.00")
    assert service.distribution_pool(db, org.id, date(2026, 4, 30), item.id, None) == 0


def test_distribuire_erori(db, ong):
    user, org, acc, _, _, (item, _) = ong
    with pytest.raises(PostingError):
        service.distribute(db, org.id, 2026, 4, item.id, "direct_expenses", user.id)  # nimic acumulat pe 824.2
    common_cost(db, org, user, acc, item, "100")
    with pytest.raises(PostingError, match="baza de calcul"):
        service.distribute(db, org.id, 2026, 4, item.id, "direct_expenses_item", user.id)
    with pytest.raises(PostingError, match="depășește"):
        service.distribute(db, org.id, 2026, 4, item.id, "direct_expenses_item", user.id, Decimal("500"))


# ───────────── închiderea contului 537 ─────────────


def test_inchiderea_537_in_limita_soldului_proiectului_si_curs_linie(db, ong):
    user, org, acc, (a, b, _), bl, _ = ong
    receipt(db, org, user, acc, a, "5000")
    spend(db, org, user, acc, a, bl["A1"], "600")
    db.add(BudgetLineRate(organization_id=org.id, budget_line_id=bl["A1"].id, valid_from=date(2026, 1, 1), rate=Decimal("19.5")))
    db.flush()
    plan = service.closing_plan(db, org.id, 2026, 4)
    assert [(r.line.code, r.amount, r.currency, r.currency_amount) for r in plan.rows] == [("A1", Decimal("600.00"), "EUR", Decimal("30.77"))]
    h = service.close_537(db, org.id, 2026, 4, user.id)
    assert codes(db, h.document_id) == [("425", "537", Decimal("600.00"))]
    line = db.scalar(select(EntryLine).where(EntryLine.document_id == h.document_id))
    assert (line.currency, line.currency_amount) == ("EUR", Decimal("30.77"))
    # rularea repetată înlocuiește documentul; soldul 537 al proiectului e acum zero
    again = service.close_537(db, org.id, 2026, 4, user.id)
    assert again.total == Decimal("600.00")
    assert not service.closing_plan(db, org.id, 2026, 5).rows


def test_inchiderea_537_se_limiteaza_la_soldul_creditor_al_proiectului(db, ong):
    user, org, acc, (a, b, _), bl, _ = ong
    receipt(db, org, user, acc, b, "200")
    spend(db, org, user, acc, b, bl["B1"], "600")
    plan = service.closing_plan(db, org.id, 2026, 4)
    assert [r.amount for r in plan.rows] == [Decimal("200.00")]  # nu depășește Kt 425 al proiectului
    service.close_537(db, org.id, 2026, 4, user.id)
    with pytest.raises(PostingError):  # nu mai e sold creditor de închis
        service.close_537(db, org.id, 2026, 5, user.id)


# ───────────── datoria de finanțare ─────────────


def test_calcul_surse_tinta_in_valuta_cu_donori(db, ong):
    user, org, acc, (a, *_), _, _ = ong
    a.accrue_funding_debt = True
    a.total_amount = Decimal(10000)
    d1, d2 = Donor(organization_id=org.id, name="Donor 1"), Donor(organization_id=org.id, name="Donor 2")
    db.add_all([d1, d2, ExchangeRate(organization_id=org.id, currency="EUR", rate_date=D, rate=Decimal("19.5"))])
    db.flush()
    db.add_all([GrantDonor(grant_id=a.id, donor_id=d1.id, share_percent=Decimal(60)), GrantDonor(grant_id=a.id, donor_id=d2.id, amount=Decimal(4000))])
    db.flush()
    rows = service.accrual_fill(db, org.id, a, D)
    assert [(r.currency_amount, r.amount) for r in rows] == [(Decimal("6000.00"), Decimal("117000.00")), (Decimal("4000.00"), Decimal("78000.00"))]
    header = service.create_accrual(db, org.id, a.id, D, user.id)
    assert codes(db, header.document_id) == [("234.4.1", "425", Decimal("117000.00")), ("234.4.1", "425", Decimal("78000.00"))]
    assert service.debt_balance(db, org.id, a.id, D) == Decimal("195000.00")
    # încasarea țintă stinge datoria: Dt 242 — Kt 234.4.1
    post(db, org, user, "INC", [LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["234.4.1"].id, amount=Decimal("117000"), grant_id=a.id)])
    assert service.debt_balance(db, org.id, a.id, D) == Decimal("78000.00")
    service.cancel_accrual(db, org.id, header.id, user.id)


def test_calcul_surse_tinta_cere_flagul_si_contul(db, ong):
    user, org, acc, (a, b, _), _, _ = ong
    with pytest.raises(PostingError, match="datorie de finanțare"):
        service.create_accrual(db, org.id, b.id, D, user.id)
    b.accrue_funding_debt = True
    h = service.create_accrual(db, org.id, b.id, D, user.id)  # MDL: Dt 234.4 — Kt 425, fără donori = total proiect
    assert codes(db, h.document_id) == [("234.4", "425", Decimal("100000.00"))]


# ───────────── linia bugetară a salariilor ─────────────


def test_prioritatea_liniei_bugetare_a_salariilor(db, ong):
    user, org, acc, (a, b, _), bl, _ = ong
    from app.catalogs.models import Department

    dep = Department(organization_id=org.id, name="Proiecte")
    db.add(dep)
    db.flush()
    person = uuid.uuid4()
    kw = dict(income_code="SAL", person_id=person, department_id=dep.id)

    def put(scope, key, line, frm=date(2026, 1, 1)):
        db.add(PayrollBudgetLine(organization_id=org.id, scope=scope, ref_key=key, budget_line_id=bl[line].id, valid_from=frm))
        db.flush()

    assert service.resolve_payroll_line(db, org.id, D, **kw) is None
    put("department_line", str(dep.id), "A1")
    assert service.resolve_payroll_line(db, org.id, D, **kw) == bl["A1"].id
    put("organization", "", "A2")
    assert service.resolve_payroll_line(db, org.id, D, **kw) == bl["A2"].id  # organizația bate subdiviziunea–linie
    put("department", str(dep.id), "B1")
    assert service.resolve_payroll_line(db, org.id, D, **kw) == bl["B1"].id
    put("person", str(person), "A1")
    assert service.resolve_payroll_line(db, org.id, D, **kw) == bl["A1"].id
    put("income_type", "SAL", "C1")
    assert service.resolve_payroll_line(db, org.id, D, **kw) == bl["C1"].id
    # istoric: o dată mai nouă schimbă linia doar de la ea încolo
    put("income_type", "SAL", "B1", date(2026, 6, 1))
    assert service.resolve_payroll_line(db, org.id, D, **kw) == bl["C1"].id
    assert service.resolve_payroll_line(db, org.id, date(2026, 7, 1), **kw) == bl["B1"].id


# ───────────── registre și fișa pe proiecte ─────────────


def test_fisa_pe_proiecte_angajamente_si_de_casa(client, db, ong):
    user, org, acc, (a, b, _), bl, _ = ong
    receipt(db, org, user, acc, b, "1000")
    spend(db, org, user, acc, b, bl["B1"], "300")
    pay = post(db, org, user, "PL", [LineInput(debit_account_id=acc["521"].id, credit_account_id=acc["242"].id, amount=Decimal("120"))])
    from app.core.enums import PaymentDirection
    from app.documents.models import PaymentOrder

    pay.total_amount = Decimal("120")
    db.add(PaymentOrder(document_id=pay.id, direction=PaymentDirection.outgoing))
    db.flush()
    h = auth_headers(user)
    base = f"/organizations/{org.id}/nko"
    r = client.get(f"{base}/reports/project-statement", params={"start": "2026-04-01", "end": "2026-04-30"}, headers=h)
    assert r.status_code == 200 and r.json()["method"] == "accrual"
    row = r.json()["rows"][0]
    assert (row["grant_code"], Decimal(row["receipts"]), Decimal(row["expenses"]), Decimal(row["balance"])) == ("B", 1000, 300, 700)
    # plata marcată „pe proiect” intră în registrul de casă
    ok = client.put(f"{base}/payments/{pay.id}/project", json={"grant_id": str(b.id), "budget_line_id": str(bl["B1"].id)}, headers=h)
    assert ok.status_code == 200
    cash = client.get(f"{base}/reports/project-statement", params={"start": "2026-04-01", "end": "2026-04-30", "method": "cash"}, headers=h).json()
    assert Decimal(cash["rows"][0]["expenses"]) == 120 and Decimal(cash["rows"][0]["balance"]) == 880
    # pe linii bugetare: doar cheltuieli, cu planul și restul
    lines = client.get(f"{base}/reports/project-statement", params={"start": "2026-04-01", "end": "2026-04-30", "group_by": "budget_line"}, headers=h).json()["rows"]
    assert [(r["budget_line"], Decimal(r["expenses"]), Decimal(r["remaining"])) for r in lines] == [("B1 Chirie B", 300, 8700)]
    # varianta salvată: alege coloanele
    v = client.put(f"{base}/report-variants", json={"report": "project-statement", "name": "Doar sold", "columns": ["balance"]}, headers=h)
    assert v.status_code == 200
    only = client.get(f"{base}/reports/project-statement", params={"start": "2026-04-01", "end": "2026-04-30", "variant_id": v.json()["id"]}, headers=h).json()["rows"][0]
    assert "receipts" not in only and Decimal(only["balance"]) == 700
    assert client.put(f"{base}/report-variants", json={"report": "project-statement", "name": "x", "columns": ["zzz"]}, headers=h).status_code == 422


def test_metoda_de_consum_din_politica_si_cursul_liniei(db, ong):
    user, org, acc, (a, *_), bl, _ = ong
    assert service.expense_method(db, org.id, D) == "accrual"
    db.scalar(select(AccountingPolicy)).settings = {"nko_expense_method": "cash"}
    db.flush()
    assert service.expense_method(db, org.id, D) == "cash"
    db.add_all([
        BudgetLineRate(organization_id=org.id, budget_line_id=bl["A1"].id, valid_from=date(2026, 1, 1), rate=Decimal("19")),
        BudgetLineRate(organization_id=org.id, budget_line_id=bl["A1"].id, valid_from=date(2026, 4, 1), rate=Decimal("20")),
    ])  # fmt: skip
    db.flush()
    assert service.line_rate(db, org.id, bl["A1"].id, date(2026, 3, 31)) == Decimal("19")
    assert service.line_rate(db, org.id, bl["A1"].id, D) == Decimal("20")  # istoric: valabil la data documentului
    assert service.to_project_currency(Decimal("1000"), Decimal("20")) == Decimal("50.00")


# ───────────── API: validări, izolare, flagul de datorie ─────────────


def test_api_validari_izolare_si_flag_blocat(client, db, ong):
    user, org, acc, (a, b, c), bl, (item, _) = ong
    h = auth_headers(user)
    base = f"/organizations/{org.id}/nko"
    # politica: metoda de consum se validează
    bad = client.post(f"/organizations/{org.id}/accounting-policies", json={"valid_from": "2026-06-01", "settings": {"nko_expense_method": "x"}}, headers=h)
    assert bad.status_code == 422
    # flagul „datorie de finanțare” se schimbă doar fără documente
    body = dict(code="B", title="B", currency="MDL", total_amount="100000", start_date="2026-01-01", end_date="2026-12-31", account_id=str(acc["425"].id), accrue_funding_debt=True)
    assert client.put(f"/organizations/{org.id}/grants/{b.id}", json=body, headers=h).status_code == 200
    receipt(db, org, user, acc, b, "10")
    body["accrue_funding_debt"] = False
    assert client.put(f"/organizations/{org.id}/grants/{b.id}", json=body, headers=h).status_code == 409
    # tipul de intrare al liniei (5-CON)
    line = dict(code="B1", name="Chirie B", planned_amount="9000", income_kind="cash", cost_item_id=str(item.id))
    assert client.put(f"/organizations/{org.id}/budget-lines/{bl['B1'].id}", json=line, headers=h).json()["income_kind"] == "cash"
    # curs istoric al liniei
    assert client.put(f"{base}/budget-lines/{bl['B1'].id}/rates", json={"valid_from": "2026-01-01", "rate": "19.2"}, headers=h).status_code == 200
    # altă organizație nu vede și nu atinge nimic
    other = make_user(db, "alt@test.md")
    org2 = make_org(db, other, "AO Alta")
    h2 = auth_headers(other)
    assert client.get(f"/organizations/{org2.id}/nko/budget-lines/{bl['B1'].id}/rates", headers=h2).status_code == 404
    assert client.post(f"/organizations/{org2.id}/nko/cost-distributions", json={"year": 2026, "month": 4, "cost_item_id": str(item.id), "method": "direct_expenses"}, headers=h2).status_code == 404
    assert client.post(f"/organizations/{org2.id}/nko/funding-accruals", json={"grant_id": str(b.id), "doc_date": "2026-04-10"}, headers=h2).status_code == 404
    # distribuirea și închiderea prin API
    common_cost(db, org, user, acc, item, "500")
    spend(db, org, user, acc, b, bl["B1"], "50")
    r = client.post(f"{base}/cost-distributions", json={"year": 2026, "month": 4, "cost_item_id": str(item.id), "method": "direct_expenses_item"}, headers=h)
    assert r.status_code == 201, r.text
    assert Decimal(r.json()["rows"][0]["amount"]) == 500
    closing = client.post(f"{base}/closing-537/2026/4", headers=h)
    assert closing.status_code == 201 and Decimal(closing.json()["total"]) == 10  # limitat la soldul creditor 425 (10)
    assert client.delete(f"{base}/closing-537/{closing.json()['id']}", headers=h).status_code == 204
    assert client.delete(f"{base}/cost-distributions/{r.json()['id']}", headers=h).status_code == 204
