"""Extrasul peste datele aduse din 1C (date fictive): suma tastată greșit în 1C se corectează după extras, tranșa de
la finanțator merge după politica granturilor, schimbul valutar între conturile proprii are cursul BNM și diferența
de curs, iar importul din 1C pune contul bancar pe rândurile 24x și politica granturilor."""

import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from app.bank.models import BankAccount
from app.bank.rates import save_rate
from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.onec_import.infobase_import import _bank_sides, _grant_policy
from app.onec_import.models import OnecIdMap
from app.posting.engine import LineInput, post_document
from app.posting.models import AccountingPolicy
from tests.conftest import auth_headers, make_accounts, make_org, make_user
from tests.test_bank import OUR, SUPPLIER_IBAN, do_import, fmt, maib_txt, ong  # noqa: F401
from tests.test_bank_learn import entries, post_all

EUR_OWN = "MD51AG000225100013104169"


def onec_doc(db, org, bank, cp, day, amount, purpose, direction=PaymentDirection.outgoing, lines=None):
    doc = Document(organization_id=org.id, type=DocumentType.payment_order, doc_number="0000-000001", doc_date=day,
                   total_amount=Decimal(amount), currency="MDL", counterparty_id=cp.id)  # fmt: skip
    db.add(doc)
    db.flush()
    db.add(PaymentOrder(document_id=doc.id, direction=direction, purpose=purpose, operation="other", bank_account_id=bank.id,
                        beneficiary_iban=SUPPLIER_IBAN if direction == PaymentDirection.outgoing else None))  # fmt: skip
    db.add(OnecIdMap(organization_id=org.id, onec_type="Document.Test", onec_guid=uuid.uuid4(), local_table="documents", local_id=doc.id))
    db.flush()
    if lines:
        post_document(db, organization_id=org.id, document_id=doc.id, user_id=None,
                      lines=[LineInput(debit_account_id=d.id, credit_account_id=k.id, amount=Decimal(amount)) for d, k in lines])  # fmt: skip
    return doc


def test_suma_din_1c_impartita_la_1000_se_corecteaza_dupa_extras(client, db, ong):  # noqa: F811
    user, org, acc, grant, supplier, donor, bank = ong
    bank.grant_id = None
    h = auth_headers(user)
    purpose = "Plata pentru servicii conform Contract Nr.5"
    doc = onec_doc(db, org, bank, supplier, date(2026, 3, 20), "4.50", purpose, lines=[(acc["521"], acc["242"])])
    row = f"20.03.2026^55^D^{OUR}^{SUPPLIER_IBAN}^1003600000001^Furnizor SRL^MDL^4500.00^{purpose}^^^^"
    body = do_import(client, h, org, bank, fmt(db, "MAIB", "import_statement", "txt").id, maib_txt(row)).json()
    tx = body["transactions"][0]
    assert tx["match"] == "corrected_order" and tx["document_id"] == str(doc.id)  # nu o plată nouă, dublată
    db.refresh(doc)
    assert doc.total_amount == Decimal("4500.00") and not doc.is_posted  # rândurile vechi (7,04) s-au anulat
    assert all(r["ok"] for r in post_all(client, h, org, body))
    assert entries(db, acc, doc.id) == [("521", "242", Decimal("4500.00"))]


def test_transa_trecuta_in_1c_pe_221_merge_dupa_politica_granturilor(client, db, ong):  # noqa: F811
    user, org, acc, grant, supplier, donor, bank = ong
    h = auth_headers(user)
    extra = make_accounts(db, org, "221")
    # în 1C: încasarea de la finanțator dusă ca plată de la cumpărător (Dt 242 — Kt 221), cu suma împărțită la 1000
    old = onec_doc(db, org, bank, donor, date(2026, 8, 12), "250.40", "DEBURSAREA TRANSA NR. 2", PaymentDirection.incoming,
                   lines=[(acc["242"], extra["221"])])  # fmt: skip
    row = f"12.08.2026^777^C^{OUR}^MD77VI000000002250000001^^Fundatia Donator^MDL^250400.00^DEBURSAREA TRANSA NR. 2^^^^"
    body = do_import(client, h, org, bank, fmt(db, "MAIB", "import_statement", "txt").id, maib_txt(row)).json()
    assert body["transactions"][0]["match"] == "corrected_order"
    assert all(r["ok"] for r in post_all(client, h, org, body))
    # politica „la încasare”: Dt 242 — Kt 537 pe grant, nu 221 învățat din documentul greșit
    assert entries(db, acc | extra, old.id) == [("242", "537", Decimal("250400.00"))]


