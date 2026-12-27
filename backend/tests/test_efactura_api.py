"""e-Factura: formatul XML al SIA (Documents/Document) și clientul API (SOAP, UsernameToken), cu răspunsuri simulate."""

from datetime import date
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.autopost.models import PostingRule
from app.catalogs.models import Counterparty
from app.core.crypto import encrypt
from app.documents.models import Document, Invoice
from app.efactura import sfs
from app.efactura.api import EfacturaApiError, EfacturaClient
from app.efactura.models import EfacturaApiSettings, EfacturaMessage
from app.efactura.sync import run_for
from tests.conftest import auth_headers, make_accounts, make_org, make_user

SFS_XML = """<Documents><Document><SupplierInfo>
<DeliveryDate>2026-12-03T00:00:00.000Z</DeliveryDate>
<Supplier IDNO="1002600000052"><BankAccount Account="22241410046" /></Supplier>
<Buyer IDNO="1012620000000" />
<Merchandises>
 <Row Code="1" Name="Servicii internet" UnitOfMeasure="lună" Quantity="1" UnitPriceWithoutTVA="1000.00"
      TotalPriceWithoutTVA="1000.00" TVA="20" TotalTVA="200.00" TotalPrice="1200.00" />
 <Row Code="2" Name="Telefonie" UnitOfMeasure="buc" Quantity="2" UnitPriceWithoutTVA="150.00"
      TotalPriceWithoutTVA="300.00" TVA="20" TotalTVA="60.00" TotalPrice="360.00" />
</Merchandises></SupplierInfo><AdditionalInformation><id>X-1</id></AdditionalInformation></Document></Documents>"""


def test_formatul_sfs_citire_si_scriere():
    [inv] = sfs.parse(SFS_XML, "EAA", "1234567")
    assert inv.supplier_idno == "1002600000052" and inv.delivery_date == date(2026, 12, 3)
    assert inv.total == Decimal("1560.00") and inv.rows[1].quantity == 2 and inv.external_id == "X-1"
    again = sfs.parse(sfs.build([inv], supplier_account="22241410046"), "EAA", "1234567")[0]
    assert again.total == inv.total and again.rows[0].vat_rate == 20
    with pytest.raises(sfs.SfsFormatError):
        sfs.parse("<Documents><Document/></Documents>")


def _soap(op: str, inner: str) -> bytes:
    return (f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><{op}Response xmlns="http://tempuri.org/">'
            f'<{op}Result xmlns:a="urn:x">{inner}</{op}Result></{op}Response></s:Body></s:Envelope>').encode()


