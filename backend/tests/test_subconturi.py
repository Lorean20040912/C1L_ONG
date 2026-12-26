"""Formulele pe subconturile de gradul II: contul sintetic trece pe subcontul lui când rezultă din date
(242 → 242.1, 241 → 241.2 în valută, 711 față de 217 → 711.2); soldurile se citesc pe cont + subconturi."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.catalogs.models import Account
from app.core.enums import DocumentType
from app.documents.models import Document
from app.posting.engine import LineInput, post_document, turnover_differences
from app.posting.models import EntryLine
from app.treasury.service import cash_balance
from tests.conftest import make_accounts, make_org, make_user


def _doc(db, org):
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number="S1", doc_date=date(2026, 11, 3))
    db.add(doc)
    db.flush()
    return doc


def _codes(db, doc):
    rows = db.scalars(select(EntryLine).where(EntryLine.document_id == doc.id).order_by(EntryLine.line_no)).all()
    code = {a.id: a.code for a in db.scalars(select(Account))}
    return [(code[e.debit_account_id], code[e.credit_account_id]) for e in rows]


def test_formulele_merg_pe_subconturi(db):
    user = make_user(db, "sub@test.md")
    org = make_org(db, user, "SRL Subconturi")
    acc = make_accounts(db, org, "241", "241.1", "241.2", "242", "242.1", "521", "521.1", "711", "711.2", "217", "217.1", "611", "713")
    doc = _doc(db, org)
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id, lines=[
        LineInput(debit_account_id=acc["521"].id, credit_account_id=acc["242"].id, amount=Decimal("100.00")),
        LineInput(debit_account_id=acc["711"].id, credit_account_id=acc["217"].id, amount=Decimal("40.00")),
        LineInput(debit_account_id=acc["241"].id, credit_account_id=acc["611"].id, amount=Decimal("50.00")),
        LineInput(debit_account_id=acc["241"].id, credit_account_id=acc["611"].id, amount=Decimal("19.00"),
                  currency="EUR", currency_amount=Decimal("1.00")),
        LineInput(debit_account_id=acc["713"].id, credit_account_id=acc["241"].id, amount=Decimal("10.00")),
    ])  # fmt: skip
    assert _codes(db, doc) == [("521.1", "242.1"), ("711.2", "217.1"), ("241.1", "611"), ("241.2", "611"), ("713", "241.1")]
    assert turnover_differences(db, org.id) == []
    # soldul casei = 241 cu toate subconturile
    assert cash_balance(db, org.id, date(2026, 11, 30)) == Decimal("59.00")


def test_fara_subcont_in_plan_ramane_pe_sintetic(db):
    user = make_user(db, "sub2@test.md")
    org = make_org(db, user, "SRL Fara Subconturi")
    acc = make_accounts(db, org, "242", "521")
    doc = _doc(db, org)
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id,
                  lines=[LineInput(debit_account_id=acc["521"].id, credit_account_id=acc["242"].id, amount=Decimal("5.00"))])  # fmt: skip
    assert _codes(db, doc) == [("521", "242")]
