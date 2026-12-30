"""Importul bazei 1C citite direct din fișier: istoria înregistrărilor cu subconto, fără dubluri (date inventate)."""

import io
import uuid
import zipfile
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.onec_import.infobase import Entry, Infobase, InfobaseError, guid, open_infobase, turnovers
from app.onec_import.infobase_import import preview, run_import
from app.posting.models import EntryLine, EntryLineAnalytics
from app.stocks.models import StockItem
from tests.conftest import auth_headers, make_accounts, make_org, make_user

CP, ITEM, DOC1, DOC2 = (str(uuid.uuid4()) for _ in range(4))


def _ib() -> Infobase:
    ib = Infobase(organizations=[{"guid": str(uuid.uuid4()), "name": "Firma Demo SRL", "idno": "1099000000001"}])
    ib.accounts = [{"code": c, "name": n, "kind": k, "off_balance": False, "currency": False, "quantity": False}
                   for c, n, k in (("211.1", "Materiale", "active"), ("521.1", "Datorii furnizori", "passive"),
                                   ("242.1", "Cont curent", "active"), ("313.1", "Capital", "passive"))]  # fmt: skip
    ib.catalogs = {"counterparty": [{"guid": CP, "code": "00-1", "name": "Furnizor Demo SRL", "idno": "1099000000011"}],
                   "item": [{"guid": ITEM, "code": "M1", "name": "Hârtie A4"}], "fixed_asset": [], "person": []}  # fmt: skip
    ib.documents = {DOC1: {"type": "ПоступлениеТоваровУслуг", "number": "0001", "date": date(2026, 1, 10)},
                    DOC2: {"type": "СписаниеСРасчетногоСчета", "number": "0002", "date": date(2026, 1, 20),
                          "counterparty": CP, "amount": D("755.00"), "purpose": "Plata pentru hârtie, factura AB 12", "incoming_number": "77"}}  # fmt: skip
    ib.entries = [
        Entry(DOC1, "ПоступлениеТоваровУслуг", date(2026, 1, 10), 1, "211.1", "521.1", D("750.00"), quantity_dt=D("10"),
              content="Hârtie", sub_dt=[("item", ITEM)], sub_ct=[("counterparty", CP)]),
        Entry(DOC2, "СписаниеСРасчетногоСчета", date(2026, 1, 20), 1, "521.1", "242.1", D("750.00"), sub_dt=[("counterparty", CP)]),
        Entry(DOC2, "СписаниеСРасчетногоСчета", date(2026, 1, 20), 2, "242.1", None, D("5.00"), content="extrabilanțier demo"),
    ]  # fmt: skip
    return ib


def test_guid_ca_in_xml():
    assert guid("0102030405060708000d000c0000000b") == "0000000b-000c-000d-0102-030405060708"


def test_istoria_se_importa_exact_si_nu_se_dubleaza(db):
    user = make_user(db, "ib1c@exemplu.md")
    org = make_org(db, user, "SRL Import Baza")
    ib = _ib()
    assert preview(db, org.id, ib)["ok"]
    run = run_import(db, organization_id=org.id, user_id=user.id, ib=ib)
    assert run.stats["documents"]["created"] == 2 and run.stats["accounts"]["created"] == 4
    lines = list(db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id)))
    assert sorted(ln.amount for ln in lines) == [D("5.00"), D("750.00"), D("750.00")]
    hartie = db.scalar(select(StockItem).where(StockItem.organization_id == org.id, StockItem.code == "M1"))
    an = db.scalars(select(EntryLineAnalytics).where(EntryLineAnalytics.ref_id == hartie.id)).all()
    assert len(an) == 1 and an[0].side == "D"
    assert next(ln for ln in lines if ln.quantity).quantity == D("10")
    again = run_import(db, organization_id=org.id, user_id=user.id, ib=_ib())  # repetat: nimic nou
    assert again.stats["documents"] == {"created": 0, "skipped": 2, "lines": 0, "zero_amount_lines": 0, "kept_from_statement": 0}
    assert db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == org.id)) == 3
    assert turnovers(ib)["521.1"] == (D("750.00"), D("750.00"))
    from app.documents.models import Document

    plata = db.scalar(select(Document).where(Document.organization_id == org.id, Document.doc_number == "0002"))
    assert plata.counterparty_id is not None and plata.total_amount == D("755.00")
    texts = {ln.description for ln in lines if ln.document_id == plata.id}
    assert "Plata pentru hârtie, factura AB 12 (doc. 77)" in texts and "extrabilanțier demo (doc. 77)" in texts


def test_coloanele_antetului_dupa_nume():
    from app.onec_import.infobase import _header_fields

    class M:
        fields = {"_FLD1": "Контрагент", "_FLD2": "СуммаДокумента", "_FLD3": "НазначениеПлатежа", "_FLD4": "Контрагент"}

    row = {"_FLD1_TYPE": b"", "_FLD1_RTREF": b"", "_FLD1_RRREF": b"", "_FLD2": 1.0, "_FLD3": "x"}
    assert _header_fields(M(), row) == {"cp": "_FLD1_RRREF", "amount": "_FLD2", "purpose": "_FLD3"}
    assert _header_fields(M(), {"_FLD4RREF": b""}) == {"cp": "_FLD4RREF"}