def _transport(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        calls.append((request.headers["SOAPAction"], body))
        assert "<o:Username>api-user</o:Username>" in body and "PasswordText" in body
        if "SearchInvoices" in request.headers["SOAPAction"]:
            assert "<d:ActorRole>2</d:ActorRole>" in body
            return httpx.Response(200, content=_soap("SearchInvoices",
                "<a:Status>2</a:Status><a:Results><a:Invoice><a:Seria>EAA</a:Seria><a:Number>1234567</a:Number>"
                "<a:InvoiceStatus>3</a:InvoiceStatus></a:Invoice><a:Invoice><a:Seria>EAB</a:Seria><a:Number>1</a:Number>"
                "<a:InvoiceStatus>0</a:InvoiceStatus></a:Invoice></a:Results>"))
        if "GetInvoicesBySeriaNumber" in request.headers["SOAPAction"]:
            from xml.sax.saxutils import escape
            return httpx.Response(200, content=_soap("GetInvoicesBySeriaNumber",
                f"<a:Status>2</a:Status><a:Results><a:XmlInvoice><a:XML>{escape(SFS_XML)}</a:XML><a:Seria>EAA</a:Seria>"
                "<a:Number>1234567</a:Number><a:InvoiceStatus>3</a:InvoiceStatus></a:XmlInvoice></a:Results>"))
        return httpx.Response(500, content=b'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>'
                                           b"<faultstring>AuthenticationFailedException</faultstring></s:Fault></s:Body></s:Envelope>")
    return httpx.MockTransport(handler)


def test_preluarea_zilnica_importa_si_aplica_regula(db, client):
    user = make_user(db, "ef@test.md")
    org = make_org(db, user, "AO E")
    org.idno = "1012620000000"  # cumpărătorul de pe factură
    acc = make_accounts(db, org, "713", "521")
    cp = Counterparty(organization_id=org.id, name="Moldtelecom SA", idno="1002600000052")
    db.add(cp)
    db.flush()
    db.add(PostingRule(organization_id=org.id, counterparty_id=cp.id, account_id=acc["713"].id, created_by=user.id))
    s = EfacturaApiSettings(organization_id=org.id, username="api-user", password_enc=encrypt("secret"))
    db.add(s)
    db.flush()
    calls = []
    res = run_for(db, s, today=date(2026, 12, 8), http=httpx.Client(transport=_transport(calls)))
    assert (res.found, res.imported, res.errors) == (1, 1, [])  # ciorna (status 0) nu se preia
    msg = db.scalar(select(EfacturaMessage).where(EfacturaMessage.organization_id == org.id))
    doc = db.get(Document, msg.document_id)
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    assert doc.doc_number == "1234567" and db.scalar(select(Invoice.series).where(Invoice.document_id == doc.id)) == "EAA" and doc.total_amount == Decimal("1560.00")
    assert {ln.account_id for ln in inv.lines} == {acc["713"].id}
    assert s.synced_until == date(2026, 12, 8) and s.last_status == "ok"
    # a doua rulare nu dublează
    res = run_for(db, s, today=date(2026, 12, 9), http=httpx.Client(transport=_transport(calls)))
    assert res.imported == 0 and res.skipped == 1
    h = auth_headers(user)
    out = client.get(f"/organizations/{org.id}/efactura/api-settings", headers=h).json()
    assert out["configured"] and out["username"] == "api-user" and "password" not in str(out).lower()


def test_eroare_de_autentificare():
    c = EfacturaClient("api-user", "gresit", http=httpx.Client(transport=_transport([])))
    with pytest.raises(EfacturaApiError, match="Autentificarea"):
        c.post_invoices("<Documents/>")


def test_formatul_cererii_ca_serviciul_sfs():
    from app.efactura.api import PROD_URL, EfacturaClient

    c = EfacturaClient("utilizator", "parola", "https://api-test.fisc.md/Service.svc")
    assert c.url == PROD_URL == "https://efactura-api.sfs.md/Service.svc"
    env = c.envelope("SearchInvoices", {"RequestId": "r1", "ActorRole": 2, "Parameters": {}})
    assert "AX.EFactura.Model.ApiModel" in env and "<u:Timestamp" in env and "<o:Username>utilizator</o:Username>" in env
    assert env.index("<d:RequestId>") < env.index("<d:ActorRole>")


def _transport_role(role: int):
    def handler(request: httpx.Request) -> httpx.Response:
        body, action = request.content.decode(), request.headers["SOAPAction"]
        if "SearchInvoices" in action:
            assert f"<d:ActorRole>{role}</d:ActorRole>" in body and ("<d:IssuedOn>" in body or "<d:InvoiceStatus>1<" in body)
            return httpx.Response(200, content=_soap("SearchInvoices",
                "<a:Status>2</a:Status><a:Results><a:Invoice><a:Seria>EAA</a:Seria><a:Number>1234567</a:Number>"
                "<a:InvoiceStatus>3</a:InvoiceStatus></a:Invoice></a:Results>"))
        from xml.sax.saxutils import escape
        return httpx.Response(200, content=_soap("GetInvoicesBySeriaNumber",
            f"<a:Status>2</a:Status><a:Results><a:XmlInvoice><a:XML>{escape(SFS_XML)}</a:XML><a:Seria>EAA</a:Seria>"
            "<a:Number>1234567</a:Number><a:InvoiceStatus>3</a:InvoiceStatus></a:XmlInvoice></a:Results>"))
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("role,code,idno", [("buyer", 2, "1012620000000"), ("supplier", 1, "1002600000052")])
def test_facturile_din_portal_lista_si_preluarea(db, client, monkeypatch, role, code, idno):
    import app.efactura.sync as sync_mod

    user = make_user(db, f"rem-{role}@test.md")
    org = make_org(db, user, f"Firma {role}")
    make_accounts(db, org, "211", "221", "521", "534", "611", "713")
    org.idno, org.vat_payer_from = idno, date(2020, 1, 1)
    db.add(EfacturaApiSettings(organization_id=org.id, username="api-user", password_enc=encrypt("secret")))
    db.flush()
    monkeypatch.setattr(sync_mod, "client_for", lambda s, http=None: EfacturaClient("api-user", "secret", http=httpx.Client(transport=_transport_role(code))))
    h, base = auth_headers(user), f"/organizations/{org.id}/efactura/remote"
    period = {"role": role, "date_from": "2026-01-01", "date_to": "2026-12-31"}
    out = client.post(base, json=period, headers=h).json()
    [row] = out["rows"]
    assert row["full"] == "EAA1234567" and row["total"] == "1560.00" and len(row["rows"]) == 2
    assert not row["imported"] and not row["other_company"] and out["warning"] is None
    if role == "buyer":  # felul rândurilor ca la scanare, cu ce e de verificat
        assert [x["kind"] for x in row["plan"]] == ["service", "service"] and row["unsure"] == 0
    choices = {"EAA|1234567": {"group": "vat", "kinds": {"1": "service"}}}
    r = client.post(f"{base}/import", json={**period, "items": ["EAA|1234567"], "choices": choices}, headers=h).json()
    assert r["imported"] == 1, r
    if role == "buyer":  # grupate pe cota TVA: un singur rând de servicii 20%
        from app.documents.models import Invoice

        inv = db.scalars(select(Invoice).join(Document, Document.id == Invoice.document_id).where(Document.organization_id == org.id)).first()
        assert len(inv.lines) == 1 and inv.lines[0].amount == Decimal("1560.00") and inv.lines[0].line_kind.value == "service"
    assert client.post(base, json=period, headers=h).json()["rows"][0]["imported"]
    again = client.post(f"{base}/import", json={**period, "items": ["EAA|1234567"]}, headers=h).json()
    assert again["imported"] == 0 and again["skipped"] == 1
    # baza altei firme: avertisment clar
    org.idno = "1099000000099"
    db.flush()
    assert "IDNO" in client.post(base, json=period, headers=h).json()["warning"]


def test_prima_preluare_si_firma_straina(db, client):
    """Setările vechi cu `synced_until` = azi dar fără nicio factură: se caută 12 luni; factura altei firme nu intră."""
    user = make_user(db, "ef2@test.md")
    org = make_org(db, user, "AO E2")
    make_accounts(db, org, "713", "521")
    s = EfacturaApiSettings(organization_id=org.id, username="api-user", password_enc=encrypt("secret"), synced_until=date(2026, 12, 8))
    db.add(s)
    org.idno = "1099000000011"  # alt cumpărător decât cel de pe factură
    db.flush()
    seen = []
    res = run_for(db, s, today=date(2026, 12, 9), http=httpx.Client(transport=_transport(seen)))
    assert "<d:StartDate>2025-12-09" in seen[0][1]
    assert res.imported == 0 and "IDNO" in res.errors[0]
    org.idno = "1012620000000"
    db.flush()
    assert run_for(db, s, today=date(2026, 12, 9), http=httpx.Client(transport=_transport(seen))).imported == 1


def test_cautarea_pe_statute_eroare_partiala_si_diagnostic(db, client, monkeypatch):
    """Facturile vin din statutul „Acceptat”; eroarea la „Arhivat” nu pierde lista, ci o marchează incompletă.
    Când nu vine nimic, `diagnostic` are răspunsul brut (fără parolă) și fiecare încercare."""
    import app.efactura.sync as sync_mod
    from xml.sax.saxutils import escape

    mode = {"empty": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body, action = request.content.decode(), request.headers["SOAPAction"]
        if "SearchInvoices" in action:
            if "<d:InvoiceStatus>6</d:InvoiceStatus>" in body:
                return httpx.Response(500, content=b"<s:Envelope><s:Body><s:Fault><faultstring>busy</faultstring></s:Fault></s:Body></s:Envelope>")
            if mode["empty"] or "<d:InvoiceStatus>3</d:InvoiceStatus>" not in body:
                return httpx.Response(200, content=_soap("SearchInvoices", "<a:Status>2</a:Status><a:Results />"))
            return httpx.Response(200, content=_soap("SearchInvoices",
                "<a:Status>2</a:Status><a:Results><a:Invoice><a:Seria>EAA</a:Seria><a:Number>1234567</a:Number>"
                "<a:InvoiceStatus>3</a:InvoiceStatus></a:Invoice></a:Results>"))  # fmt: skip
        return httpx.Response(200, content=_soap("GetInvoicesBySeriaNumber",
            f"<a:Status>2</a:Status><a:Results><a:XmlInvoice><a:XML>{escape(SFS_XML)}</a:XML><a:Seria>EAA</a:Seria>"
            "<a:Number>1234567</a:Number><a:InvoiceStatus>3</a:InvoiceStatus></a:XmlInvoice></a:Results>"))  # fmt: skip

    user = make_user(db, "rem-alt@test.md")
    org = make_org(db, user, "Firma alt")
    make_accounts(db, org, "211", "521", "534", "713")
    org.idno = "1012620000000"
    db.add(EfacturaApiSettings(organization_id=org.id, username="api-user", password_enc=encrypt("secret")))
    db.flush()
    monkeypatch.setattr(sync_mod, "client_for", lambda s, http=None: EfacturaClient(
        "api-user", "secret", http=httpx.Client(transport=httpx.MockTransport(handler))))  # fmt: skip
    h, base = auth_headers(user), f"/organizations/{org.id}/efactura/remote"
    period = {"role": "buyer", "date_from": "2026-01-01", "date_to": "2026-12-31"}
    out = client.post(base, json=period, headers=h).json()
    assert [r["full"] for r in out["rows"]] == ["EAA1234567"] and out["diagnostic"] is None
    assert "Arhivat" in out["incomplete"]
    mode["empty"] = True
    out = client.post(base, json=period, headers=h).json()
    d = out["diagnostic"]
    assert out["rows"] == [] and d["operation"] == "SearchInvoices" and "secret" not in str(d)
    tried = {(a["status"], a["dated"]): a for a in d["attempts"]}
    assert tried[(3, True)]["count"] == 0 and tried[(6, True)]["error"] and (1, False) in tried


def test_cautarea_trimite_statutul_pentru_fiecare_stare():
    """În SIA statutul lipsă înseamnă 0 (Draft): căutarea se face pe fiecare statut, rezultatele fără dubluri."""
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        sent.append(body)
        rows = ("<a:Invoice><a:Seria>EBP</a:Seria><a:Number>000685705</a:Number><a:InvoiceStatus>3</a:InvoiceStatus></a:Invoice>"
                if "<d:InvoiceStatus>3</d:InvoiceStatus>" in body or "<d:InvoiceStatus>6</d:InvoiceStatus>" in body else "")
        return httpx.Response(200, content=_soap("SearchInvoices", f"<a:Status>2</a:Status><a:Results>{rows}</a:Results>"))

    c = EfacturaClient("u", "p", http=httpx.Client(transport=httpx.MockTransport(handler)))
    found = c.search(role=2, date_from=date(2026, 1, 1), date_to=date(2026, 12, 31))
    assert [(f.seria, f.number) for f in found] == [("EBP", "000685705")]
    assert all("<d:InvoiceStatus>" in b for b in sent) and len(sent) >= 8
    assert sent[0].index("<d:InvoiceStatus>") < sent[0].index("<d:IssuedOn>")


def test_accept_refuz_anulare_din_program(db, client, monkeypatch):
    """Acceptarea, refuzul (cu motiv) și anularea (cu motiv) trimit cererile din ghid; fără motiv — refuzat local."""
    import app.efactura.sync as sync_mod

    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        body, action = request.content.decode(), request.headers["SOAPAction"]
        op = action.strip('"').rsplit("/", 1)[-1]
        sent.append((op, body))
        res = ("<a:Status>2</a:Status><a:Results><a:InvoiceResult><a:Number>000000777</a:Number><a:Seria>EAA</a:Seria>"
               "<a:Status>2</a:Status></a:InvoiceResult></a:Results>")
        return httpx.Response(200, content=_soap(op, res))

    user = make_user(db, "act@test.md")
    org = make_org(db, user, "Firma acțiuni")
    db.add(EfacturaApiSettings(organization_id=org.id, username="api-user", password_enc=encrypt("secret")))
    db.flush()
    monkeypatch.setattr(sync_mod, "client_for", lambda s, http=None: EfacturaClient(
        "api-user", "secret", http=httpx.Client(transport=httpx.MockTransport(handler))))  # fmt: skip
    h, url = auth_headers(user), f"/organizations/{org.id}/efactura/remote/action"
    assert client.post(url, json={"action": "reject", "items": ["EAA|000000777"]}, headers=h).status_code == 422
    assert not sent
    r = client.post(url, json={"action": "accept", "items": ["EAA|000000777"]}, headers=h).json()
    assert r["ok"] == 1 and not r["errors"] and sent[-1][0] == "PostAcceptedInvoices"
    assert "<d:InvoiceIndentificator><d:Number>000000777</d:Number><d:Seria>EAA</d:Seria>" in sent[-1][1]
    r = client.post(url, json={"action": "reject", "items": ["EAA|000000777"], "comment": "Preț greșit"}, headers=h).json()
    assert sent[-1][0] == "PostRejectedInvoices"
    assert "<d:InvoicesComments><d:InvoiceComment><d:Comment>Preț greșit</d:Comment><d:Number>" in sent[-1][1]
    client.post(url, json={"action": "cancel", "items": ["EAA|000000777"], "comment": "Dublură"}, headers=h)
    assert sent[-1][0] == "PostCanceledInvoices"


def test_xml_in_campul_xml_cu_litere_mici():
    """SFS trimite conținutul în `Xml` (nu `XML`)."""
    from xml.sax.saxutils import escape

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_soap("GetInvoicesBySeriaNumber",
            f"<a:Status>2</a:Status><a:Results><a:XmlInvoice><a:Number>000000777</a:Number><a:Seria>EAA</a:Seria>"
            f"<a:Xml>{escape(SFS_XML)}</a:Xml></a:XmlInvoice></a:Results>"))  # fmt: skip

    c = EfacturaClient("u", "p", http=httpx.Client(transport=httpx.MockTransport(handler)))
    got = c.xml_by_seria_number([("EAA", "000000777")])
    assert got[0].xml and "<" in got[0].xml


def test_tva_liniuta_inseamna_fara_tva():
    xml = SFS_XML.replace('TVA="20" TotalTVA="200.00" TotalPrice="1200.00"', 'TVA="-" TotalTVA="0" TotalPrice="1000.00"')
    [inv] = sfs.parse(xml, "EAA", "1")
    assert inv.rows[0].vat_rate is None and inv.rows[0].total == Decimal("1000.00")
