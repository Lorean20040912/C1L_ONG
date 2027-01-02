"""Clientul LLM abstractizat: Claude API sau Google Gemini (AI Studio, are nivel gratuit); testele, un client fals.

Mesajele au formatul Messages API: {"role": "user"|"assistant", "content": str | [blocuri]}.
"""

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.core.config import get_settings

API_URL = "https://api.anthropic.com/v1/messages"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
FALLBACK_MODEL = "gemini-3.5-flash-lite"
# modele cu limită proprie (nivelul gratuit are o limită pe minut pentru fiecare model)
RATE_LIMIT_MODELS = ("gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.8-flash")


class LLMNotConfigured(Exception):
    """Lipsește cheia API: asistentul nu poate răspunde."""


class LLMError(Exception):
    """Serviciul LLM a refuzat sau n-a răspuns."""


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]
    # Gemini 3: semnătura gândirii din `functionCall`; trebuie trimisă înapoi în istoric, altfel HTTP 400
    signature: str | None = None


@dataclass
class LLMReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMClient(Protocol):
    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> LLMReply: ...


class AnthropicClient:
    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> LLMReply:
        body = {"model": self.model, "max_tokens": 1500, "system": system, "messages": messages, "tools": tools}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        try:
            resp = httpx.post(API_URL, json=body, headers=headers, timeout=60)
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError("Serviciul AI nu a răspuns. Încercați din nou.") from exc
        reply = LLMReply()
        try:
            for block in data.get("content", []):
                if block.get("type") == "text":
                    reply.text += block.get("text", "")
                elif block.get("type") == "tool_use":
                    reply.tool_calls.append(ToolCall(block["id"], block["name"], block.get("input") or {}))
        except (KeyError, AttributeError, TypeError) as exc:
            raise LLMError("Răspuns neașteptat de la serviciul AI.") from exc
        return reply


def _gemini_schema(schema: dict) -> dict:
    """JSON Schema → subsetul OpenAPI acceptat de Gemini (fără tipuri multiple / additionalProperties)."""
    out: dict = {}
    for k, v in schema.items():
        if k in ("additionalProperties", "$schema"):
            continue
        if k == "type" and isinstance(v, list):
            types = [t for t in v if t != "null"]
            out["type"] = types[0] if types else "string"
            if "null" in v:
                out["nullable"] = True
        elif k == "properties":
            out[k] = {name: _gemini_schema(sub) for name, sub in v.items()}
        elif k == "items":
            out[k] = _gemini_schema(v)
        else:
            out[k] = v
    return out


