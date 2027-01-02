"""Lotul l4b: casare MF / ANM, inventarierea cu excedent și deficit, mișcări, cifra de control 123−124=341."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.catalogs.models import Account, Department
from app.ffx import service as ffx
from app.ffx.models import Funder
from app.fixed_assets.models import FixedAsset
from app.mf import service as mf
from app.mf.models import FaDocumentLine
from app.payroll.models import Person
from app.posting.engine import PostingError
from app.posting.models import AccountingPolicy, EntryLine
from tests.conftest import make_accounts, make_org, make_user

CHART = ("111", "112", "113", "121", "123", "124", "213", "242", "341", "425", "521", "537", "617", "717", "211")
D = Decimal


@pytest.fixture
def env(db):
    user = make_user(db, "l4b@test.md")
    org = make_org(db, user, "AO Mijloace fixe")
    acc = make_accounts(db, org, *CHART)
    db.add(AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1)))
    funder = Funder(organization_id=org.id, code="ADA", name="ADA")
    dept1 = Department(organization_id=org.id, name="Birou")
    dept2 = Department(organization_id=org.id, name="Depozit")
    db.add_all([funder, dept1, dept2])
    db.flush()
    return type("Env", (), dict(user=user, org=org, acc=acc, funder=funder, d1=dept1, d2=dept2))


def codes(db, doc_id):
    out = []
    for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc_id).order_by(EntryLine.line_no)):
        out.append((db.get(Account, e.debit_account_id).code, db.get(Account, e.credit_account_id).code, e.amount))
    return out


def receive(db, e, cost="20499.00", name="Laptop", kind="receipt", **card):
    return mf.create_receipt(db, e.org.id, e.user.id, kind=kind, doc_date=date(2026, 3, 4), name=name, cost=D(cost),
                             card={"depreciation_rate": D("20"), **card})  # fmt: skip


def control(db, e):
    cf = ffx.control_figures(db, e.org.id, date(2026, 12, 31))
    main = cf["checks"][0]
    assert main.ok, main.detail
    return main.left


def commissioned(db, e, cost="20499.00", fund=True, **card):
    doc = receive(db, e, cost, **card)
    act = mf.accept_for_accounting(db, e.org.id, e.user.id, asset_id=doc.fixed_asset_id, act_date=date(2026, 3, 5),
                                   card={}, funder_id=e.funder.id if fund else None)  # fmt: skip
    return db.get(FixedAsset, doc.fixed_asset_id), act


def test_prag_12000_si_acceptare_cu_fond(db, env):
    with pytest.raises(PostingError, match="pragul"):
        receive(db, env, "12000.00")
    doc = receive(db, env, "12000.01")
    assert codes(db, doc.document_id) == [("121.3", "521", D("12000.01"))]
    asset, act = commissioned(db, env)
    assert asset.status == "in_use" and asset.fund_managed
    assert ("123.5", "121.3", D("20499.00")) in codes(db, act.document_id)
    assert ("537", "341.2", D("20499.00")) in codes(db, act.document_id)
    assert control(db, env) == D("20499.00")


def test_casare_cu_fond_regularizeaza_341(db, env):
    asset, _ = commissioned(db, env)
    ffx.create_amortization(db, env.org.id, env.user.id, year=2026, month=4)
    control(db, env)
    doc = mf.writeoff(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 5, 10), reason="wear")
    entries = codes(db, doc.document_id)
    acc = D(doc.payload["accumulated"])
    assert acc > 0
    assert entries[0] == ("124", "123.5", acc)
    assert entries[1] == ("341.2", "123.5", D("20499.00") - acc)
    assert asset.status == "written_off"
    assert control(db, env) == 0
    # a doua casare nu merge; anularea readuce obiectul
    with pytest.raises(PostingError, match="deja casat"):
        mf.writeoff(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 5, 11))
    mf.cancel(db, env.org.id, env.user.id, doc.id)
    assert asset.status == "in_use"
    control(db, env)


def test_casare_fara_fond_cu_cheltuiala_si_iesire(db, env):
    asset, _ = commissioned(db, env, fund=False)
    with pytest.raises(PostingError, match="cheltuieli"):
        mf.writeoff(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 6, 1))
    with pytest.raises(PostingError, match="721.2"):  # contul greșit (713) nu se acceptă la casare
        mf.writeoff(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 6, 1), loss_account="713")
    doc = mf.writeoff(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 6, 1), reason="disposal",
                      loss_account="717", sale_amount=D("5000"), receivable_account="242", income_account="617")  # fmt: skip
    assert codes(db, doc.document_id) == [("717", "123.5", D("20499.00")), ("242", "617", D("5000.00"))]
    mf.cancel(db, env.org.id, env.user.id, doc.id)
    assert asset.status == "in_use"


def test_srl_fara_fond_341_si_fara_conturi_ong_la_casare(db, env):
    from app.workspaces.models import EntityType

    env.org.entity_type = EntityType.srl
    db.flush()
    doc = receive(db, env)
    with pytest.raises(PostingError, match="necomerciale"):  # SRL: fără finanțator / fond 341
        mf.accept_for_accounting(db, env.org.id, env.user.id, asset_id=doc.fixed_asset_id, act_date=date(2026, 3, 5),
                                 card={}, funder_id=env.funder.id)  # fmt: skip
    asset, _ = commissioned(db, env, fund=False, name="Imprimantă")
    with pytest.raises(PostingError, match="714.4$"):  # 717 e cont de ONG
        mf.writeoff(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 6, 1), loss_account="717")


def test_casare_anm_cu_fond(db, env):
    doc = mf.create_receipt(db, env.org.id, env.user.id, kind="anm_receipt", doc_date=date(2026, 3, 1), name="Licență",
                            cost=D("15000"), card={"depreciation_rate": D("20")})  # fmt: skip
    mf.accept_for_accounting(db, env.org.id, env.user.id, asset_id=doc.fixed_asset_id, act_date=date(2026, 3, 2),
                             card={}, funder_id=env.funder.id)  # fmt: skip
    asset = db.get(FixedAsset, doc.fixed_asset_id)
    w = mf.writeoff(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 3, 20))
    assert w.kind == "anm_writeoff" and codes(db, w.document_id)[0] == ("341.2", "112", D("15000.00"))
    assert asset.status == "written_off"


def test_miscare_si_anulare_ordonata(db, env):
    asset, _ = commissioned(db, env, department_id=None)
    m1 = mf.move_asset(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 4, 1),
                       department_id=env.d1.id, person_id=None, location="Et. 1")  # fmt: skip
    m2 = mf.move_asset(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 4, 2),
                       department_id=env.d2.id, person_id=None, location=None)  # fmt: skip
    with pytest.raises(PostingError, match="mai nouă"):
        mf.cancel(db, env.org.id, env.user.id, m1.id)
    mf.cancel(db, env.org.id, env.user.id, m2.id)
    assert asset.department_id == env.d1.id
    mf.cancel(db, env.org.id, env.user.id, m1.id)
    assert asset.department_id is None


def test_modernizare_cu_fond_pastreaza_cifra_de_control(db, env):
    asset, _ = commissioned(db, env)
    mod = mf.modernize(db, env.org.id, env.user.id, asset_id=asset.id, doc_date=date(2026, 3, 20), amount=D("3000"),
                       extend_life_months=12)  # fmt: skip
    assert asset.initial_cost == D("23499.00")
    assert ("123.5", "121.3", D("3000.00")) in codes(db, mod.document_id)
    assert control(db, env) == D("23499.00")
    mf.cancel(db, env.org.id, env.user.id, mod.id)
    assert asset.initial_cost == D("20499.00")
    control(db, env)


def test_inventar_excedent_si_deficit(db, env):
    keep, _ = commissioned(db, env, name="Imprimantă")
    lost, _ = commissioned(db, env, cost="15000.00", name="Proiector")
    inv = mf.create_inventory(db, env.org.id, env.user.id, doc_date=date(2026, 6, 30))
    lines = {ln.fixed_asset_id: ln for ln in inv.lines}
    lines[keep.id].found = True
    lines[keep.id].actual_department_id = env.d2.id
    lines[lost.id].found = False
    inv.lines.append(FaDocumentLine(organization_id=env.org.id, position=9, description="Server găsit fără fișă",
                                    surplus=True, surplus_value=D("13000"), actual_department_id=env.d1.id))  # fmt: skip
    db.flush()
    with pytest.raises(PostingError, match="valoarea"):
        inv.lines[-1].surplus_value = None
        mf.close_inventory(db, env.org.id, env.user.id, inv)
    inv.lines[-1].surplus_value = D("13000")
    mf.close_inventory(db, env.org.id, env.user.id, inv)
    assert inv.status == "posted" and len(inv.payload["children"]) == 2
    assert lost.status == "written_off" and keep.department_id == env.d2.id
    new = db.scalar(select(FixedAsset).where(FixedAsset.name == "Server găsit fără fișă"))
    assert new.status == "suspended" and new.initial_cost == D("13000.00") and new.department_id == env.d1.id
    surplus_doc = db.scalar(select(mf.FaDocument).where(mf.FaDocument.kind == "inventory_surplus"))
    assert codes(db, surplus_doc.document_id) == [("121.3", "617", D("13000.00"))]
    control(db, env)  # deficitul cu fond: 341 se regularizează odată cu 123.5
    mf.cancel(db, env.org.id, env.user.id, inv.id)
    assert lost.status == "in_use" and new.status == "cancelled" and keep.department_id is None
    control(db, env)


def test_izolare_pe_organizatie(db, env):
    asset, _ = commissioned(db, env)
    other_user = make_user(db, "alta@test.md")
    other = make_org(db, other_user, "AO Alta")
    make_accounts(db, other, *CHART)
    db.add(AccountingPolicy(organization_id=other.id, valid_from=date(2026, 1, 1)))
    db.flush()
    with pytest.raises(PostingError, match="nu aparține"):
        mf.writeoff(db, other.id, other_user.id, asset_id=asset.id, doc_date=date(2026, 6, 1))


# ───────────── API și tipărituri ─────────────

from tests.conftest import auth_headers  # noqa: E402


def test_api_flux_complet_si_tipărituri(client, db, env):
    h, base = auth_headers(env.user), f"/organizations/{env.org.id}/mf"
    r = client.post(f"{base}/receipts", headers=h, json={
        "kind": "receipt", "doc_date": "2026-03-04", "name": "Laptop Dell", "cost": "20499.00",
        "card": {"depreciation_rate": "20", "serial_no": "SN-1"}})  # fmt: skip
    assert r.status_code == 201, r.text
    asset_id = r.json()["fixed_asset_id"]
    r = client.post(f"{base}/receipts", headers=h, json={"kind": "receipt", "doc_date": "2026-03-04", "name": "Mic",
                    "cost": "12000.00"})  # fmt: skip
    assert r.status_code == 422 and "pragul" in r.json()["detail"]
    r = client.post(f"{base}/acceptances", headers=h, json={"asset_id": asset_id, "act_date": "2026-03-05",
                    "funder_id": str(env.funder.id)})  # fmt: skip
    assert r.status_code == 201, r.text
    act = r.json()
    html = client.get(f"{base}/documents/{act['id']}/print", headers=h)
    assert html.status_code == 200 and "Act de dare în exploatare" in html.text and "Laptop Dell" in html.text
    assert "537" in html.text and "341.2" in html.text
    card = client.get(f"{base}/assets/{asset_id}/print", headers=h)
    assert "Formular nr. MF-6" in card.text and "Laptop Dell" in card.text
    r = client.post(f"{base}/modernizations", headers=h, json={"asset_id": asset_id, "doc_date": "2026-03-20",
                    "amount": "1000", "credit_account": "121.3", "extend_life_months": 6})  # fmt: skip
    assert r.status_code == 201, r.text
    mod = r.json()
    assert mod["payload"]["cost_before"] == "20499.00"
    assert client.put(f"{base}/documents/{mod['id']}/form", headers=h, json={"fields": {"order_no": "7", "executor": "Atelier X"}}).status_code == 200
    m2 = client.get(f"{base}/documents/{mod['id']}/print", headers=h).text
    assert "Formular nr. MF-2" in m2 and "Atelier X" in m2 and "20 499,00" in m2 and "1 000,00" in m2
    r = client.post(f"{base}/movements", headers=h, json={"asset_id": asset_id, "doc_date": "2026-04-01",
                    "department_id": str(env.d1.id), "location": "Et. 2"})  # fmt: skip
    assert r.status_code == 201
    r = client.post(f"{base}/writeoffs", headers=h, json={"asset_id": asset_id, "doc_date": "2026-05-01", "reason": "damage"})
    assert r.status_code == 201, r.text
    wo = r.json()
    r = client.put(f"{base}/documents/{wo['id']}/form", headers=h,
                   json={"fields": {"order_no": "12", "chair": "Director A. Test", "members": "Contabil B. Test\nInginer C. Test", "conclusion": "Nu poate fi reparat"}})  # fmt: skip
    assert r.status_code == 200, r.text
    assert client.put(f"{base}/documents/{wo['id']}/form", headers=h, json={"fields": {"hack": "x"}}).status_code == 422
    m3 = client.get(f"{base}/documents/{wo['id']}/print", headers=h).text
    assert "Formular nr. MF-3" in m3 and "PROCES-VERBAL" in m3 and "Director A. Test" in m3 and "Inginer C. Test" in m3
    assert "Nu poate fi reparat" in m3 and "21 499,00" in m3
    assert client.get(f"{base}/documents/{act['id']}", headers=h).json()["fund_document_id"]
    detail = client.get(f"{base}/assets/{asset_id}", headers=h).json()
    assert detail["status"] == "written_off" and len(detail["documents"]) == 5
    assert client.post(f"{base}/documents/{wo['id']}/cancel", headers=h).json()["status"] == "cancelled"
    assert client.get(f"{base}/assets/{asset_id}", headers=h).json()["status"] == "in_use"
    control(db, env)


def test_api_inventar_si_izolare(client, db, env):
    h, base = auth_headers(env.user), f"/organizations/{env.org.id}/mf"
    asset, _ = commissioned(db, env)
    inv = client.post(f"{base}/inventories", headers=h, json={"doc_date": "2026-06-30", "commission": "Popescu, Rusu"})
    assert inv.status_code == 201, inv.text
    inv = inv.json()
    r = client.post(f"{base}/inventories/{inv['id']}/close", headers=h)
    assert r.status_code == 422 and "nu au fost marcate" in r.json()["detail"]
    line = inv["lines"][0]
    assert client.patch(f"{base}/inventories/{inv['id']}/lines/{line['id']}", headers=h, json={"found": False}).status_code == 200
    r = client.post(f"{base}/inventories/{inv['id']}/surplus", headers=h, json={"description": "Tabletă", "surplus_value": "500"})
    assert r.status_code == 201
    r = client.post(f"{base}/inventories/{inv['id']}/close", headers=h)  # excedentul sub prag
    assert r.status_code == 422 and "pragul" in r.json()["detail"]
    surplus_line = [ln for ln in client.get(f"{base}/inventories/{inv['id']}", headers=h).json()["lines"] if ln["surplus"]][0]
    client.patch(f"{base}/inventories/{inv['id']}/lines/{surplus_line['id']}", headers=h, json={"surplus_value": "12500"})
    r = client.post(f"{base}/inventories/{inv['id']}/close", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["payload"]["missing"] == 1 and r.json()["payload"]["surplus"] == 1
    assert "LISTA DE INVENTARIERE" in client.get(f"{base}/documents/{inv['id']}/print", headers=h).text
    control(db, env)
    # altă organizație nu vede documentele
    other_user = make_user(db, "x@test.md")
    other = make_org(db, other_user, "AO X")
    oh, obase = auth_headers(other_user), f"/organizations/{other.id}/mf"
    assert client.get(f"{obase}/documents", headers=oh).json() == []
    assert client.get(f"{obase}/documents/{inv['id']}/print", headers=oh).status_code == 404
    assert client.get(f"{obase}/assets/{asset.id}", headers=oh).status_code == 404


def test_api_inventar_antet_toate_gasite_redeschidere(client, db, env):
    """Antetul (ordin, comisie), „toate găsite”, închiderea cu deficit, documentele create, redeschiderea care
    anulează casarea și lasă constatările pentru corectare; tipăritura INV-1 are comisia."""
    h, base = auth_headers(env.user), f"/organizations/{env.org.id}/mf"
    commissioned(db, env)
    inv = client.post(f"{base}/inventories", headers=h, json={
        "doc_date": "2026-06-30", "order_no": "7", "order_date": "2026-06-20", "chair": "Ion Test",
        "members": ["Ana Test", " "]}).json()  # fmt: skip
    assert inv["payload"]["commission"] == "Ion Test, Ana Test" and inv["payload"]["members"] == ["Ana Test"]
    r = client.put(f"{base}/inventories/{inv['id']}/header", headers=h,
                   json={"order_no": "8", "chair": "Ion Test", "members": ["Ana Test", "Dan Test"]})  # fmt: skip
    assert r.status_code == 200 and r.json()["payload"]["order_no"] == "8"
    r = client.post(f"{base}/inventories/{inv['id']}/mark-all", headers=h, json={"found": True})
    assert all(ln["found"] for ln in r.json()["lines"])
    line = r.json()["lines"][0]
    client.patch(f"{base}/inventories/{inv['id']}/lines/{line['id']}", headers=h, json={"found": False})
    r = client.post(f"{base}/inventories/{inv['id']}/close", headers=h)
    assert r.status_code == 200, r.text
    kids = client.get(f"{base}/inventories/{inv['id']}/children", headers=h).json()
    assert len(kids) == 1 and kids[0]["kind"] in ("writeoff", "anm_writeoff") and kids[0]["document_id"]
    html = client.get(f"{base}/documents/{inv['id']}/print", headers=h).text
    assert "Dan Test" in html and "Formular INV-1" in html
    r = client.post(f"{base}/inventories/{inv['id']}/reopen", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "draft" and r.json()["lines"][0]["found"] is False
    assert client.get(f"{base}/documents/{kids[0]['id']}", headers=h).json()["status"] == "cancelled"
    control(db, env)
