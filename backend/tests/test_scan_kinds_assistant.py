"""Factura din scan: felul rândurilor, nomenclatorul, rândurile pe cote TVA; asistentul propune și aplică la clic."""

import base64
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.assistant.llm import LLMReply, ToolCall
from app.assistant.router import llm_client
from app.catalogs.models import Counterparty
from app.core.enums import DocumentType, LineKind
from app.documents.models import Document, Invoice
from app.fix6.models import ScannedFile
from app.main import app
from app.stocks.models import StockItem
from app.taxes.models import LegalUpdate, TaxRate
from tests.conftest import auth_headers, make_accounts, make_org, make_user

CHART = ("123", "121.3", "211", "213", "217", "534", "534.4", "521", "611", "628", "713", "714")


@pytest.fixture
def ctx(db):
    user = make_user(db, "scank@test.md")
    org = make_org(db, user, "SRL Scan Fel")
    acc = make_accounts(db, org, *CHART)
    return user, org, acc, auth_headers(user), f"/organizations/{org.id}"


def _scan(client, db, base, h, org, lines, total, vat=None, breakdown=None, number="7001"):
    cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == org.id))
    if cp is None:
        cp = Counterparty(organization_id=org.id, name="Furnizor Test SRL", idno="1099000000011", vat_code="0123456")
        db.add(cp)
        db.flush()
    url = f"{base}/scanned-documents"
    content = base64.b64encode(f"%PDF-1.4 test {number}".encode()).decode()
    scan = client.post(url, json={"file_name": f"f{number}.pdf", "mime_type": "application/pdf", "content_base64": content}, headers=h).json()
    doc = db.get(Document, scan["id"])
    doc.type, doc.counterparty_id, doc.doc_number, doc.doc_date = DocumentType.invoice, cp.id, number, date(2026, 12, 5)
    doc.total_amount = Decimal(total)
    db.get(ScannedFile, doc.id).ai_fields = {"series": "EAA", "lines": lines, "vat_total": vat, "vat_breakdown": breakdown or []}
    db.flush()
    return url, scan["id"], doc


MIXED = [
    {"description": "Laptop Lenovo ThinkPad E14", "quantity": 1, "unit_price": 15000, "vat_rate": 20, "net_amount": 15000, "gross_amount": 18000},
    {"description": "Scaun ergonomic de birou", "quantity": 2, "unit_price": 1500, "vat_rate": 20, "net_amount": 3000, "gross_amount": 3600},
    {"description": "Hârtie A4 80 g/m², top 500 file", "quantity": 10, "unit_price": 80, "vat_rate": 20, "net_amount": 800, "gross_amount": 960},
    {"description": "Servicii de curățenie", "quantity": 1, "unit_price": 1000, "vat_rate": 20, "net_amount": 1000, "gross_amount": 1200},
]  # fmt: skip


