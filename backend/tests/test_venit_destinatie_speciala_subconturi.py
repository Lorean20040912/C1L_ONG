"""Recunoașterea venitului 616 pe proiect: tot grupul contului (716 / 716.1, 616 / 616.1), net (date fictive)."""

from datetime import date
from decimal import Decimal

from app.core.enums import DocumentType
from app.documents.models import Document
from app.grants.models import Grant
from app.month_close.steps import income_plan
from app.posting.engine import LineInput, post_document
from tests.conftest import make_accounts, make_org, make_user


def test_venitul_deja_recunoscut_pe_subcont_nu_se_mai_recunoaste(db):
    user = make_user(db, "v616@exemplu.md")
    org = make_org(db, user, "AO Venit")
    acc = make_accounts(db, org, "531", "537", "537.3", "616", "616.1", "716", "716.1")
    g = Grant(organization_id=org.id, code="V-1", title="Proiect", funding_type="grant", currency="MDL",
              total_amount=Decimal(1000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    db.add(g)
    db.flush()
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number="S-1", doc_date=date(2026, 5, 31), currency="MDL")
    db.add(doc)
    db.flush()
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=None, lines=[
        # salariul pe 716 cu venitul lui pe 616.1 (recunoscut de pasul salariilor)
        LineInput(debit_account_id=acc["716"].id, credit_account_id=acc["531"].id, amount=Decimal(300), grant_id=g.id),
        LineInput(debit_account_id=acc["537.3"].id, credit_account_id=acc["616.1"].id, amount=Decimal(300), grant_id=g.id),
        # o cheltuială pe 716.1 fără venit și o mutare a ei (Kt 716.1) de 40
        LineInput(debit_account_id=acc["716.1"].id, credit_account_id=acc["531"].id, amount=Decimal(100), grant_id=g.id),
        LineInput(debit_account_id=acc["531"].id, credit_account_id=acc["716.1"].id, amount=Decimal(40), grant_id=g.id)])  # fmt: skip
    plan = income_plan(db, org.id, 2026, 5, None)
    assert [g.line.amount for g in plan.lines] == [Decimal(60)]
