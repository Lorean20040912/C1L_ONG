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
    db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == old.id)).operation = "customer"  # ca în 1C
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
    # cursul conversiei (al finanțatorului / băncii, 19.91), nu cursul BNM (19.85): fără diferență de curs
    assert entries(db, acc | fx_acc, doc_id) == [("242", "243.1", Decimal("19910.00"))]


def test_valuta_primita_si_vanduta_in_aceeasi_zi_la_cursul_conversiei(client, db, ong):  # noqa: F811
    user, org, acc, grant, supplier, donor, bank = ong
    bank.grant_id = None
    h = auth_headers(user)
    fx_acc = make_accounts(db, org, "243.1", "612.7", "714.7", "221")
    eur = BankAccount(organization_id=org.id, currency="EUR", account_id=fx_acc["243.1"].id)
    eur.iban = EUR_OWN
    db.add(eur)
    db.flush()
    save_rate(db, org.id, "EUR", date(2026, 1, 27), Decimal("19.9500"))  # cursul BNM nu se folosește
    purpose = "Tranzactie EUR1000.00/MDL19910.00.Curs de schimb 19.91"
    profile = fmt(db, "MAIB", "import_statement", "txt").id
    first = do_import(client, h, org, eur, profile, maib_txt(
        f"27.01.2026^189^C^{EUR_OWN}^DE00000000000000000001^^Fundatia Donator^EUR^1000.00^Grant^^^^",
        f"27.01.2026^190^D^{EUR_OWN}^13104168^^AO Banca^EUR^1000.00^{purpose}^^^^")).json()  # fmt: skip
    second = do_import(client, h, org, bank, profile,
                       maib_txt(f"27.01.2026^191^C^{OUR}^13104169^^AO Banca^MDL^19910.00^{purpose}^^^^")).json()  # fmt: skip
    res = post_all(client, h, org, first) + post_all(client, h, org, second)
    assert all(r["ok"] for r in res), (res, first["transactions"])
    receipt, change = (t["document_id"] for t in first["transactions"])
    assert [(d, a) for d, _k, a in entries(db, acc | fx_acc, receipt)] == [("243.1", Decimal("19910.00"))]  # 1000 × 19.91
    assert entries(db, acc | fx_acc, change) == [("242", "243.1", Decimal("19910.00"))]  # fără 612.7 / 714.7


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


def test_reimportul_1c_nu_strica_documentul_corectat_din_extras(db):
    from app.bank.models import BankImport, BankTransaction
    from app.catalogs.models import Account
    from app.onec_import.infobase import Entry, Infobase
    from app.onec_import.infobase_import import run_import
    from app.posting.models import EntryLine

    user = make_user(db, "reimport1c@exemplu.md")
    org = make_org(db, user, "AO Reimport")
    guid = str(uuid.uuid4())

    def ib():
        x = Infobase(organizations=[{"guid": str(uuid.uuid4()), "name": "AO Demo", "idno": "1099000000001"}])
        x.accounts = [{"code": c, "name": c, "kind": "active_passive", "off_balance": False, "currency": False, "quantity": False}
                      for c in ("242.1", "221.1", "234.4")]  # fmt: skip
        x.catalogs = {"counterparty": [], "item": [], "fixed_asset": [], "person": []}
        x.documents = {guid: {"type": "ПоступлениеНаРасчетныйСчет", "number": "1", "date": date(2026, 3, 19)}}
        x.entries = [Entry(guid, "ПоступлениеНаРасчетныйСчет", date(2026, 3, 19), 1, "242.1", "221.1", Decimal("250.40"))]
        return x

    run_import(db, organization_id=org.id, user_id=user.id, ib=ib())
    doc_id = db.scalar(select(OnecIdMap.local_id).where(OnecIdMap.organization_id == org.id, OnecIdMap.onec_guid == uuid.UUID(guid)))
    code = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org.id))}
    bank = BankAccount(organization_id=org.id, currency="MDL", account_id=code["242.1"].id)
    bank.iban = "MD24AG000225100013104173"
    db.add(bank)
    db.flush()
    imp = BankImport(organization_id=org.id, bank_account_id=bank.id, format_id=fmt(db, "MAIB", "import_statement", "txt").id)
    db.add(imp)
    db.flush()
    db.add(BankTransaction(import_id=imp.id, dedup_key=f"t-{guid}", tx_date=date(2026, 3, 19), direction=PaymentDirection.incoming,
                           amount=Decimal("250400.00"), document_id=doc_id, match="corrected_order"))  # fmt: skip
    post_document(db, organization_id=org.id, document_id=doc_id, user_id=None, allow_storno=True,
                  lines=[LineInput(debit_account_id=code["242.1"].id, credit_account_id=code["234.4"].id, amount=Decimal("250400.00"))])  # fmt: skip
    again = run_import(db, organization_id=org.id, user_id=user.id, ib=ib())
    assert again.stats["documents"]["kept_from_statement"] == 1
    lines = db.scalars(select(EntryLine).where(EntryLine.document_id == doc_id)).all()
    assert [(ln.amount, ln.credit_account_id) for ln in lines] == [(Decimal("250400.00"), code["234.4"].id)]  # suma din extras rămâne


def test_transa_incasata_la_politica_la_semnare_se_recunoaste_intai(client, db, ong):  # noqa: F811
    from app.grants.models import GrantTranche
    from app.posting.models import EntryLine

    user, org, acc, grant, supplier, donor, bank = ong
    h = auth_headers(user)
    db.scalar(select(AccountingPolicy).where(AccountingPolicy.organization_id == org.id)).grant_recognition = "on_signing"
    tranche = GrantTranche(grant_id=grant.id, number=1, amount=Decimal(1000), currency="EUR", status="planned")
    db.add(tranche)
    db.flush()
    row = f"12.08.2026^778^C^{OUR}^MD77VI000000002250000001^^Fundatia Donator^MDL^19850.00^Transa 1 SOR-01^^^^"
    body = do_import(client, h, org, bank, fmt(db, "MAIB", "import_statement", "txt").id, maib_txt(row)).json()
    assert all(r["ok"] for r in post_all(client, h, org, body))
    db.refresh(tranche)
    assert tranche.status == "received" and tranche.amount_mdl == Decimal("19850.00")
    rows = db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id, EntryLine.grant_id == grant.id)).all()
    code = {a.id: c for c, a in acc.items()}
    pairs = sorted((code[ln.debit_account_id], code[ln.credit_account_id], ln.amount) for ln in rows)
    assert pairs == [("234.4", "537", Decimal("19850.00")), ("242", "234.4", Decimal("19850.00"))]  # creanța = 0