def test_scan_fel_rand_si_nomenclator(client, db, ctx):
    user, org, acc, h, base = ctx
    url, sid, doc = _scan(client, db, base, h, org, MIXED, "23760.00", vat=3960)
    r = client.post(f"{url}/{sid}/to-invoice", headers=h, json={})
    assert r.status_code == 200, r.text
    out = r.json()
    assert [k["kind"] for k in out["kinds"]] == ["fixed_asset", "low_value_item", "material", "service"]
    assert all(k["reason"] for k in out["kinds"]) and not out["warnings"]
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    db.refresh(inv)
    lines = sorted(inv.lines, key=lambda x: x.position)
    assert [ln.line_kind for ln in lines] == [LineKind.fixed_asset, LineKind.low_value_item, LineKind.material, LineKind.service]
    # materialul a intrat în nomenclator pe contul 211; a doua factură cu același bun îl regăsește
    item = db.get(StockItem, lines[2].stock_item_id)
    assert item.name.startswith("Hârtie A4") and item.account_id == acc["211"].id
    url2, sid2, doc2 = _scan(client, db, base, h, org, [MIXED[2]], "960.00", number="7002")
    assert client.post(f"{url2}/{sid2}/to-invoice", headers=h).status_code == 200
    inv2 = db.scalar(select(Invoice).where(Invoice.document_id == doc2.id))
    db.refresh(inv2)
    assert inv2.lines[0].stock_item_id == item.id
    assert db.query(StockItem).filter_by(organization_id=org.id).count() == 1
    # o literă citită greșit — același bun; alt gramaj — bun nou
    typo = dict(MIXED[2], description="Hârtie A4 80 g/m², top 500 fille")
    other = dict(MIXED[2], description="Hârtie A4 90 g/m², top 500 file")
    url3, sid3, doc3 = _scan(client, db, base, h, org, [typo, other], "1920.00", number="7003")
    assert client.post(f"{url3}/{sid3}/to-invoice", headers=h).status_code == 200
    inv3 = db.scalar(select(Invoice).where(Invoice.document_id == doc3.id))
    db.refresh(inv3)
    ids = [ln.stock_item_id for ln in sorted(inv3.lines, key=lambda x: x.position)]
    assert ids[0] == item.id and ids[1] != item.id


def test_scan_un_rand_pe_cota_tva(client, db, ctx):
    """„7 000 cu TVA 8% și 5 000 cu TVA 20%” — câte un rând pe cotă, sumele cu TVA, fără nomenclator."""
    user, org, acc, h, base = ctx
    lines = [
        {"description": "Pâine", "quantity": 100, "unit_price": 40, "vat_rate": 8, "net_amount": 4000, "gross_amount": 4320},
        {"description": "Lapte", "quantity": 150, "unit_price": 20, "vat_rate": 8, "net_amount": 3000, "gross_amount": 3240},
        {"description": "Hârtie A4", "quantity": 50, "unit_price": 100, "vat_rate": 20, "net_amount": 5000, "gross_amount": 6000},
    ]  # fmt: skip
    url, sid, doc = _scan(client, db, base, h, org, lines, "13560.00", vat=1560)
    r = client.post(f"{url}/{sid}/to-invoice", headers=h, json={"group_by_vat": True})
    assert r.status_code == 200, r.text
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    db.refresh(inv)
    got = sorted((ln.vat_rate, ln.amount) for ln in inv.lines)
    assert got == [(Decimal("8.00"), Decimal("7560.00")), (Decimal("20.00"), Decimal("6000.00"))]
    assert all(ln.stock_item_id is None for ln in inv.lines)


class FakeLLM:
    def __init__(self, *replies):
        self.replies = list(replies)

    def complete(self, system, messages, tools):
        return self.replies.pop(0)


def _ask(client, org, h, *replies):
    app.dependency_overrides[llm_client] = lambda: FakeLLM(*replies)
    conv = client.post(f"/organizations/{org.id}/assistant/conversations", json={}, headers=h).json()["id"]
    r = client.post(f"/organizations/{org.id}/assistant/conversations/{conv}/messages", json={"content": "fă"}, headers=h)
    app.dependency_overrides.pop(llm_client, None)
    assert r.status_code == 200, r.text
    return r.json()


