"""Decembrie: partea finanțării pe termen lung (425) de recunoscut în următoarele 12 luni trece în 537 (date fictive)."""

from datetime import date
from decimal import Decimal

from app.core.enums import DocumentType
from app.documents.models import Document
from app.grants.models import Grant
from app.month_close.steps import long_term_current_plan
from app.posting.engine import LineInput, post_document
from tests.conftest import make_accounts, make_org, make_user


def test_partea_curenta_a_finantarii_pe_termen_lung(db):
    user = make_user(db, "an425@exemplu.md")
    org = make_org(db, user, "AO Termen lung")
    acc = make_accounts(db, org, "234", "425", "537")
    short = Grant(organization_id=org.id, code="T-1", title="Se termină în 8 luni", funding_type="grant", currency="MDL",
                  total_amount=Decimal(1000), start_date=date(2026, 3, 1), end_date=date(2027, 8, 31))  # fmt: skip
    long = Grant(organization_id=org.id, code="T-2", title="Încă 24 de luni", funding_type="grant", currency="MDL",
                 total_amount=Decimal(2400), start_date=date(2026, 1, 1), end_date=date(2028, 12, 31))  # fmt: skip
    db.add_all([short, long])
    db.flush()
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number="C-1", doc_date=date(2026, 3, 1), currency="MDL")
    db.add(doc)
    db.flush()
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=None, lines=[
        LineInput(debit_account_id=acc["234"].id, credit_account_id=acc["425"].id, amount=Decimal(1000), grant_id=short.id),
        LineInput(debit_account_id=acc["234"].id, credit_account_id=acc["425"].id, amount=Decimal(2400), grant_id=long.id)])  # fmt: skip
    assert long_term_current_plan(db, org.id, 2026, 11).lines == []  # doar în decembrie
    plan = long_term_current_plan(db, org.id, 2026, 12)
    assert [(r.label.split(":")[0], r.amount) for r in plan.rows] == [("T-1", Decimal(1000)), ("T-2", Decimal("1200.00"))]
    assert {(g.rule.debit_account, g.rule.credit_account) for g in plan.lines} == {("425", "537")}


def test_pasul_din_inchiderea_lui_decembrie_inregistreaza_partea_curenta(db):
    from app.catalogs.models import Account
    from app.month_close.service import run_step
    from app.posting.models import EntryLine

    user = make_user(db, "an425b@exemplu.md")
    org = make_org(db, user, "AO Termen lung 2")
    acc = make_accounts(db, org, "234", "425", "537", "537.3")
    g = Grant(organization_id=org.id, code="T-3", title="Proiect", funding_type="grant", currency="MDL",
              total_amount=Decimal(500), start_date=date(2026, 1, 1), end_date=date(2027, 6, 30))  # fmt: skip
    db.add(g)
    db.flush()
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number="C-2", doc_date=date(2026, 2, 1), currency="MDL")
    db.add(doc)
    db.flush()
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=None, lines=[
        LineInput(debit_account_id=acc["234"].id, credit_account_id=acc["425"].id, amount=Decimal(500), grant_id=g.id)])  # fmt: skip
    for _ in range(2):  # a doua rulare reface același document
        run_step(db, org.id, 2026, 12, "long_term_current", user.id)
    lines = db.query(EntryLine).join(Account, Account.id == EntryLine.credit_account_id).filter(
        EntryLine.organization_id == org.id, Account.code == "537.3").all()  # fmt: skip
    assert [(x.amount, x.debit_account_id) for x in lines] == [(Decimal(500), acc["425"].id)]
