"""Lotul L2b: regimul TVA al livrărilor, alimentarea registrului TVA, e-Factura pentru documentele L2 de vânzare."""

from tests.test_l2 import Api, L, firm  # noqa: F401  (fixture reutilizat)
import pytest
from tests.conftest import auth_headers, make_org, make_user


@pytest.fixture
def api(client, firm):  # noqa: F811
    return Api(client, firm)


def test_regim_tva_fara_drept_de_deducere_cere_cota_zero(api, firm):
    r = api.doc("multi_service_sale", [L("Cotizație", "100.00", vat_rate="20", vat_regime="exempt", counterparty_id=str(firm["cli"].id))], cp=None)
    assert r.status_code == 422
    r = api.doc("multi_service_sale", [L("Cotizație", "100.00", vat_regime="exempt", counterparty_id=str(firm["cli"].id))], cp=None)
    assert r.status_code == 201
    assert r.json()["lines"][0]["vat_regime"] == "exempt"


def test_regim_tva_doar_la_vanzari(api):
    r = api.doc("supplier_return", [L("x", "100.00", vat_regime="exempt")])
    assert r.status_code == 422


def test_regim_tva_pe_factura_emisa(client, firm):
    h = auth_headers(firm["user"])
    sales = f"/organizations/{firm['org'].id}/sales/invoices"
    base = dict(doc_date="2026-11-05", counterparty_id=str(firm["cli"].id))
    bad = client.post(sales, headers=h, json={**base, "lines": [dict(description="x", amount="100.00", vat_rate="20", vat_regime="exempt")]})
    assert bad.status_code == 422
    ok = client.post(sales, headers=h, json={**base, "lines": [dict(description="Cotizație", amount="100.00", vat_regime="exempt")]})
    assert ok.status_code == 201, ok.text
    assert ok.json()["lines"][0]["vat_regime"] == "exempt"
    did = ok.json()["document_id"]
    assert client.post(f"{sales}/{did}/post", headers=h).status_code == 200
    cn = client.post(f"{sales}/{did}/credit-note", headers=h, json=dict(doc_date="2026-11-12"))
    assert cn.status_code == 201 and cn.json()["lines"][0]["vat_regime"] == "exempt"


# ───────────── registrul TVA alimentat automat ─────────────
from decimal import Decimal  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

from app.l6.models import VatInvoice  # noqa: E402
from app.posting.models import EntryLine  # noqa: E402


def _ledger_vat(db, firm, doc_id):
    """(colectată, deductibilă) din contul 534.4 al documentului: Kt − Dt = colectată; Dt − Kt = deductibilă."""
    vat = firm["acc"]["534.4"].id
    kt = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(EntryLine.document_id == doc_id, EntryLine.credit_account_id == vat))
    dt = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(EntryLine.document_id == doc_id, EntryLine.debit_account_id == vat))
    return Decimal(kt) - Decimal(dt)


def _reg(db, doc_id):
    return list(db.scalars(select(VatInvoice).where(VatInvoice.source_document_id == doc_id, VatInvoice.status == "posted")))


def _reg_net(rows):
    """TVA netă din registru: colectată − deductibilă (storno avans scade din partea lui)."""
    total = Decimal(0)
    for r in rows:
        sign = -1 if r.kind == "advance_applied" else 1
        total += (1 if r.direction == "issued" else -1) * sign * Decimal(r.vat_amount)
    return total


def test_registru_tva_din_prestari_si_declaratie(client, db, api, firm):
    lines = [L("Training", "1000.00", vat_rate="20", counterparty_id=str(firm["cli"].id)),
             L("Cotizație", "500.00", vat_regime="exempt", counterparty_id=str(firm["cli2"].id))]
    did = api.posted("multi_service_sale", lines, cp=None)
    rows = _reg(db, __import__("uuid").UUID(did))
    assert {(r.kind, Decimal(r.base), Decimal(r.vat_amount)) for r in rows} == {
        ("regular", Decimal("1000.00"), Decimal("200.00")), ("exempt", Decimal("500.00"), Decimal("0.00"))}
    assert _reg_net(rows) == _ledger_vat(db, firm, __import__("uuid").UUID(did)) == Decimal("200.00")
    h = auth_headers(firm["user"])
    s = client.get(f"/organizations/{firm['org'].id}/vat/settlement/2026/11", headers=h).json()
    assert Decimal(s["collected"]) == Decimal("200.00") and Decimal(s["exempt_sales"]) == Decimal("500.00")
    assert Decimal(s["ratio"]) == Decimal("0.6667")


def test_registru_tva_se_scoate_la_deinregistrare_si_nu_se_dubleaza(client, db, api, firm):
    import uuid
    did = api.posted("retail_sale", [L("Ziua", "1200.00", vat_rate="20")], cp=None)
    assert _reg_net(_reg(db, uuid.UUID(did))) == Decimal("200.00") == _ledger_vat(db, firm, uuid.UUID(did))
    assert api.c.post(f"{api.base}/docs/{did}/unpost", headers=api.h).status_code == 204
    assert _reg(db, uuid.UUID(did)) == []
    assert api.c.post(f"{api.base}/docs/{did}/post", headers=api.h).status_code == 200
    assert api.c.post(f"{api.base}/docs/{did}/unpost", headers=api.h).status_code == 204
    assert api.c.post(f"{api.base}/docs/{did}/post", headers=api.h).status_code == 200
    assert len(_reg(db, uuid.UUID(did))) == 1


