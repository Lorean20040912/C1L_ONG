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


def test_destinatia_platii_alege_subcontul():
    from app.catalogs.subaccounts import tax_subaccount

    assert tax_subaccount("/P/713.32/M//1099000000011/AO EXEMPLU// Impozit pe ven itul retinut din salariu", "budget") == "534.2"
    assert tax_subaccount("Prime de asigu rare obligatorie de asistenta medic ala", "social") == "533.2"
    assert tax_subaccount("/P/1567.74/M// /Contributii d e asigurari sociale de stat", "social") == "533.1"
    assert tax_subaccount("Plata TVA pentru noiembrie", "budget") == "534.4"
    assert tax_subaccount("Plata la buget", "budget") is None  # neclar: rămâne contul din regulă


def test_calcul_si_plata_pe_acelasi_subcont_si_furnizor_strain(client, db):
    from app.bank.models import BankAccount
    from app.catalogs.models import Counterparty
    from app.core.enums import SubcontoType
    from app.posting.models import AccountingPolicy
    from app.posting.rules import AnalyticsInput
    from tests.conftest import auth_headers

    user = make_user(db, "sub3@test.md")
    org = make_org(db, user, "SRL Plati Buget")
    acc = make_accounts(db, org, "211", "242", "242.1", "521", "521.1", "521.2", "531", "531.1",
                        "533", "533.1", "533.2", "534", "534.2", "534.4", "713", "713.1")  # fmt: skip
    db.add(AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1)))
    bank = BankAccount(organization_id=org.id, iban_enc="MD00AG0000000777", currency="MDL", account_id=acc["242.1"].id)
    foreign = Counterparty(organization_id=org.id, name="Foreign Supplier GmbH", is_resident=False, country="DE")
    db.add_all([bank, foreign])
    db.flush()
    doc = _doc(db, org)
    # calculul salariului (ca în statul de plată) și o factură de la un furnizor din străinătate
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id, lines=[
        LineInput(debit_account_id=acc["531"].id, credit_account_id=acc["534.2"].id, amount=Decimal("120.00")),
        LineInput(debit_account_id=acc["713"].id, credit_account_id=acc["533"].id, amount=Decimal("240.00")),
        LineInput(debit_account_id=acc["211"].id, credit_account_id=acc["521"].id, amount=Decimal("700.00"),
                  analytics=[AnalyticsInput(side="K", subconto_type=SubcontoType.counterparty, ref_id=foreign.id)]),
    ])  # fmt: skip
    assert _codes(db, doc) == [("531.1", "534.2"), ("713", "533.1"), ("211", "521.2")]

    h = auth_headers(user)
    base = f"/organizations/{org.id}/payment-orders"
    common = {"doc_date": "2026-11-10", "bank_account_id": str(bank.id), "direction": "outgoing"}
    for operation, amount, purpose in (
        ("budget", "120.00", "/P/120.00/M//1099000000011// Impozit pe venitul retinut din salariu"),
        ("social", "240.00", "/P/240.00/M//1099000000011// Contributii de asigurari sociale de stat"),
    ):
        r = client.post(base, headers=h, json={**common, "operation": operation, "amount": amount, "purpose": purpose})
        assert r.status_code == 201, r.text
        assert client.post(f"{base}/{r.json()['document_id']}/post", headers=h).status_code == 200
    tb = {r["code"]: r for r in client.get(f"/organizations/{org.id}/reports/trial-balance?date_from=2026-11-01&date_to=2026-11-30",
                                           headers=h).json()["rows"]}  # fmt: skip
    for code in ("534.2", "533.1"):
        assert Decimal(tb[code]["closing_debit"]) == 0 and Decimal(tb[code]["closing_credit"]) == 0, code
    assert "534" in tb and tb["534"]["synthetic"] and "533" in tb
    assert turnover_differences(db, org.id) == []
