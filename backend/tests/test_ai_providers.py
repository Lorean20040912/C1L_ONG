"""Furnizorii AI de citire a facturilor: Azure OpenAI și Azure Document Intelligence cu transport mocat."""

import base64
import json
from types import SimpleNamespace

import httpx
import pytest

from app.ai import providers
from app.ai.providers import AINotConfigured, AIError, AzureDocIntReader, AzureOpenAIReader, reader_for
from tests.conftest import auth_headers, make_accounts, make_org, make_user

@pytest.fixture
def ctx(db):
    user = make_user(db, "ai@test.md")
    org = make_org(db, user, "AO Ai")
    make_accounts(db, org, "521")
    return user, org, None, auth_headers(user), f"/organizations/{org.id}"


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def settings(**kw):
    base = dict(
        ai_provider="azure_openai", anthropic_api_key=None, ai_model="m",
        azure_openai_endpoint="https://x.openai.azure.com", azure_openai_api_key="k", azure_openai_deployment="gpt-4o",
        azure_openai_api_version="2024-10-21", azure_docint_endpoint="https://d.cognitiveservices.azure.com", azure_docint_key="dk",
    )  # fmt: skip
    return SimpleNamespace(**{**base, **kw})


INVOICE_JSON = {
    "document_type": "invoice", "supplier_name": "SRL Furnizor", "supplier_idno": "1002600000009", "series": "AB",
    "doc_number": "123", "doc_date": "2026-05-04", "currency": "MDL", "total_amount": 1200.0, "vat_total": 200.0,
    "vat_breakdown": [{"rate": 20, "base": 1000.0, "vat": 200.0}],
    "lines": [{"description": "Servicii", "quantity": 1, "unit": "buc", "unit_price": 1000.0, "vat_rate": 20, "amount": 1000.0}],
    "confidence": 0.93,
}  # fmt: skip


def test_azure_openai_trimite_imaginea_si_citeste_json_structurat():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers["api-key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({**INVOICE_JSON, "series": None})}}]})

    reader = reader_for("azure_openai", settings(), http=httpx.Client(transport=httpx.MockTransport(handler)))
    fields = reader.read(PNG, "image/png")
    assert seen["url"].startswith("https://x.openai.azure.com/openai/deployments/gpt-4o/chat/completions?api-version=2024-10-21")
    assert seen["key"] == "k"
    body = seen["body"]
    assert body["response_format"]["type"] == "json_schema" and body["response_format"]["json_schema"]["strict"] is True
    image = body["messages"][1]["content"][1]["image_url"]["url"]
    assert image == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert fields["doc_number"] == "123" and fields["supplier_idno"] == "1002600000009" and fields["total_amount"] == 1200.0
    assert "series" not in fields  # null-urile se omit
    assert fields["lines"][0]["description"] == "Servicii" and fields["vat_breakdown"][0]["rate"] == 20


def test_azure_openai_pdf_devine_imagini():
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument.new()
    pdf.new_page(200, 200)
    pdf.new_page(200, 200)
    import io

    buf = io.BytesIO()
    pdf.save(buf)
    seen = {}

    def handler(request):
        seen["parts"] = json.loads(request.content)["messages"][1]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(INVOICE_JSON)}}]})

    AzureOpenAIReader("https://x/", "k", "d", "v", httpx.Client(transport=httpx.MockTransport(handler))).read(buf.getvalue(), "application/pdf")
    images = [p for p in seen["parts"] if p["type"] == "image_url"]
    assert len(images) == 2 and all(i["image_url"]["url"].startswith("data:image/png;base64,") for i in images)


def test_azure_openai_erori_in_romana():
    def refuse(request):
        return httpx.Response(401, json={"error": "denied"})

    def garbage(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "nu e json"}}]})

    for handler, text in ((refuse, "HTTP 401"), (garbage, "neașteptat")):
        with pytest.raises(AIError, match=text):
            AzureOpenAIReader("https://x", "k", "d", "v", httpx.Client(transport=httpx.MockTransport(handler))).read(PNG, "image/png")


DOCINT_RESULT = {
    "status": "succeeded",
    "analyzeResult": {
        "documents": [
            {
                "confidence": 0.9,
                "fields": {
                    "VendorName": {"valueString": "SRL Furnizor"},
                    "VendorTaxId": {"content": "IDNO 1002600000009"},
                    "InvoiceId": {"valueString": "AB-123"},
                    "InvoiceDate": {"valueDate": "2026-05-04"},
                    "InvoiceTotal": {"valueCurrency": {"amount": 1200.0, "currencyCode": "MDL"}},
                    "TotalTax": {"valueCurrency": {"amount": 200.0}},
                    "Items": {"valueArray": [{"valueObject": {
                        "Description": {"valueString": "Servicii"}, "Quantity": {"valueNumber": 2},
                        "UnitPrice": {"valueCurrency": {"amount": 500.0}}, "Amount": {"valueCurrency": {"amount": 1000.0}},
                    }}]},
                    "TaxDetails": {"valueArray": [{"valueObject": {
                        "Rate": {"content": "20%"}, "NetAmount": {"valueCurrency": {"amount": 1000.0}},
                        "Amount": {"valueCurrency": {"amount": 200.0}},
                    }}]},
                },
            }
        ]
    },
}  # fmt: skip