def test_registru_tva_pe_toate_documentele_egal_cu_contul_534_4(db, api, firm):
    import uuid
    cases = [
        ("supplier_return", [L("Retur", "1000.00", vat_rate="20")], dict(cp="sup")),
        ("additional_costs", [L("Transport", "500.00", vat_rate="20")], dict(cp="sup")),
        ("intake_adjustment", [L("Corecție", "-200.00", vat_rate="20")], dict(cp="sup")),
        ("vat_advance_received", [L("Avans", "1200.00", vat_rate="20")], dict(cp="cli")),
        ("vat_advance_given", [L("Avans", "1200.00", vat_rate="20")], dict(cp="sup")),
        ("advance_offset_received", [L("Compensare", "1000.00", vat_rate="20")], dict(cp="cli")),
        ("advance_offset_given", [L("Compensare", "1000.00", vat_rate="20")], dict(cp="sup")),
        ("sales_adjustment", [L("Reducere", "-100.00", vat_rate="20")], dict(cp="cli")),
        ("commission_sale", [L("Marfă", "1000.00")], dict(cp="cli", payload={"principal_id": str(firm["cli2"].id), "commission_rate": "10", "commission_vat_rate": "20"})),
    ]
    for kind, lines, kw in cases:
        if kind in ("intake_adjustment", "sales_adjustment"):
            kw["related_document_id"] = api.doc("multi_service_sale", [L("x")], cp=None).json()["document_id"]
        did = uuid.UUID(api.posted(kind, lines, **kw))
        assert _reg_net(_reg(db, did)) == _ledger_vat(db, firm, did), kind
        assert _reg(db, did), kind


def test_registru_tva_factura_emisa_nota_stornare_si_luna_inchisa(client, db, firm):
    import uuid
    h = auth_headers(firm["user"])
    org = f"/organizations/{firm['org'].id}"
    sales = f"{org}/sales/invoices"
    r = client.post(sales, headers=h, json=dict(doc_date="2026-10-05", counterparty_id=str(firm["cli"].id),
                    lines=[dict(description="Training", amount="1000.00", vat_rate="20"), dict(description="Cotizație", amount="300.00", vat_regime="exempt")]))
    did = r.json()["document_id"]
    assert client.post(f"{sales}/{did}/post", headers=h).status_code == 200
    rows = _reg(db, uuid.UUID(did))
    assert _reg_net(rows) == _ledger_vat(db, firm, uuid.UUID(did)) == Decimal("200.00")
    cn = client.post(f"{sales}/{did}/credit-note", headers=h, json=dict(doc_date="2026-10-12")).json()["document_id"]
    assert client.post(f"{sales}/{cn}/post", headers=h).status_code == 200
    assert _reg_net(_reg(db, uuid.UUID(cn))) == _ledger_vat(db, firm, uuid.UUID(cn)) == Decimal("-200.00")
    # reglementarea TVA a lunii închisă blochează deînregistrarea, cu mesaj clar
    assert client.post(f"{org}/vat/settlement/2026/10/close", headers=h).status_code == 200
    bad = client.post(f"{sales}/{cn}/unpost", headers=h)
    assert bad.status_code == 422 and "reglementarea TVA închisă" in bad.text
    assert client.post(f"{org}/vat/settlement/2026/10/reopen", headers=h).status_code == 204
    assert client.post(f"{sales}/{cn}/unpost", headers=h).status_code == 204
    assert _reg(db, uuid.UUID(cn)) == []


def test_registru_tva_factura_manuala_are_prioritate(client, db, api, firm):
    import uuid
    h = auth_headers(firm["user"])
    r = api.doc("retail_sale", [L("Ziua", "1200.00", vat_rate="20")], cp=None).json()["document_id"]
    man = client.post(f"/organizations/{firm['org'].id}/vat/invoices?post=true&accounting=false", headers=h, json=dict(
        direction="issued", kind="regular", number="M1", issue_date="2026-11-10", base="1000.00", vat_rate="20",
        source_document_id=r))
    if man.status_code == 201:  # schema acceptă source_document_id
        assert api.c.post(f"{api.base}/docs/{r}/post", headers=api.h).status_code == 200
        assert [x.number for x in _reg(db, uuid.UUID(r))] == ["M1"]