def test_asistentul_modifica_factura_doar_la_clic(client, db, ctx):
    user, org, acc, h, base = ctx
    url, sid, doc = _scan(client, db, base, h, org, MIXED[2:], "2160.00")
    assert client.post(f"{url}/{sid}/to-invoice", headers=h).status_code == 200
    msg = _ask(client, org, h,
               LLMReply(tool_calls=[ToolCall("a", "propose_invoice_change", {"document_id": str(doc.id), "lines": [
                   {"position": 1, "quantity": 20}, {"position": 2, "kind": "materiale"}]})]),
               LLMReply(text="Am pregătit modificarea; apăsați „Aplică”."))  # fmt: skip
    action = next(c["action"] for c in msg["tool_calls"] if "action" in c)
    assert action["status"] == "pending" and "cantitatea: 10 → 20" in action["summary"] and "1920" in action["summary"]
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    db.refresh(inv)
    assert sorted(inv.lines, key=lambda x: x.position)[0].quantity == Decimal("10")  # încă neschimbat
    r = client.post(f"/organizations/{org.id}/assistant/messages/{msg['id']}/actions/{action['id']}/apply", headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    lines = sorted(inv.lines, key=lambda x: x.position)
    assert lines[0].quantity == Decimal("20") and lines[0].amount == Decimal("1920.00")
    assert lines[1].line_kind == LineKind.material
    assert db.get(Document, doc.id).total_amount == Decimal("3120.00")
    # a doua oară nu se mai aplică
    again = client.post(f"/organizations/{org.id}/assistant/messages/{msg['id']}/actions/{action['id']}/apply", headers=h)
    assert again.status_code == 409


def test_asistentul_refuza_factura_inregistrata_si_cota_tva_inexistenta(client, db, ctx):
    user, org, acc, h, base = ctx
    url, sid, doc = _scan(client, db, base, h, org, MIXED[3:], "1200.00")
    assert client.post(f"{url}/{sid}/to-invoice", headers=h).status_code == 200
    msg = _ask(client, org, h,
               LLMReply(tool_calls=[ToolCall("a", "propose_invoice_change", {"document_id": str(doc.id), "lines": [{"position": 1, "vat_rate": 19}]})]),
               LLMReply(text="Cota 19% nu există."))  # fmt: skip
    assert not any("action" in c for c in msg["tool_calls"])


def test_asistentul_schimba_interfata_si_pragul(client, db, ctx):
    user, org, acc, h, base = ctx
    msg = _ask(client, org, h,
               LLMReply(tool_calls=[ToolCall("a", "propose_ui_change", {"accent": "verde", "buttons": "dreapta"}),
                                    ToolCall("b", "propose_setting_change", {"setting": "fixed_asset_threshold", "value": 6000})]),
               LLMReply(text="Gata de aplicat."))  # fmt: skip
    acts = [c["action"] for c in msg["tool_calls"] if "action" in c]
    assert len(acts) == 2
    r = client.post(f"/organizations/{org.id}/assistant/messages/{msg['id']}/actions/{acts[0]['id']}/apply", headers=h)
    assert r.status_code == 200 and r.json()["reload"] == "ui" and r.json()["ui"] == {"accent": "#2f855a", "buttons": "dreapta"}
    prefs = client.get(f"/organizations/{org.id}/prefs?scope=general", headers=h).json()
    assert {"scope": "general", "key": "ui", "value": {"accent": "#2f855a", "buttons": "dreapta"}} in prefs
    assert client.post(f"/organizations/{org.id}/assistant/messages/{msg['id']}/actions/{acts[1]['id']}/apply", headers=h).status_code == 200
    from app.verifications.settings import load_config

    db.expire_all()
    assert load_config(db, org.id).fixed_asset_threshold == Decimal("6000")
    # culoare necunoscută → fără propunere
    bad = _ask(client, org, h, LLMReply(tool_calls=[ToolCall("a", "propose_ui_change", {"accent": "curcubeu"})]), LLMReply(text="nu"))
    assert not any("action" in c for c in bad["tool_calls"])


def test_noutate_fiscala_acceptata_schimba_cota(client, db, ctx, monkeypatch):
    user, org, acc, h, base = ctx
    from app.taxes import news

    item = {"title": "Scutirea personală 2028 (test)", "summary": "Scutirea personală anuală crește de la 1 ianuarie 2028.",
            "category": "salarii", "effective_from": "2028-01-01", "source_url": "https://sfs.md/test", "source_title": "SFS",
            "rates": [{"code": "PERSONAL_EXEMPTION_YEAR", "applies_to": "cim", "value": 31000, "valid_from": "2028-01-01"},
                      {"code": "COD_INVENTAT", "value": 5, "valid_from": "2028-01-01"}]}  # fmt: skip
    monkeypatch.setattr(news, "search", lambda db, q=None, **k: ([item], []))
    if not db.scalar(select(TaxRate).where(TaxRate.code == "PERSONAL_EXEMPTION_YEAR")):
        from app.core.enums import ContractType

        db.add(TaxRate(code="PERSONAL_EXEMPTION_YEAR", applies_to=ContractType.cim, value=Decimal("29700"), valid_from=date(2024, 1, 1)))
        db.flush()
    r = client.post(f"{base}/legal-updates/scan", headers=h, json={})
    assert r.status_code == 200 and r.json()["new"] == 1
    assert client.post(f"{base}/legal-updates/scan", headers=h, json={}).json()["new"] == 0  # aceeași noutate nu se dublează
    [upd] = client.get(f"{base}/legal-updates", headers=h).json()
    assert [p["code"] for p in upd["proposed"]] == ["PERSONAL_EXEMPTION_YEAR"]  # codul inventat s-a scos
    r = client.post(f"{base}/legal-updates/{upd['id']}/accept", headers=h)
    assert r.status_code == 200, r.text
    rates = db.scalars(select(TaxRate).where(TaxRate.code == "PERSONAL_EXEMPTION_YEAR").order_by(TaxRate.valid_from)).all()
    assert rates[-1].value == Decimal("31000") and rates[-1].valid_from == date(2028, 1, 1) and rates[-1].legal_update_id
    assert rates[-2].valid_to == date(2027, 12, 31)
    assert db.get(LegalUpdate, rates[-1].legal_update_id).status == "accepted"
    assert client.get(f"{base}/legal-updates", headers=h).json() == []


def test_pragul_exact_si_cota_fara_tip_contract(db):
    from app.ai.classify import FIXED_ASSET, LOW_VALUE, classify
    from app.core.enums import ContractType
    from app.taxes.news import clean_rates

    # Codul fiscal art. 26¹: mijloc fix = valoarea unitară MAI MARE de 12 000 lei
    assert classify("Laptop Dell", Decimal("12000")).kind == LOW_VALUE
    assert classify("Laptop Dell", Decimal("12000.01")).kind == FIXED_ASSET
    if not db.scalar(select(TaxRate).where(TaxRate.code == "PERSONAL_EXEMPTION_YEAR")):
        db.add(TaxRate(code="PERSONAL_EXEMPTION_YEAR", applies_to=ContractType.cim, value=Decimal("29700"), valid_from=date(2024, 1, 1)))
        db.flush()
    # modelul n-a spus tipul contractului: codul are o singură variantă (cim) — se ia aceea, nu un rând nou fără tip
    [r] = clean_rates(db, [{"code": "PERSONAL_EXEMPTION_YEAR", "value": 31000, "valid_from": "2027-01-01"}])
    assert r["applies_to"] == "cim" and r["current"] is not None


def test_scan_se_inregistreaza_pe_conturile_felului(client, db, ctx):
    from app.core.enums import EntityType

    user, org, acc, h, base = ctx
    org.entity_type, org.vat_payer_from = EntityType.srl, date(2020, 1, 1)
    db.flush()
    url, sid, doc = _scan(client, db, base, h, org, MIXED, "23760.00", vat=3960)
    assert client.post(f"{url}/{sid}/to-invoice", headers=h).status_code == 200
    r = client.post(f"{base}/invoices/{doc.id}/preview", headers=h)
    assert r.status_code == 200, r.text
    debits = {e["debit_account"] for e in r.json()}
    # MF cumpărat intră în investiții (121.3), se dă în exploatare cu actul; OMVSD, materiale, serviciu
    assert {"121", "213", "211", "713"} <= {d.split(".")[0] for d in debits} and "123" not in {d.split(".")[0] for d in debits}
    lines = client.get(f"{url}/{sid}/invoice-lines", headers=h).json()["rows"]
    fa = next(x for x in lines if x["kind"] == "fixed_asset")
    assert fa["in_use"] is False
    # bifat „dat în exploatare acum”: direct pe 123
    r = client.post(f"{url}/{sid}/invoice-line-kind", json={"line": fa["line"], "kind": "fixed_asset", "in_use": True}, headers=h)
    assert r.status_code == 200 and r.json()["in_use"] is True
    debits = {e["debit_account"].split(".")[0] for e in client.post(f"{base}/invoices/{doc.id}/preview", headers=h).json()}
    assert "123" in debits and "121" not in debits


def test_noutati_fara_cautare_google_citeste_fluxul_oficial(db, monkeypatch):
    """Căutarea Google prin Gemini e la limită (cheia gratuită): se citesc publicațiile Ministerului Finanțelor; dacă
    nici rezumatul nu se poate face, rămân publicațiile fiscale alese după titlu."""
    import httpx

    from app.taxes import news

    monkeypatch.setattr(news, "get_settings", lambda: type("S", (), {"gemini_api_key": "k", "gemini_model": "m"})())
    rss = ("<rss><channel>"
           "<item><title>Modificări la Codul fiscal pentru 2027</title><link>https://mf.gov.md/ro/content/a</link>"
           "<pubDate>Fri, 18 Dec 2026</pubDate></item>"
           "<item><title>Comunicat privind rezultatele licitației</title><link>https://mf.gov.md/ro/content/b</link></item>"
           "</channel></rss>")  # fmt: skip
    page = "<html><title>Modificări la Codul fiscal pentru 2027</title><p>Modificări la Codul fiscal pentru 2027 Cota X crește. Se aplică din ianuarie.</p></html>"

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "mf.gov.md":
            return httpx.Response(200, content=rss.encode()) if req.url.path.endswith("rss.xml") else httpx.Response(200, text=page)
        return httpx.Response(429, json={"error": {"details": [{"violations": [{"quotaId": "PerDay"}]}]}})

    items, sources = news.search(db, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert [i["title"] for i in items] == ["Modificări la Codul fiscal pentru 2027"]
    assert "Cota X crește" in items[0]["summary"] and items[0]["rates"] == []
    assert len(sources) == 2

    # rezumatul Gemini (fără căutare) când modelul răspunde
    def handler2(req: httpx.Request) -> httpx.Response:
        if req.url.host == "mf.gov.md":
            return handler(req)
        if b"google_search" in req.content:
            return httpx.Response(429, json={})
        txt = '[{"title": "Codul fiscal 2027", "summary": "Cota X crește din ianuarie.", "category": "altele", "rates": []}]'
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": txt}]}}]})

    items, _ = news.search(db, http=httpx.Client(transport=httpx.MockTransport(handler2)))
    assert items[0]["title"] == "Codul fiscal 2027"


def test_noutatea_rezumata_de_ai_inlocuieste_rezumatul_automat(db):
    from app.taxes import news

    url = "https://mf.gov.md/ro/content/test-unic-rezumat"
    news.store(db, news.keyword_items([{"title": "Codul fiscal: modificări", "text": "Text. Mai mult.", "url": url}]), None)
    news.store(db, [{"title": "Modificări la Codul fiscal", "summary": "Rezumat AI.", "category": "tva", "source_url": url}], None)
    rows = db.scalars(select(LegalUpdate).where(LegalUpdate.source_url == url)).all()
    assert [(r.title, r.summary, r.category) for r in rows] == [("Modificări la Codul fiscal", "Rezumat AI.", "tva")]


def test_propunerea_arata_doar_ce_se_schimba(client, db, ctx):
    user, org, acc, h, base = ctx
    url, sid, doc = _scan(client, db, base, h, org, MIXED[2:], "2160.00")
    client.post(f"{url}/{sid}/to-invoice", headers=h)
    ln = client.get(f"{base}/invoices/{doc.id}", headers=h).json()["lines"][0]
    # AI-ul retrimite rândul întreg, cu o singură schimbare (cantitatea)
    full = {"position": 1, "description": ln["description"], "quantity": 20, "vat_rate": ln["vat_rate"], "kind": ln["line_kind"]}
    msg = _ask(client, org, h, LLMReply(tool_calls=[ToolCall("a", "propose_invoice_change", {"document_id": str(doc.id), "lines": [full]})]),
               LLMReply(text="Gata."))  # fmt: skip
    summary = next(c["action"] for c in msg["tool_calls"] if "action" in c)["summary"]
    assert "cantitatea: 10 → 20" in summary and "cota TVA" not in summary and "felul" not in summary and "denumirea" not in summary, summary


def test_legarea_de_nomenclator_cu_ambalaj_se_tine_minte(client, db, ctx):
    """Ca la serviciile de scanare: alternativele cu procent, alegerea dintr-un clic, 1 bax = 12 buc (suma aceeași),
    iar factura următoare a furnizorului se leagă singură."""
    from app.catalogs.models import Account

    user, org, acc, h, base = ctx
    a211 = db.scalar(select(Account.id).where(Account.organization_id == org.id, Account.code == "211"))
    apa = StockItem(organization_id=org.id, code="M001", name="Apă plată 0,5 l", unit="buc", account_id=a211, item_kind="material")
    db.add(apa)
    db.flush()
    line = [{"description": "APĂ plată bax 12x0.5L", "quantity": 2, "unit": "bax", "unit_price": 145.20, "vat_rate": 0,
             "net_amount": 290.40, "gross_amount": 290.40}]  # fmt: skip
    url, sid, doc = _scan(client, db, base, h, org, line, "290.40", number="8101")
    r = client.post(f"{url}/{sid}/to-invoice", headers=h).json()
    row = r["kinds"][0]
    assert row["matched_by"] == "nou" and row["item"]["name"] == "APĂ plată bax 12x0.5L"
    assert any(c["name"] == "Apă plată 0,5 l" for c in row["candidates"])
    auto_id = row["item"]["id"]

    m = client.post(f"{url}/{sid}/match", json={"line": 0, "stock_item_id": str(apa.id), "factor": 12}, headers=h)
    assert m.status_code == 200, m.text
    assert Decimal(m.json()["quantity"]) == 24 and Decimal(m.json()["unit_price"]) == Decimal("12.1")
    db.expire_all()
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    assert inv.lines[0].stock_item_id == apa.id and inv.lines[0].amount == Decimal("290.40") and inv.lines[0].unit == "buc"
    assert db.get(StockItem, uuid_(auto_id)).is_active is False  # bunul adăugat automat și nefolosit iese din nomenclator
    # „Leagă” apăsat din nou (×12), apoi ×6, apoi ×1: mereu față de factură (2 bax), nu peste legarea anterioară
    for factor, qty in ((12, 24), (6, 12), (1, 2)):
        m = client.post(f"{url}/{sid}/match", json={"line": 0, "stock_item_id": str(apa.id), "factor": factor}, headers=h)
        assert Decimal(m.json()["quantity"]) == qty, (factor, m.json())
    client.post(f"{url}/{sid}/match", json={"line": 0, "stock_item_id": str(apa.id), "factor": 12}, headers=h)
    assert client.get(f"{url}/{sid}/invoice-lines", headers=h).json()["rows"][0]["factor"] == "12"

    # factura următoare de la același furnizor: aceeași denumire → același bun, în bucăți
    url, sid2, doc2 = _scan(client, db, base, h, org, line, "290.40", number="8102")
    r2 = client.post(f"{url}/{sid2}/to-invoice", headers=h).json()
    assert r2["kinds"][0]["matched_by"] == "regula" and r2["kinds"][0]["item"]["id"] == str(apa.id)
    db.expire_all()
    l2 = db.scalar(select(Invoice).where(Invoice.document_id == doc2.id)).lines[0]
    assert l2.quantity == Decimal("24") and l2.amount == Decimal("290.40")
    # rândurile facturii deja create (legarea se poate schimba și mai târziu)
    rows = client.get(f"{url}/{sid2}/invoice-lines", headers=h).json()["rows"]
    assert rows[0]["item"]["id"] == str(apa.id) and rows[0]["vat_rate"] == "0"
    # căutarea în nomenclator pentru legare
    found = client.get(f"{url}/{sid2}/items", params={"q": "apa plata"}, headers=h).json()
    assert found[0]["name"] == "Apă plată 0,5 l"


def uuid_(s):
    import uuid

    return uuid.UUID(s)


HORECA = [
    {"description": "Grill contact Empero EMP.101", "quantity": 1, "unit_price": 7166.67, "vat_rate": 20, "net_amount": 7166.67, "gross_amount": 8600, "kind": "goods"},
    {"description": "Blender FIMAR BL-020", "quantity": 1, "unit_price": 4174.17, "vat_rate": 20, "net_amount": 4174.17, "gross_amount": 5009, "kind": "goods"},
    {"description": "Boneta congelator Ugur IZMIR UMD1850", "quantity": 1, "unit_price": 26625, "vat_rate": 20, "net_amount": 26625, "gross_amount": 31950, "kind": "goods"},
]  # fmt: skip


def test_felul_la_verificare_se_propune_si_se_alege(client, db, ctx):
    """Echipamentul cumpărat câte o bucată: OMVSD sub prag, mijloc fix peste prag (nu mărfuri, cum citise AI-ul);
    contabilul schimbă felul înainte de „Creează factura” și alegerea intră în factură."""
    user, org, acc, h, base = ctx
    url, sid, doc = _scan(client, db, base, h, org, HORECA, "45559.00", vat=7593.17)
    kinds = client.get(f"{url}/{sid}/line-kinds", headers=h).json()["lines"]
    assert [k["kind"] for k in kinds] == ["low_value_item", "low_value_item", "fixed_asset"]
    assert all(k["reason"] for k in kinds) and not any(k["chosen"] for k in kinds)
    assert kinds[0]["account"] == "213" and kinds[2]["account"] == "123"
    kinds = client.post(f"{url}/{sid}/line-kind", headers=h, json={"index": 1, "kind": "goods"}).json()["lines"]
    assert kinds[1]["kind"] == "goods" and kinds[1]["chosen"]
    # bife: mai multe rânduri odată, cu gruparea pe fel și cotă
    pv = client.post(f"{url}/{sid}/line-kind", headers=h, json={"indexes": [0, 1], "kind": "goods", "group": "kind"}).json()
    assert [k["kind"] for k in pv["lines"]] == ["goods", "goods", "fixed_asset"]
    assert len(pv["grouped"]) == 2 and {g["kind"] for g in pv["grouped"]} == {"goods", "fixed_asset"}
    client.post(f"{url}/{sid}/line-kind", headers=h, json={"index": 0, "kind": "low_value_item"})
    assert client.post(f"{url}/{sid}/line-kind", headers=h, json={"index": 1, "kind": "x"}).status_code == 422
    r = client.post(f"{url}/{sid}/to-invoice", headers=h, json={})
    assert r.status_code in (200, 201), r.text
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    assert [ln.line_kind for ln in inv.lines] == [LineKind.low_value_item, LineKind.goods, LineKind.fixed_asset]


def test_felul_se_schimba_si_dupa_creare_pana_la_inregistrare(client, db, ctx):
    """Pe factura creată: „materiale” → OMVSD scoate bunul adăugat automat; înapoi la mărfuri îl leagă din nou."""
    user, org, acc, h, base = ctx
    lines = [{"description": "Hârtie A4 80 g/m², top 500 file", "quantity": 10, "unit_price": 80, "vat_rate": 20,
              "net_amount": 800, "gross_amount": 960}]  # fmt: skip
    url, sid, doc = _scan(client, db, base, h, org, lines, "960.00", vat=160)
    assert client.post(f"{url}/{sid}/to-invoice", headers=h, json={}).status_code in (200, 201)
    r = client.post(f"{url}/{sid}/invoice-line-kind", headers=h, json={"line": 0, "kind": "low_value_item"})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "low_value_item" and "item" not in r.json()
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    db.refresh(inv.lines[0])
    assert inv.lines[0].line_kind == LineKind.low_value_item and inv.lines[0].stock_item_id is None
    r = client.post(f"{url}/{sid}/invoice-line-kind", headers=h, json={"line": 0, "kind": "goods"}).json()
    assert r["item"]["name"].startswith("Hârtie")
    assert client.post(f"{url}/{sid}/invoice-line-kind", headers=h, json={"line": 0, "kind": "nu"}).status_code == 422


def test_planul_comun_grupeaza_pe_fel_sau_pe_cota(client, db, ctx):
    """Firma cu magazin și fast-food: mărfurile și materialele separat (pe fel) sau împreună (pe cotă TVA)."""
    user, org, acc, h, base = ctx
    rows = [{"name": "Ciocolată Alpen Gold 90 g", "quantity": "20", "unit_price": "15", "vat_rate": "20", "net": "300", "total": "360"},
            {"name": "Detergent vase 1 l", "quantity": "2", "unit_price": "40", "vat_rate": "20", "net": "80", "total": "96"},
            {"name": "Pâine albă", "quantity": "10", "unit_price": "9.26", "vat_rate": "8", "net": "92.59", "total": "100"}]  # fmt: skip
    r = client.post(f"{base}/invoice-plan", headers=h, json={"rows": rows, "group": "kind", "kinds": {"0": "goods", "2": "goods"}})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert [x["kind"] for x in pv["lines"]] == ["goods", "material", "goods"] and pv["lines"][0]["chosen"]
    assert len(pv["grouped"]) == 3  # mărfuri 8%, mărfuri 20%, materiale 20%
    pv = client.post(f"{base}/invoice-plan", headers=h, json={"rows": rows, "group": "vat", "kinds": {"0": "goods", "2": "goods"}}).json()
    assert len(pv["grouped"]) == 2 and sum(Decimal(g["amount"]) for g in pv["grouped"]) == Decimal("556")


def test_alegerea_contabilului_bate_nomenclatorul_si_contul_urmeaza_felul(client, db, ctx):
    """Bunul există în nomenclator pe 211; contabilul alege mărfuri: rândul rămâne mărfuri și se înregistrează pe 217."""
    from app.catalogs.models import Account

    user, org, acc, h, base = ctx
    a211 = db.scalar(select(Account).where(Account.organization_id == org.id, Account.code == "211"))
    db.add(StockItem(organization_id=org.id, code="M1", name="Detergent vase 1 l", unit="buc", account_id=a211.id))
    db.flush()
    lines = [{"description": "Detergent vase 1 l", "quantity": 10, "unit_price": 40, "vat_rate": 20, "net_amount": 400,
              "gross_amount": 480}]  # fmt: skip
    url, sid, doc = _scan(client, db, base, h, org, lines, "480.00", vat=80)
    pv = client.post(f"{url}/{sid}/line-kind", headers=h, json={"index": 0, "kind": "goods"}).json()
    assert pv["lines"][0]["kind"] == "goods" and pv["lines"][0]["account"] == "217"
    assert client.post(f"{url}/{sid}/to-invoice", headers=h, json={}).status_code in (200, 201)
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    ln = inv.lines[0]
    assert ln.line_kind == LineKind.goods and ln.stock_item_id is not None
    assert db.get(Account, ln.account_id).code == "217"


def test_magazin_si_fast_food_alimentele_de_verificat():
    from app.ai.classify import classify

    d = classify("Crenvurști de porc 1 kg", Decimal("80"), trade=True, catering=True, quantity=Decimal(5), has_quantity=True)
    assert d.kind == "goods" and d.confidence == "medium"
    assert classify("Crenvurști de porc 1 kg", Decimal("80"), catering=True).kind == "material"
    assert classify("Crenvurști de porc 1 kg", Decimal("80"), trade=True).confidence == "high"