def test_schimbul_valutar_intre_conturile_proprii(client, db, ong):  # noqa: F811
    user, org, acc, grant, supplier, donor, bank = ong
    bank.grant_id = None
    h = auth_headers(user)
    fx_acc = make_accounts(db, org, "243.1", "612.7", "714.7")
    eur = BankAccount(organization_id=org.id, currency="MDL")  # în 1C contul în valută era trecut în lei
    eur.iban = EUR_OWN
    db.add(eur)
    db.flush()
    save_rate(db, org.id, "EUR", date(2026, 1, 27), Decimal("19.8500"))
    purpose = "Tranzactie EUR1000.00/MDL19910.00.Curs de schimb 19.91"
    profile = fmt(db, "MAIB", "import_statement", "txt").id
    # extrasul contului în valută: valuta se ia din extras, contul contabil devine 243.1
    first = do_import(client, h, org, eur, profile,
                      maib_txt(f"27.01.2026^190^D^{EUR_OWN}^13104168^^AO Banca^EUR^1000.00^{purpose}^^^^")).json()  # fmt: skip
    db.refresh(eur)
    assert (eur.currency, eur.account_id) == ("EUR", fx_acc["243.1"].id)
    # extrasul în lei: contul propriu scris de bancă doar cu numărul (fără prefix) se recunoaște
    second = do_import(client, h, org, bank, profile,
                       maib_txt(f"27.01.2026^191^C^{OUR}^13104169^^AO Banca^MDL^19910.00^{purpose}^^^^")).json()  # fmt: skip
    doc_id = first["transactions"][0]["document_id"]
    assert second["transactions"][0]["document_id"] == doc_id  # același schimb, un singur document
    assert all(r["ok"] for r in post_all(client, h, org, first) + post_all(client, h, org, second))
    book = (Decimal("1000.00") * Decimal("19.85")).quantize(Decimal("0.01"))  # 19850.00 la cursul BNM
    assert entries(db, acc | fx_acc, doc_id) == sorted([("242", "243.1", book), ("242", "612.7", Decimal("19910.00") - book)])


def test_importul_1c_pune_contul_bancar_si_politica_granturilor(db):
    user = make_user(db, "import1c@exemplu.md")
    org = make_org(db, user, "AO Import")
    acc = make_accounts(db, org, "242.1", "244.2", "234.4", "537.3")
    main, card = (BankAccount(organization_id=org.id, currency="MDL", account_id=acc[c].id) for c in ("242.1", "244.2"))
    main.iban, card.iban = "MD24AG000225100013104171", "MD24AG000225100013104172"
    db.add_all([main, card])
    db.flush()
    g = {"242.1": "a1", "244.2": "a2", "234.4": "a3", "537.3": "a4"}
    ib = SimpleNamespace(
        accounts=[{"guid": v, "code": k} for k, v in g.items()],
        objects={
            "Document.СписаниеСРасчетногоСчета": [
                {"_guid": "plata", "СчетОрганизации": "B1", "СчетБанк": "a1"},
                # cardul atașat contului principal: în 1C СчетОрганизации e contul principal, contul rândului 244
                {"_guid": "card", "СчетОрганизации": "B1", "СчетБанк": "a2"},
                {"_guid": "transfer", "СчетОрганизации": "B1", "СчетБанк": "a1", "СчетКонтрагента": "B2", "СчетУчетаРасчетовСКонтрагентом": "a2"},
            ],
            "Document.ПоступлениеНаРасчетныйСчет": [{"_guid": "incasare", "СчетОрганизации": "B1", "СчетБанк": "a1"}],
        },
        entries=[SimpleNamespace(recorder_type="НКО_НачислениеЦелевыхСредств", debit="234.4", credit="537.3", period=date(2025, 4, 1)),
                 SimpleNamespace(recorder_type="ПоступлениеНаРасчетныйСчет", debit="242.1", credit="234.4", period=date(2025, 4, 25))],
    )  # fmt: skip
    sides = _bank_sides(db, ib, {"B1": main.id, "B2": card.id})
    assert sides["plata"] == {("K", "242.1"): main.id}
    assert sides["card"] == {("K", "244.2"): card.id}
    assert sides["transfer"] == {("K", "242.1"): main.id, ("D", "244.2"): card.id}
    assert sides["incasare"] == {("D", "242.1"): main.id}
    assert _grant_policy(db, org.id, ib) == "on_signing"
    policy = db.scalar(select(AccountingPolicy).where(AccountingPolicy.organization_id == org.id))
    assert (policy.grant_recognition, policy.grant_receivable_account_id, policy.valid_from) == ("on_signing", acc["234.4"].id, date(2025, 4, 1))
    assert _grant_policy(db, org.id, ib) is None  # politica existentă nu se schimbă