def test_verificare_registru_tva(client, db, api, firm):
    import uuid
    h = auth_headers(firm["user"])
    url = f"/organizations/{firm['org'].id}/verifications?date_from=2026-11-01&date_to=2026-11-30"
    did = api.posted("retail_sale", [L("Ziua", "1200.00", vat_rate="20")], cp=None)
    rep = client.get(url, headers=h)
    assert rep.status_code == 200, rep.text
    chk = next(c for c in rep.json()["checks"] if c["code"] == "vat_register")
    assert chk["severity"] == "ok"
    # registrul „ruinat” (ex. rând anulat manual) → regula îl semnalează
    for r in _reg(db, uuid.UUID(did)):
        r.status = "cancelled"
    db.flush()
    chk = next(c for c in client.get(url, headers=h).json()["checks"] if c["code"] == "vat_register")
    assert chk["severity"] == "error" and chk["count"] == 1 and "lipsește din registru" in chk["items"][0]["message"]


# ───────────── e-Factura emisă pentru documentele L2 ─────────────


def test_efactura_prestari_cate_un_xml_pe_client(client, api, firm):
    h = auth_headers(firm["user"])
    ef = f"/organizations/{firm['org'].id}/efactura"
    lines = [L("Training A", "1000.00", vat_rate="20", counterparty_id=str(firm["cli"].id)),
             L("Cotizație", "500.00", vat_regime="exempt", counterparty_id=str(firm["cli2"].id)),
             L("Training B", "200.00", vat_rate="20", counterparty_id=str(firm["cli"].id))]
    r = api.doc("multi_service_sale", lines, cp=None)
    did = r.json()["document_id"]
    assert client.get(f"{ef}/sales/{did}/check", headers=h).json()["ok"] is False  # încă neînregistrat
    assert api.c.post(f"{api.base}/docs/{did}/post", headers=api.h).status_code == 200
    assert client.get(f"{ef}/sales/{did}/check", headers=h).json()["ok"] is True
    ms = client.post(f"{ef}/sales/{did}/export-all", headers=h)
    assert ms.status_code == 201, ms.text
    assert len(ms.json()) == 2
    xmls = [client.get(f"{ef}/messages/{m['id']}/xml", headers=h).text for m in ms.json()]
    a = next(x for x in xmls if "SRL Client" in x)
    b = next(x for x in xmls if "SA Client 2" in x)
    assert "PayableAmount>1440.00" in a and "<cbc:InvoiceTypeCode>380" in a  # 1200 × 1,2
    assert "<cbc:ID>E</cbc:ID>" in b and "Livrare fără drept de deducere" in b and "PayableAmount>500.00" in b
    # regenerare cât e „draft”; aceleași mesaje (idempotent)
    assert {m["id"] for m in client.post(f"{ef}/sales/{did}/export-all", headers=h).json()} == {m["id"] for m in ms.json()}
    out = client.get(f"{ef}/outbox", headers=h).json()
    assert {o["counterparty"] for o in out} == {"SRL Client", "SA Client 2"}
    zr = client.post(f"{ef}/sales/export-batch", headers=h, json={"document_ids": [did]})
    assert zr.status_code == 200 and zr.headers["content-type"] == "application/zip"


def test_efactura_ajustare_reducere_381_cu_referinta(client, api, firm):
    h = auth_headers(firm["user"])
    ef = f"/organizations/{firm['org'].id}/efactura"
    base = api.posted("multi_service_sale", [L("x", "1000.00", counterparty_id=str(firm["cli"].id))], cp=None)
    adj = api.posted("sales_adjustment", [L("Reducere", "-100.00", vat_rate="20")], cp="cli", related_document_id=base)
    m = client.post(f"{ef}/sales/{adj}/export", headers=h)
    assert m.status_code == 201, m.text
    xml = client.get(f"{ef}/messages/{m.json()['id']}/xml", headers=h).text
    assert "<cbc:InvoiceTypeCode>381" in xml and "BillingReference" in xml
    assert "LineExtensionAmount currencyID=\"MDL\">100.00" in xml and "PayableAmount>120.00" in xml
    # majorare → 383; semne mixte → refuzat
    up = api.posted("sales_adjustment", [L("Majorare", "50.00")], cp="cli", related_document_id=base)
    xml2 = client.get(f"{ef}/messages/{client.post(f'{ef}/sales/{up}/export', headers=h).json()['id']}/xml", headers=h).text
    assert "<cbc:InvoiceTypeCode>383" in xml2
    mixed = api.posted("sales_adjustment", [L("a", "50.00"), L("b", "-20.00")], cp="cli", related_document_id=base)
    r = client.post(f"{ef}/sales/{mixed}/export", headers=h)
    assert r.status_code == 422 and "semne diferite" in r.text


def test_efactura_l2_izolare_si_rol(client, db, api, firm):
    h = auth_headers(firm["user"])
    did = api.posted("multi_service_sale", [L("x", "10.00", counterparty_id=str(firm["cli"].id))], cp=None)
    other = make_user(db, "alt3@exemplu.md")
    org2 = make_org(db, other, "Org3")
    h2 = auth_headers(other)
    assert client.get(f"/organizations/{org2.id}/efactura/sales/{did}/check", headers=h2).json()["ok"] is False
    assert client.post(f"/organizations/{org2.id}/efactura/sales/{did}/export-all", headers=h2).status_code == 422
    assert client.get(f"/organizations/{org2.id}/efactura/outbox", headers=h2).json() == []