def to_gemini(system: str, messages: list[dict], tools: list[dict]) -> dict:
    """Mesajele în formatul Messages API (text, document/imagine base64, tool_use, tool_result) → cererea Gemini."""
    names: dict[str, str] = {}
    contents = []
    for m in messages:
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        parts = []
        for b in blocks:
            t = b.get("type")
            if t == "text" and b.get("text"):
                parts.append({"text": b["text"]})
            elif t in ("document", "image"):
                src = b["source"]
                parts.append({"inline_data": {"mime_type": src["media_type"], "data": src["data"]}})
            elif t == "tool_use":
                names[b["id"]] = b["name"]
                part = {"functionCall": {"name": b["name"], "args": b.get("input") or {}}}
                if b.get("signature"):
                    part["thoughtSignature"] = b["signature"]
                parts.append(part)
            elif t == "tool_result":
                raw = b.get("content")
                try:
                    data = json.loads(raw) if isinstance(raw, str) else raw
                except ValueError:
                    data = raw
                parts.append({"functionResponse": {"name": names.get(b["tool_use_id"], "tool"),
                                                   "response": data if isinstance(data, dict) else {"result": data}}})
        if parts:
            contents.append({"role": "model" if m["role"] == "assistant" else "user", "parts": parts})
    body: dict = {"contents": contents, "generationConfig": {"maxOutputTokens": 8192, "temperature": 0.2}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if tools:
        body["tools"] = [{"functionDeclarations": [
            {"name": t["name"], "description": t.get("description", ""), "parameters": _gemini_schema(t["input_schema"])} for t in tools]}]
    return body


def google_error(resp: httpx.Response) -> str:
    """Motivul dat de Google în corpul răspunsului (ex. „API key not valid”), scurtat; gol dacă nu există."""
    try:
        err = resp.json().get("error") or {}
    except (ValueError, AttributeError):
        return ""
    if not isinstance(err, dict):
        return ""
    reason = next((d.get("reason") for d in err.get("details") or [] if isinstance(d, dict) and d.get("reason")), None)
    text = " — ".join(str(x) for x in (err.get("status"), reason, err.get("message")) if x)
    return text[:400]


def rate_limit_message(resp: httpx.Response) -> str:
    """Limita pe minut trece repede; cea zilnică (nivelul gratuit: un număr de cereri pe zi pentru fiecare model) se
    reia la miezul nopții ora Pacificului, adică la 10:00 ora Moldovei (și iarna, și vara)."""
    try:
        text = json.dumps(resp.json())
    except ValueError:
        text = ""
    if "PerDay" in text:
        return ("Limita zilnică gratuită Gemini a fost atinsă (toate modelele). Se reia mâine în jurul orei 10:00 (ora "
                "Moldovei); pentru lucru intens folosiți o cheie Gemini cu plată sau ANTHROPIC_API_KEY.")
    return "Limita gratuită Gemini a fost atinsă. Încercați peste un minut."


def from_gemini(data: dict) -> LLMReply:
    reply = LLMReply()
    try:
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise LLMError(f"Gemini a refuzat cererea ({reason})." if reason else "Gemini nu a întors niciun răspuns.")
        for i, part in enumerate((cands[0].get("content") or {}).get("parts") or []):
            if "text" in part and not part.get("thought"):
                reply.text += part["text"]
            elif "functionCall" in part:
                fc = part["functionCall"]
                reply.tool_calls.append(ToolCall(fc.get("id") or f"call_{i}_{fc['name']}", fc["name"], fc.get("args") or {},
                                                 part.get("thoughtSignature") or part.get("thought_signature")))
    except (KeyError, AttributeError, TypeError) as exc:
        raise LLMError("Răspuns neașteptat de la Gemini.") from exc
    return reply


class GeminiClient:
    """Google Gemini prin API-ul AI Studio (`GEMINI_API_KEY`, `GEMINI_MODEL`)."""

    def __init__(self, api_key: str, model: str, http: httpx.Client | None = None, retry_delay: float = 2.0,
                 timeout: float = 120, fallbacks: tuple[str, ...] | None = None):  # fmt: skip
        self.api_key = api_key
        self.model = model
        self.http = http
        self.retry_delay = retry_delay
        self.timeout = timeout
        self.fallbacks = fallbacks  # None = modelele de rezervă obișnuite; () = doar modelul dat
        self.last_model: str | None = None

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> LLMReply:
        body = to_gemini(system, messages, tools)
        post = self.http.post if self.http else httpx.post
        # 503 = modelul e suprasolicitat: încă două încercări, apoi modelul următor; 429 = limita (gratuită) a modelului
        # pe minut — fiecare model are limita lui, deci se trece imediat pe următorul; la final, o pauză și o reluare
        extra = (FALLBACK_MODEL, *RATE_LIMIT_MODELS) if self.fallbacks is None else self.fallbacks
        models = list(dict.fromkeys([self.model, *extra]))
        resp = None
        model = self.model
        try:
            for round_ in range(2):
                limited = False
                for model in models:
                    for attempt in range(3):
                        try:
                            resp = post(GEMINI_URL.format(model=model), json=body, headers={"x-goog-api-key": self.api_key},
                                        timeout=self.timeout)  # fmt: skip
                        except httpx.TimeoutException:
                            resp = None
                            break
                        if resp.status_code in (500, 503) and attempt < 2:
                            time.sleep(self.retry_delay * (attempt + 1))
                            continue
                        break
                    if resp is None:
                        continue
                    if resp.status_code == 429:
                        limited = True
                        continue
                    if resp.status_code in (500, 503, 404) and model != models[-1]:
                        continue  # 404: modelul de rezervă nu există pentru cheia dată
                    break
                else:
                    if limited and round_ == 0:
                        time.sleep(self.retry_delay * 10)
                        continue
                if resp is not None and resp.status_code != 429:
                    break
            if resp is None:
                raise LLMError("Serviciul AI nu a răspuns. Încercați din nou.")
            if resp.status_code == 429:
                raise LLMError(rate_limit_message(resp))
            if resp.status_code in (500, 503):
                raise LLMError("Gemini este suprasolicitat acum (HTTP 503). Încercați peste un minut.")
            resp.raise_for_status()
            data = resp.json()
            self.last_model = model
        except httpx.HTTPStatusError as exc:
            detail = google_error(exc.response)
            hint = "Verificați cheia și modelul." if exc.response.status_code in (400, 401, 403, 404) else "Încercați din nou."
            raise LLMError(
                f"Gemini a refuzat cererea (HTTP {exc.response.status_code}, model {model})"
                + (f": {detail}." if detail else ".") + f" {hint}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError("Serviciul AI nu a răspuns. Încercați din nou.") from exc
        return from_gemini(data)


def get_llm_client() -> LLMClient:
    """Dependență FastAPI (suprascrisă în teste cu un client fals). `ASSISTANT_PROVIDER`: anthropic | gemini;
    gol — Claude dacă are cheie, altfel Gemini."""
    settings = get_settings()
    provider = (getattr(settings, "assistant_provider", None) or "").strip().lower()
    gemini_key = getattr(settings, "gemini_api_key", None)
    if provider == "gemini" or (not provider and not settings.anthropic_api_key and gemini_key):
        if not gemini_key:
            raise LLMNotConfigured
        return GeminiClient(gemini_key, getattr(settings, "gemini_model", "gemini-3.5-flash-lite"))
    if not settings.anthropic_api_key:
        raise LLMNotConfigured
    return AnthropicClient(settings.anthropic_api_key, settings.ai_model)
