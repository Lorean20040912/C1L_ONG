"""Clientul Gemini: traducerea mesajelor (text, PDF, apeluri de instrumente) și a răspunsului, fără rețea."""

import json

import httpx

from app.ai.providers import AnthropicReader, FIELDS_TOOL
from app.assistant.llm import GeminiClient, from_gemini, to_gemini


def test_traducere_mesaje_si_instrumente():
    msgs = [
        {"role": "user", "content": "Soldul contului 242?"},
        {"role": "assistant", "content": [{"type": "text", "text": "Verific."},
                                          {"type": "tool_use", "id": "t1", "name": "list_accounts", "input": {"query": "242"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": json.dumps([{"code": "242"}])}]},
    ]
    tools = [{"name": "list_accounts", "description": "caută", "input_schema": {"type": "object", "additionalProperties": False,
                                                                               "properties": {"query": {"type": ["string", "null"]}}}}]
    body = to_gemini("sistem", msgs, tools)
    assert body["systemInstruction"]["parts"][0]["text"] == "sistem"
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][1]["parts"][1]["functionCall"] == {"name": "list_accounts", "args": {"query": "242"}}
    fr = body["contents"][2]["parts"][0]["functionResponse"]
    assert fr["name"] == "list_accounts" and fr["response"] == {"result": [{"code": "242"}]}
    params = body["tools"][0]["functionDeclarations"][0]["parameters"]
    assert "additionalProperties" not in params and params["properties"]["query"] == {"type": "string", "nullable": True}


def test_raspuns_cu_apel_si_text():
    r = from_gemini({"candidates": [{"content": {"parts": [{"text": "Bun"}, {"functionCall": {"name": "x", "args": {"a": 1}}}]}}]})
    assert r.text == "Bun" and r.tool_calls[0].name == "x" and r.tool_calls[0].input == {"a": 1}


def test_cititor_facturi_prin_gemini():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["key"] = req.headers["x-goog-api-key"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"functionCall": {"name": "fill_fields", "args": {"supplier_idno": "1003600000000", "total_amount": 120}}}]}}]})

    client = GeminiClient("cheie", "gemini-test", httpx.Client(transport=httpx.MockTransport(handler)))
    out = AnthropicReader(client).read(b"%PDF-1.4", "application/pdf")
    assert out == {"supplier_idno": "1003600000000", "total_amount": 120}
    assert seen["key"] == "cheie"
    assert seen["body"]["contents"][0]["parts"][0]["inline_data"]["mime_type"] == "application/pdf"
    assert seen["body"]["tools"][0]["functionDeclarations"][0]["name"] == FIELDS_TOOL["name"]


def test_limita_gratuita():
    client = GeminiClient("k", "m", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429))))
    try:
        client.complete("", [{"role": "user", "content": "x"}], [])
        raise AssertionError
    except Exception as exc:  # noqa: BLE001
        assert "Limita gratuită" in str(exc)
