"""Extrasul peste contabilitatea adusă din 1C: plățile deja înregistrate nu se dublează, anul ținut în 1C rămâne cum
e, iar rândurile noi se înregistrează după formula plăților de același fel din 1C (date fictive)."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.bank.models import BankAccount
from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.onec_import.models import OnecIdMap
from app.posting.engine import LineInput, post_document
from app.posting.models import EntryLine
from tests.conftest import auth_headers
from tests.test_bank import OUR, SUPPLIER_IBAN, do_import, fmt, maib_txt, ong  # noqa: F401

OWN2 = "MD31AG000225100013104170"
PAYER = "MD02ML000000002259999999"


def onec_payment(db, org, bank, cp, number, day, amount, purpose, lines=None, iban=SUPPLIER_IBAN):
    doc = Document(organization_id=org.id, type=DocumentType.payment_order, doc_number=number, doc_date=day,
                   total_amount=Decimal(amount), currency="MDL", counterparty_id=cp.id if cp else None)  # fmt: skip
    db.add(doc)
    db.flush()
    db.add(PaymentOrder(document_id=doc.id, direction=PaymentDirection.outgoing, purpose=purpose, operation="other",
                        bank_account_id=bank.id, beneficiary_iban=iban, beneficiary_name=cp.name if cp else None))  # fmt: skip
    db.add(OnecIdMap(organization_id=org.id, onec_type="Document.ПлатежноеПоручение", onec_guid=uuid.uuid4(),
                     local_table="documents", local_id=doc.id))  # fmt: skip
    db.flush()
    if lines:
        post_document(db, organization_id=org.id, document_id=doc.id, user_id=None,
                      lines=[LineInput(debit_account_id=d.id, credit_account_id=k.id, amount=Decimal(amount)) for d, k in lines])  # fmt: skip
    return doc


def entries(db, acc, doc_id):
    code = {a.id: a.code for a in acc.values()}
    rows = db.scalars(select(EntryLine).where(EntryLine.document_id == doc_id))
    return sorted((code[e.debit_account_id], code[e.credit_account_id], e.amount) for e in rows)


def post_all(client, h, org, body):
    res = client.post(f"/organizations/{org.id}/bank-imports/{body['id']}/post", headers=h,
                      json={"items": [{"transaction_id": t["id"]} for t in body["transactions"]]})  # fmt: skip
    assert res.status_code == 200, res.text
    return res.json()


def test_plata_din_1c_nu_se_dubleaza_iar_formula_ei_se_invata(client, db, ong):  # noqa: F811
    user, org, acc, grant, supplier, donor, bank = ong
    h = auth_headers(user)
    purpose = "Plata pentru servicii conform factura"
    # în 1C: comisionul din grant are două rânduri (cheltuiala și venitul din finanțare)
    onec_payment(db, org, bank, supplier, "11", date(2026, 10, 5), "300.00", purpose + " AA0",
                 lines=[(acc["716"], acc["242"]), (acc["537"], acc["616"])])  # fmt: skip
    old = onec_payment(db, org, bank, supplier, "101", date(2026, 11, 3), "1250.50", purpose + " AA1")  # neînregistrată în 1C
    fee = onec_payment(db, org, bank, None, "A7", date(2026, 11, 4), "15.00", "Comision bancar", iban=None)
    rows = (
        f"03.11.2026^101^D^{OUR}^{SUPPLIER_IBAN}^1003600000001^Furnizor SRL^MDL^1250.50^{purpose} AA1^^^^",
        f"04.11.2026^^D^{OUR}^^^^MDL^15.00^Comision bancar^^^^",
        f"06.11.2026^102^D^{OUR}^{SUPPLIER_IBAN}^1003600000001^Furnizor SRL^MDL^600.00^{purpose} AA2^^^^",
    )
    body = do_import(client, h, org, bank, fmt(db, "MAIB", "import_statement", "txt").id, maib_txt(*rows)).json()
    by_no = {t["doc_number"]: t for t in body["transactions"]}
    assert by_no["101"]["match"] == "exported_order" and by_no["101"]["document_id"] == str(old.id)
    assert by_no["102"]["match"] == "new_draft"
    assert by_no[None]["match"] == "existing_order" and by_no[None]["document_id"] == str(fee.id)  # fără nr., după zi și sumă
    assert db.query(PaymentOrder).count() == 4  # plata din 1C nu s-a dublat

    results = {r["transaction_id"]: r for r in post_all(client, h, org, body)}
    assert results[by_no["101"]["id"]]["ok"] and results[by_no["102"]["id"]]["ok"], results
    # comisionul din 1C fără cont corespondent, pe contul proiectului: cheltuială cu destinație specială (716)
    assert results[by_no[None]["id"]]["ok"], results
    assert entries(db, acc, fee.id) == [("716", "242", Decimal("15.00"))]
    assert entries(db, acc, by_no["102"]["document_id"]) == [("537", "616", Decimal("600.00")), ("716", "242", Decimal("600.00"))]
    assert entries(db, acc, old.id) == [("537", "616", Decimal("1250.50")), ("716", "242", Decimal("1250.50"))]


def test_anul_din_1c_ramane_iar_transferul_propriu_merge_pe_celalalt_cont(client, db, ong):  # noqa: F811
    user, org, acc, grant, supplier, donor, bank = ong
    h = auth_headers(user)
    other = BankAccount(organization_id=org.id, currency="MDL", account_id=acc["243"].id)
    other.iban = OWN2
    db.add(other)
    db.flush()
    onec_payment(db, org, bank, supplier, "90", date(2025, 12, 20), "100.00", "Plata pentru marfa",
                 lines=[(acc["521"], acc["242"])])  # fmt: skip
    rows = (
        f"10.12.2025^80^D^{OUR}^{SUPPLIER_IBAN}^1003600000001^Furnizor SRL^MDL^77.00^Plata pentru marfa^^^^",
        f"05.11.2026^81^D^{OUR}^{OWN2}^{org.idno}^AO Banca^MDL^400.00^Alimentare cont^^^^",
        f"06.11.2026^82^C^{OUR}^{PAYER}^{org.idno}^Ion Popescu^MDL^250.00^Servicii educationale^^^^",
    )
    body = do_import(client, h, org, bank, fmt(db, "MAIB", "import_statement", "txt").id, maib_txt(*rows)).json()
    by_no = {t["doc_number"]: t for t in body["transactions"]}
    assert by_no["80"]["match"] == "onec_year" and by_no["80"]["document_id"] is None  # 2025 e ținut în 1C
    assert by_no["82"]["counterparty_id"] is None  # codul nostru pus de bancă la plătitor nu face din noi partenerul

    results = {r["transaction_id"]: r for r in post_all(client, h, org, body)}
    assert results[by_no["80"]["id"]]["ok"] and results[by_no["81"]["id"]]["ok"]
    assert entries(db, acc, by_no["81"]["document_id"]) == [("243", "242", Decimal("400.00"))]
    # extrasul celuilalt cont: același transfer se leagă de același document, nu se înregistrează a doua oară
    twin = do_import(client, h, org, other, fmt(db, "MAIB", "import_statement", "txt").id,
                     maib_txt(f"05.11.2026^81^C^{OWN2}^{OUR}^{org.idno}^AO Banca^MDL^400.00^Alimentare cont^^^^")).json()  # fmt: skip
    assert twin["transactions"][0]["match"] == "existing_order"
    assert twin["transactions"][0]["document_id"] == by_no["81"]["document_id"]
    assert all(r["ok"] for r in post_all(client, h, org, twin))
    assert entries(db, acc, by_no["81"]["document_id"]) == [("243", "242", Decimal("400.00"))]