def test_organizatia_cu_inregistrari_proprii_se_refuza(db):
    from app.core.enums import DocumentType
    from app.documents.models import Document
    from app.posting.engine import LineInput, post_document

    user = make_user(db, "ib2c@exemplu.md")
    org = make_org(db, user, "SRL Cu Date")
    acc = make_accounts(db, org, "211", "521")
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number="X1", doc_date=date(2026, 1, 5), uploaded_by=user.id)
    db.add(doc)
    db.flush()
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id,
                  lines=[LineInput(debit_account_id=acc["211"].id, credit_account_id=acc["521"].id, amount=D("10.00"))])  # fmt: skip
    assert preview(db, org.id, _ib())["foreign_entries"] == 1 and not preview(db, org.id, _ib())["ok"]
    with pytest.raises(InfobaseError, match="dubla"):
        run_import(db, organization_id=org.id, user_id=user.id, ib=_ib())


def test_fisiere_care_nu_sunt_baza(tmp_path: Path):
    dt = tmp_path / "copie.dt"
    dt.write_bytes(b"\xff\xff\xff\x7f" + b"0" * 20)
    with pytest.raises(InfobaseError, match=".dt"):
        open_infobase(dt, tmp_path)
    z = tmp_path / "a.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("altceva.txt", "x")
    z.write_bytes(buf.getvalue())
    with pytest.raises(InfobaseError, match="1Cv8.1CD"):
        open_infobase(z, tmp_path)


def test_incarcarea_unui_fisier_gresit_nu_lasa_nimic(client, db):
    user = make_user(db, "ib3c@exemplu.md")
    org = make_org(db, user, "SRL Fisier")
    r = client.post(f"/organizations/{org.id}/onec-import/infobase", files={"file": ("x.zip", b"PK\x03\x04nimic", "application/zip")},
                    headers=auth_headers(user))  # fmt: skip
    assert r.status_code == 422


def test_import_in_organizatie_noua_creata_normal(client, db):
    """Organizația din expertul „Bază nouă” are deja planul ContaHub: conturile existente se folosesc, istoria intră exact."""
    from app.catalogs.models import Account

    user = make_user(db, "ib4c@exemplu.md")
    r = client.post("/workspaces", headers=auth_headers(user),
                    json={"name": "Baza 1C", "organization_name": "Firma Noua SRL", "idno": "1099000000777", "entity_type": "srl"})  # fmt: skip
    assert r.status_code == 201, r.text
    org_id = uuid.UUID(r.json()["organizations"][0]["id"])
    have = {a.code for a in db.scalars(select(Account).where(Account.organization_id == org_id))}
    ib = _ib()
    ib.accounts += [{"code": c, "name": c, "kind": "active_passive", "off_balance": False, "currency": False, "quantity": False}
                    for c in ("211", "521", "242")]  # fmt: skip
    for e, (dt_, ct_) in zip(ib.entries, (("211", "521"), ("521", "242"), ("242", None)), strict=True):
        e.debit, e.credit = dt_, ct_
    ib.entries[1].sub_dt = []  # 521 fără subconto: se înregistrează așa cum e în 1C
    pv = preview(db, org_id, ib)
    assert pv["foreign_entries"] == 0 and pv["ok"], pv
    run = run_import(db, organization_id=org_id, user_id=user.id, ib=ib)
    assert run.stats["documents"]["created"] == 2
    assert {"211", "521", "242"} <= {a.code for a in db.scalars(select(Account).where(Account.organization_id == org_id))}
    assert run.stats["accounts"]["created"] == len({"211.1", "521.1", "242.1", "313.1", "211", "521", "242"} - have)


def test_storno_in_rosu_se_pastreaza_ca_in_1c(db):
    """1C are rânduri cu sumă negativă (stornare în roșu): se importă negative, ca rulajele să iasă exact."""
    user = make_user(db, "ib1c-storno@exemplu.md")
    org = make_org(db, user, "SRL Storno")
    ib = _ib()
    ib.entries.append(Entry(DOC1, "ПоступлениеТоваровУслуг", date(2026, 1, 10), 2, "211.1", "521.1", D("-50.00"), content="corecție"))
    run = run_import(db, organization_id=org.id, user_id=user.id, ib=ib)
    assert run.stats["documents"]["zero_amount_lines"] == 0
    lines = list(db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id)))
    assert sorted(ln.amount for ln in lines) == [D("-50.00"), D("5.00"), D("750.00"), D("750.00")]
    assert turnovers(ib)["211.1"] == (D("700.00"), D("0"))


def test_campul_vb_din_platformele_noi():
    """Platformele 8.3 noi au câmpuri „VB” (binar de lungime variabilă): 2 octeți lungimea + datele."""
    from app.onec_import.onec1cd.reader import calc_field_size

    assert calc_field_size("VB", 16) == 18