def test_document_intelligence_analizeaza_si_asteapta_rezultatul():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        assert request.headers["Ocp-Apim-Subscription-Key"] == "dk"
        if request.method == "POST":
            assert "prebuilt-invoice:analyze" in request.url.path and request.url.params["api-version"] == "2024-11-30"
            assert base64.b64decode(json.loads(request.content)["base64Source"]) == PNG
            return httpx.Response(202, headers={"Operation-Location": "https://d.cognitiveservices.azure.com/result/1"})
        n = sum(1 for m, _ in calls if m == "GET")
        return httpx.Response(200, json={"status": "running"} if n == 1 else DOCINT_RESULT)

    reader = AzureDocIntReader("https://d.cognitiveservices.azure.com/", "dk", httpx.Client(transport=httpx.MockTransport(handler)), poll_seconds=0)
    fields = reader.read(PNG, "image/png")
    assert [m for m, _ in calls] == ["POST", "GET", "GET"]
    assert fields["supplier_idno"] == "1002600000009" and fields["series"] == "AB" and fields["doc_number"] == "123"
    assert fields["currency"] == "MDL" and fields["total_amount"] == 1200.0 and fields["vat_total"] == 200.0
    assert fields["vat_breakdown"] == [{"rate": 20.0, "base": 1000.0, "vat": 200.0}]
    assert fields["lines"][0]["quantity"] == 2 and fields["doc_date"] == "2026-05-04"


def test_document_intelligence_esec():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(202, headers={"Operation-Location": "https://d/r"})
        return httpx.Response(200, json={"status": "failed"})

    with pytest.raises(AIError, match="nu a putut citi"):
        AzureDocIntReader("https://d", "k", httpx.Client(transport=httpx.MockTransport(handler)), poll_seconds=0).read(PNG, "image/png")


def test_mesaje_clare_cand_lipsesc_variabilele():
    with pytest.raises(AINotConfigured, match="AZURE_OPENAI_API_KEY.*AZURE_OPENAI_DEPLOYMENT"):
        reader_for("azure_openai", settings(azure_openai_api_key=None, azure_openai_deployment=""))
    with pytest.raises(AINotConfigured, match="AZURE_DOCINT_ENDPOINT"):
        reader_for("azure_docint", settings(azure_docint_endpoint=None))
    with pytest.raises(AINotConfigured, match="AI_PROVIDER necunoscut"):
        reader_for("mistral", settings())
    with pytest.raises(AINotConfigured, match="GEMINI_API_KEY"):
        reader_for("gemini", settings())
    assert isinstance(reader_for("azure_openai", settings()), AzureOpenAIReader)
    assert isinstance(reader_for("azure_docint", settings()), AzureDocIntReader)


def test_ruta_de_recunoastere_foloseste_furnizorul_ales(client, db, ctx, monkeypatch):
    user, org, acc, h, base = ctx
    url = f"{base}/scanned-documents"
    scan = client.post(url, json={"file_name": "f.png", "mime_type": "image/png", "content_base64": base64.b64encode(PNG).decode()}, headers=h).json()

    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(INVOICE_JSON)}}]})

    real = providers.reader_for
    monkeypatch.setattr(providers, "get_settings", lambda: settings())
    monkeypatch.setattr(
        providers, "reader_for", lambda provider, s, anthropic_client=None, http=None: real(provider, s, http=httpx.Client(transport=httpx.MockTransport(handler)))
    )
    r = client.post(f"{url}/{scan['id']}/extract", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["doc_number"] == "AB123" and r.json()["currency"] == "MDL"
    monkeypatch.setattr(providers, "get_settings", lambda: settings(azure_openai_endpoint=None))
    monkeypatch.setattr(providers, "reader_for", real)
    r = client.post(f"{url}/{scan['id']}/extract", headers=h)
    assert r.status_code == 503 and "AZURE_OPENAI_ENDPOINT" in r.json()["detail"]


def test_alegere_automata_azure_cand_lipseste_cheia_anthropic(monkeypatch):
    from app.ai import providers
    from app.core.config import Settings

    s = Settings(_env_file=None, ai_provider="anthropic", anthropic_api_key=None, azure_docint_endpoint="https://x.cognitiveservices.azure.com/", azure_docint_key="k")
    monkeypatch.setattr(providers, "get_settings", lambda: s)
    assert providers.get_invoice_reader().__class__.__name__ == "AzureDocIntReader"


def test_azure_arata_codul_si_mesajul_erorii():
    body = {"error": {"code": "DeploymentNotFound", "message": "The API deployment for this resource does not exist."}}
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404, json=body)))
    reader = AzureOpenAIReader("https://x.openai.azure.com", "k", "gpt-4o", "2024-10-21", http)
    with pytest.raises(AIError) as e:
        reader.read(b"\x89PNG", "image/png")
    assert "HTTP 404" in str(e.value) and "DeploymentNotFound" in str(e.value) and "does not exist" in str(e.value)
