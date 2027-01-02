"""Furnizorul de citire a facturilor, ales din `AI_PROVIDER`:

- `anthropic` — Claude API (`ANTHROPIC_API_KEY`), ca până acum;
- `azure_openai` — model cu vision (ex. gpt-4o) implementat în Azure OpenAI: apel REST direct (httpx), PDF → imagini,
  răspuns JSON structurat (`AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`,
  `AZURE_OPENAI_API_VERSION`);
- `gemini` — Google Gemini din AI Studio (`GEMINI_API_KEY`, `GEMINI_MODEL`), PDF-ul se trimite direct;
- `azure_docint` — Azure AI Document Intelligence, modelul `prebuilt-invoice`, REST v4
  (`AZURE_DOCINT_ENDPOINT`, `AZURE_DOCINT_KEY`).

Toți întorc același dicționar de câmpuri (vezi `FIELD_NAMES`): tipul documentului, furnizorul, IDNO, seria / numărul,
data, moneda, totalul, TVA pe cote și liniile. Nicio cheie nu se păstrează în depozit — doar în `.env`.
"""

import base64
import json
import re
import time
from typing import Any, Protocol

import httpx

from app.assistant.llm import LLMClient, LLMError
from app.core.config import get_settings

FIELD_NAMES = (
    "document_type", "supplier_name", "supplier_idno", "supplier_vat_code", "series", "doc_number", "doc_date", "currency",
    "total_amount", "vat_total", "vat_breakdown", "lines", "confidence",
)  # fmt: skip
PROVIDERS = ("anthropic", "gemini", "azure_openai", "azure_docint")
MAX_PDF_PAGES = 5


class AINotConfigured(Exception):
    """Furnizorul ales nu are variabilele de mediu necesare."""


class AIError(Exception):
    """Furnizorul a refuzat, n-a răspuns sau răspunsul nu poate fi citit."""


class InvoiceReader(Protocol):
    def read(self, content: bytes, mime_type: str) -> dict[str, Any]: ...


# ───────────────────────── Anthropic ─────────────────────────

FIELDS_TOOL = {
    "name": "fill_fields",
    "description": "Câmpurile citite din documentul scanat; câmpurile necitibile se omit.",
    "input_schema": {
        "type": "object",
        "properties": {
            "document_type": {"type": "string", "enum": ["invoice", "receipt", "act", "contract", "other"]},
            "supplier_name": {"type": "string"},
            "supplier_idno": {"type": "string", "description": "IDNO / cod fiscal, 13 cifre"},
            "supplier_vat_code": {"type": "string", "description": "codul TVA al furnizorului, 7 cifre (dacă e tipărit)"},
            "series": {"type": "string"},
            "doc_number": {"type": "string"},
            "doc_date": {"type": "string", "description": "AAAA-LL-ZZ"},
            "total_amount": {"type": "number"},
            "vat_total": {"type": "number"},
            "currency": {"type": "string", "description": "cod ISO din 3 litere"},
            "vat_breakdown": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"rate": {"type": "number"}, "base": {"type": "number"}, "vat": {"type": "number"}},
                },
            },
            "lines": {
                "type": "array",
                "description": "rândurile tabelului facturii; description = denumirea completă a mărfii / serviciului, ca pe factură",
                "items": {
                    "type": "object",
                    "properties": {
                        "description": {"type": "string"},  # fără adnotare: Gemini omite câmpul numit „description” când are una
                        "quantity": {"type": "number"},
                        "unit": {"type": "string", "description": "unitatea de măsură (buc, kg, l, m, set…)"},
                        "unit_price": {"type": "number", "description": "prețul unitar FĂRĂ TVA"},
                        "vat_rate": {"type": "number", "description": "cota TVA în procente: 20, 12, 8, 6 sau 0"},
                        "net_amount": {"type": "number", "description": "valoarea rândului FĂRĂ TVA"},
                        "gross_amount": {"type": "number", "description": "valoarea rândului CU TVA"},
                        "amount": {"type": "number", "description": "doar dacă nu se știe dacă suma e cu sau fără TVA"},
                        "kind": {"type": "string", "enum": ["fixed_asset", "low_value_item", "material", "goods", "service"],
                                 "description": "natura poziției: fixed_asset = bun durabil scump (tehnică, mobilier, utilaj, auto); "
                                                "low_value_item = unelte / inventar / mobilier mic; material = consumabile "
                                                "(hârtie, combustibil, piese, materie primă); goods = produse de revânzare; "
                                                "service = servicii și lucrări"},
                    },
                },
            },
            "confidence": {"type": "number", "description": "încrederea generală, 0–1"},
        },
    },
}
SYSTEM = (
    "Ești contabil în Republica Moldova și citești facturi (inclusiv e-Factura / factura fiscală), acte și bonuri, "
    "fotografiate sau PDF, în română sau rusă. Reguli: furnizorul este cel care VINDE (antetul „Furnizor” / "
    "„Vânzător” / „Поставщик”), nu cumpărătorul; IDNO-ul are exact 13 cifre (codul TVA are 7 cifre — nu îl confunda); "
    "seria (litere, ex. EAA, AA) separat de număr; data în formatul AAAA-LL-ZZ; moneda MDL dacă scrie lei. "
    "Fiecare rând din tabelul facturii devine un element în lines, în ordinea de pe document, fără a sări rânduri; "
    "nu pune rândurile de total sau de TVA ca poziții. Pentru fiecare rând dă cantitatea, prețul unitar fără TVA, "
    "cota TVA, valoarea fără TVA (net_amount) și cu TVA (gross_amount) — exact cum sunt tipărite. "
    "vat_breakdown: baza și TVA pe fiecare cotă, din tabelul de totaluri. Numerele cu virgulă zecimală "
    "(1 234,56) se întorc ca 1234.56. Nu inventa: ce nu se citește sigur se omite."
)
PROMPT = "Citește documentul contabil și apelează fill_fields cu toate datele găsite (toate rândurile)."


def today_hint() -> str:
    """Modelele nu știu ce dată e azi: un an „din viitor” față de cunoștințele lor (ex. 2026) îl „corectează” în 2022/2024."""
    from datetime import date as _d

    t = _d.today()
    return (f"Azi este {t.isoformat()}. Facturile sunt de obicei din {t.year} sau {t.year - 1}: copiază anul exact cum "
            "e tipărit pe factură, nu-l schimba.")  # fmt: skip


def consistency_problem(f: dict[str, Any]) -> str | None:
    """Verificarea citirii: suma rândurilor (cu TVA sau fără) trebuie să dea totalul facturii; altfel motivul, pentru recitire."""
    lines = [ln for ln in f.get("lines") or [] if isinstance(ln, dict)]
    total = f.get("total_amount")
    if not lines:
        return None
    if any(not str(ln.get("description") or "").strip() for ln in lines):
        return "Unele rânduri nu au denumire (description)."
    if not isinstance(total, (int, float)) or total <= 0:
        return None

    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    gross = [num(ln.get("gross_amount")) for ln in lines]
    net = [num(ln.get("net_amount")) for ln in lines]
    plain = [num(ln.get("amount")) for ln in lines]
    vat = num(f.get("vat_total")) or 0.0
    tol = max(1.0, 0.01 * len(lines))
    sums = []
    if all(g is not None for g in gross):
        sums.append(sum(gross))
    if all(n is not None for n in net):
        sums += [sum(net), sum(net) + vat]
    if all(a is not None for a in plain):
        sums += [sum(plain), sum(plain) + vat]
    if not sums or any(abs(x - total) <= tol for x in sums):
        return None
    return f"Suma rândurilor citite ({round(sums[0], 2)}) nu dă totalul facturii ({total}): un rând lipsește sau e citit greșit."


class AnthropicReader:
    """`strong` = un model mai puternic (Gemini 3.8 Flash), folosit doar când citirea și recitirea modelului de bază nu ies
    la socoteală (sume, an): pe cheia gratuită are puține cereri pe zi, așa că se păstrează pentru cazurile grele."""

    def __init__(self, llm: LLMClient, strong: LLMClient | None = None):
        self.llm = llm
        self.strong = strong

    def read(self, content: bytes, mime_type: str) -> dict[str, Any]:
        block_type = "document" if mime_type == "application/pdf" else "image"
        blocks = [
            {"type": block_type, "source": {"type": "base64", "media_type": mime_type, "data": base64.b64encode(content).decode()}},
            {"type": "text", "text": PROMPT + " " + today_hint()},
        ]  # fmt: skip
        fields: dict[str, Any] = {}
        problem: str | None = ""
        for attempt in range(3 if self.strong else 2):
            llm = self.strong if attempt == 2 else self.llm
            msg = blocks if attempt == 0 else blocks + [{"type": "text", "text": f"{problem} Recitește cu atenție TOATE rândurile "
                                                            "tabelului (cantitate, preț, valori) și totalurile, apoi apelează fill_fields."}]  # fmt: skip
            try:
                reply = llm.complete(SYSTEM, [{"role": "user", "content": msg}], [FIELDS_TOOL])
            except LLMError as exc:
                if fields:
                    return fields
                raise AIError(str(exc)) from None
            call = next((c for c in reply.tool_calls if c.name == "fill_fields"), None)
            got = dict(call.input) if call else {}
            if not fields or (got and not consistency_problem(got)):
                fields = got or fields
            problem = consistency_problem(fields)
            if not problem:
                break
        return fields


# ───────────────────────── Azure OpenAI ─────────────────────────


def azure_error(resp: httpx.Response) -> str:
    """Codul și mesajul de eroare din corpul răspunsului Azure (ex. „DeploymentNotFound”), scurtat."""
    try:
        err = resp.json().get("error") or {}
    except (ValueError, AttributeError):
        return ""
    if not isinstance(err, dict):
        return ""
    inner = err.get("innererror") or {}
    parts = [err.get("code"), inner.get("code") if isinstance(inner, dict) else None, err.get("message"),
             inner.get("message") if isinstance(inner, dict) else None]  # fmt: skip
    seen: list[str] = []
    for p in parts:
        if p and str(p) not in seen:
            seen.append(str(p))
    return " — ".join(seen)[:400]


def _refused(service: str, exc: httpx.HTTPStatusError, hint: str) -> AIError:
    detail = azure_error(exc.response)
    return AIError(f"{service} a refuzat cererea (HTTP {exc.response.status_code})" + (f": {detail}." if detail else ".") + f" {hint}")

_NUM = {"type": ["number", "null"]}
_STR = {"type": ["string", "null"]}
AZURE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": list(FIELD_NAMES),
    "properties": {
        "document_type": {"type": "string", "enum": ["invoice", "receipt", "act", "contract", "other"]},
        "supplier_name": _STR,
        "supplier_idno": _STR,
        "supplier_vat_code": _STR,
        "series": _STR,
        "doc_number": _STR,
        "doc_date": _STR,
        "currency": _STR,
        "total_amount": _NUM,
        "vat_total": _NUM,
        "vat_breakdown": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False, "required": ["rate", "base", "vat"],
                "properties": {"rate": _NUM, "base": _NUM, "vat": _NUM},
            },
        },
        "lines": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["description", "quantity", "unit", "unit_price", "vat_rate", "net_amount", "gross_amount", "amount", "kind"],
                "properties": {
                    "description": _STR, "quantity": _NUM, "unit": _STR, "unit_price": _NUM, "vat_rate": _NUM, "net_amount": _NUM,
                    "gross_amount": _NUM, "amount": _NUM,
                    "kind": {"type": ["string", "null"], "enum": ["fixed_asset", "low_value_item", "material", "goods", "service", None]},
                },
            },
        },
        "confidence": _NUM,
    },
}  # fmt: skip


AZURE_PROMPT = SYSTEM + " Întoarce DOAR JSON conform schemei; ce nu se citește rămâne null."


def pdf_to_png_pages(content: bytes, max_pages: int = MAX_PDF_PAGES) -> list[bytes]:
    """PDF → imagini PNG (primele `max_pages` pagini), pentru modelele care citesc doar imagini."""
    import io

    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(content)
    except Exception as exc:  # pypdfium2 ridică PdfiumError / ValueError
        raise AIError("PDF-ul nu poate fi deschis pentru recunoaștere.") from exc
    pages = []
    for i in range(min(len(pdf), max_pages)):
        out = io.BytesIO()
        pdf[i].render(scale=2).to_pil().save(out, format="PNG")
        pages.append(out.getvalue())
    if not pages:
        raise AIError("PDF-ul nu are pagini.")
    return pages


class AzureOpenAIReader:
    def __init__(self, endpoint: str, api_key: str, deployment: str, api_version: str, client: httpx.Client | None = None):
        self.endpoint = endpoint.rstrip("/")
        self.api_key = api_key
        self.deployment = deployment
        self.api_version = api_version
        self.client = client or httpx.Client(timeout=90)

    def read(self, content: bytes, mime_type: str) -> dict[str, Any]:
        images = (
            [(page, "image/png") for page in pdf_to_png_pages(content)]
            if mime_type == "application/pdf"
            else [(content, mime_type)]
        )
        parts: list[dict] = [{"type": "text", "text": "Citește documentul."}]
        for data, mime in images:
            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}})
        body = {
            "messages": [{"role": "system", "content": AZURE_PROMPT + " " + today_hint()}, {"role": "user", "content": parts}],
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "factura", "strict": True, "schema": AZURE_SCHEMA},
            },
        }
        url = f"{self.endpoint}/openai/deployments/{self.deployment}/chat/completions"
        try:
            resp = self.client.post(url, params={"api-version": self.api_version}, json=body, headers={"api-key": self.api_key})
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"]
            data = json.loads(text)
        except httpx.HTTPStatusError as exc:
            raise _refused("Azure OpenAI", exc, "Verificați endpoint-ul, cheia și numele implementării.") from exc
        except httpx.HTTPError as exc:
            raise AIError("Azure OpenAI nu a răspuns. Încercați din nou.") from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise AIError("Răspuns neașteptat de la Azure OpenAI.") from exc
        if not isinstance(data, dict):
            raise AIError("Răspuns neașteptat de la Azure OpenAI.")
        return _clean(data)


# ───────────────────────── Azure Document Intelligence ─────────────────────────


def _amount(field: dict | None) -> float | None:
    if not field:
        return None
    if "valueCurrency" in field:
        return field["valueCurrency"].get("amount")
    return field.get("valueNumber")


def _currency(*fields: dict | None) -> str | None:
    for f in fields:
        if f and "valueCurrency" in f:
            code = f["valueCurrency"].get("currencyCode")
            if code:
                return code
    return None


def _text(field: dict | None) -> str | None:
    if not field:
        return None
    return field.get("valueString") or field.get("content")


def docint_to_fields(result: dict) -> dict[str, Any]:
    """Câmpurile `prebuilt-invoice` → câmpurile aplicației."""
    docs = (result.get("analyzeResult") or {}).get("documents") or []
    if not docs:
        return {}
    f = docs[0].get("fields") or {}
    content = (result.get("analyzeResult") or {}).get("content") or ""
    idno = re.sub(r"\D", "", _text(f.get("VendorTaxId")) or "")
    if len(idno) != 13:  # modelul ia uneori codul TVA (7 cifre): IDNO-ul moldovenesc are 13 cifre
        buyer = re.sub(r"\D", "", _text(f.get("CustomerTaxId")) or "")
        found = [x for x in re.findall(r"(?:IDNO|IDNP|[Cc]od(?:ul)?\s+fiscal|c/f|c\.f\.)\D{0,15}(\d{13})", content) if x != buyer]
        idno = found[0] if found else (idno if len(idno) == 13 else "")
    invoice_id = _text(f.get("InvoiceId")) or ""
    # factura fiscală moldovenească: „Seria, Nr. … AAZ7270039” — seria (litere) lipită de număr; modelul ia uneori telefonul
    if m := re.search(r"Seri[ae][^\n]{0,40}?\b([A-Z]{2,4})\s?(\d{6,10})\b", content):
        invoice_id = f"{m.group(1)}{m.group(2)}"
    series, number = (m.group(1), m.group(2)) if (m := re.fullmatch(r"([A-Za-zĂÂÎȘȚăâîșț]+)[\s\-/]*(\d+)", invoice_id)) else (None, invoice_id)
    if not series and number:  # facturile din Moldova: „Seria EAA nr. 1234567” — seria e separată de număr în text
        content = (result.get("analyzeResult") or {}).get("content") or ""
        if m := re.search(r"[Ss]eria\s+([A-ZĂÂÎȘȚ]{1,5})\s*(?:nr\.?|№)?\s*" + re.escape(number), content):
            series = m.group(1)
    date_value = (f.get("InvoiceDate") or {}).get("valueDate") or _date_from_text(content)
    lines = []
    for item in ((f.get("Items") or {}).get("valueArray")) or []:
        o = item.get("valueObject") or {}
        amount, tax = _amount(o.get("Amount")), _amount(o.get("Tax"))
        qty, price = (o.get("Quantity") or {}).get("valueNumber"), _amount(o.get("UnitPrice"))
        rate = _rate(_text(o.get("TaxRate")))
        if amount is not None and tax:
            # suma din coloana „Total” include TVA: suma fără TVA = total − TVA, cota = TVA / bază
            if qty and price and abs(qty * price + tax - amount) < 0.05:
                amount = round(amount - tax, 2)
            if rate is None and amount:
                rate = _nearest_rate(tax / amount * 100)
        elif rate is None and amount and qty and price and qty * price:
            rate = _nearest_rate((amount / (qty * price) - 1) * 100) or None
        lines.append({"description": _text(o.get("Description")), "quantity": qty, "unit": _text(o.get("Unit")),
                      "unit_price": price, "vat_rate": rate, "amount": amount})  # fmt: skip
    breakdown = []
    for item in ((f.get("TaxDetails") or {}).get("valueArray")) or []:
        o = item.get("valueObject") or {}
        breakdown.append({"rate": _rate(_text(o.get("Rate"))), "base": _amount(o.get("NetAmount")), "vat": _amount(o.get("Amount"))})
    fields: dict[str, Any] = {
        "document_type": "invoice",
        "supplier_name": (_text(f.get("VendorName")) or "").strip(" ,;:") or None,
        "supplier_idno": idno or None,
        "series": series,
        "doc_number": number or None,
        "doc_date": date_value,
        "currency": _checked_currency(_currency(f.get("InvoiceTotal"), f.get("AmountDue"), f.get("SubTotal")), content, idno),
        "total_amount": _total(f, lines),
        "vat_total": _amount(f.get("TotalTax")),
        "supplier_vat_code": _vat_code(content, idno),
        "vat_breakdown": breakdown,
        "lines": lines,
        "confidence": docs[0].get("confidence"),
    }
    return _clean(fields)


def _total(f: dict, lines: list[dict]) -> float | None:
    """Totalul facturii: „InvoiceTotal”; altfel „AmountDue” sau „SubTotal” + TVA (facturile fără TVA n-au total separat)."""
    for v in (_amount(f.get("InvoiceTotal")), _amount(f.get("AmountDue"))):
        if v:
            return v
    sub = _amount(f.get("SubTotal"))
    if sub:
        return round(sub + (_amount(f.get("TotalTax")) or 0), 2)
    amounts = [ln.get("amount") for ln in lines]
    if amounts and all(isinstance(a, (int, float)) for a in amounts):  # rândurile fără TVA, fără total citit
        return round(sum(amounts) + (_amount(f.get("TotalTax")) or 0), 2)
    return None


def _vat_code(content: str, idno: str) -> str | None:
    """Codul TVA al furnizorului (7 cifre) — pe factura fiscală stă după IDNO: „c.f./nr.TVA 1099000000123 / 0999123”."""
    if len(idno) != 13:
        return None
    i = content.find(idno)
    if i < 0:
        return None
    # între IDNO și cod pot sta contul IBAN și banca (multe cifre): codul e cel de 7 cifre de după „НДС” / „TVA”
    m = re.search(r"^\s*/\s*(\d{7})(?!\d)", content[i + 13:]) or re.search(r"(?:НДС|TVA)[^\d]{0,12}(\d{7})(?!\d)", content[i + 13:i + 250])
    return m.group(1) if m else None


_DATE_RE = re.compile(r"(?<!\d)(0?[1-9]|[12]\d|3[01])[./-](0?[1-9]|1[0-2])[./-](20\d{2})(?!\d)")
_SYMBOLS = {"EUR": ("EUR", "€"), "USD": ("USD", "$"), "RON": ("RON",), "RUB": ("RUB", "РУБ"), "UAH": ("UAH", "ГРН")}


def _date_from_text(content: str) -> str | None:
    """Data facturii din text când modelul nu o întoarce (formatul moldovenesc ZZ.LL.AAAA): prima dată de după
    „data”/„din”, altfel prima dată din document."""
    m = re.search(r"(?:[Dd]ata|din|от)\D{0,25}" + _DATE_RE.pattern, content) or _DATE_RE.search(content)
    if not m:
        return None
    d, mo, y = m.groups()[-3:]
    return f"{y}-{int(mo):02d}-{int(d):02d}"


def _checked_currency(code: str | None, content: str, idno: str) -> str | None:
    """Modelul ghicește uneori valuta (ex. RUB pentru „lei”): valuta străină se păstrează doar dacă apare în text;
    altfel, la „lei”/MDL sau furnizor moldovenesc (IDNO din 13 cifre), MDL."""
    up = content.upper()
    def present(sym: str) -> bool:  # „RON” ca cuvânt, nu în „ELECTRONICĂ” (semnătura electronică)
        return sym in up if not sym.isalpha() else re.search(rf"(?<![A-ZĂÂÎȘȚА-Я]){sym}(?![A-ZĂÂÎȘȚА-Я])", up) is not None

    if code and code.upper() != "MDL" and any(present(sym) for sym in _SYMBOLS.get(code.upper(), (code.upper(),))):
        return code.upper()
    if "MDL" in up or re.search(r"\bLEI\b", up) or len(idno) == 13 or code:
        return "MDL"
    return None


def _nearest_rate(pct: float) -> float | None:
    """Cota TVA din Moldova cea mai apropiată (0 / 8 / 12 / 20%), dacă diferența e sub un punct."""
    best = min((0, 8, 12, 20), key=lambda r: abs(r - pct))
    return float(best) if abs(best - pct) < 1 else None


def _rate(text: str | None) -> float | None:
    if not text:
        return None
    m = re.search(r"\d+(?:[.,]\d+)?", text)
    return float(m.group(0).replace(",", ".")) if m else None


class AzureDocIntReader:
    def __init__(
        self, endpoint: str, key: str, client: httpx.Client | None = None, poll_seconds: float = 2.0, max_polls: int = 60
    ):
        self.endpoint = endpoint.rstrip("/")
        self.key = key
        self.client = client or httpx.Client(timeout=60)
        self.poll_seconds = poll_seconds
        self.max_polls = max_polls

    def _call(self, send) -> httpx.Response:
        """429 = limita pe minut (nivelul gratuit F0): se așteaptă cât spune serverul (Retry-After), de cel mult 3 ori."""
        resp = send()
        for _ in range(3):
            if resp.status_code != 429:
                break
            try:
                wait = float(resp.headers.get("Retry-After") or 20)
            except ValueError:
                wait = 20.0
            time.sleep(min(wait, 60) if self.poll_seconds else 0)
            resp = send()
        return resp

    def read(self, content: bytes, mime_type: str) -> dict[str, Any]:
        headers = {"Ocp-Apim-Subscription-Key": self.key}
        url = f"{self.endpoint}/documentintelligence/documentModels/prebuilt-invoice:analyze"
        try:
            body = {"base64Source": base64.b64encode(content).decode()}
            resp = self._call(lambda: self.client.post(url, params={"api-version": "2024-11-30"}, json=body, headers=headers))
            resp.raise_for_status()
            operation = resp.headers.get("Operation-Location")
            if not operation:
                raise AIError("Document Intelligence nu a întors adresa rezultatului.")
            # nivelul gratuit F0 numără și verificările rezultatului (puține cereri pe minut): prima după câteva secunde
            time.sleep(self.poll_seconds * 3)
            for _ in range(self.max_polls):
                poll = self._call(lambda: self.client.get(operation, headers=headers))
                poll.raise_for_status()
                data = poll.json()
                status_ = data.get("status")
                if status_ == "succeeded":
                    return docint_to_fields(data)
                if status_ in ("failed", "canceled"):
                    err = data.get("error") or {}
                    why = " — ".join(str(x) for x in (err.get("code"), err.get("message")) if x)[:300] if isinstance(err, dict) else ""
                    raise AIError("Document Intelligence nu a putut citi documentul" + (f": {why}." if why else "."))
                time.sleep(self.poll_seconds)
        except httpx.HTTPStatusError as exc:
            raise _refused("Document Intelligence", exc, "Verificați endpoint-ul și cheia.") from exc
        except httpx.HTTPError as exc:
            raise AIError("Document Intelligence nu a răspuns. Încercați din nou.") from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise AIError("Răspuns neașteptat de la Document Intelligence.") from exc
        raise AIError("Document Intelligence nu a terminat citirea la timp.")


# ───────────────────────── alegerea furnizorului ─────────────────────────


def _clean(data: dict) -> dict[str, Any]:
    """Doar câmpurile cunoscute, fără valori goale (null / ''), ca recunoașterea să completeze doar ce a citit."""
    return {k: v for k, v in data.items() if k in FIELD_NAMES and v not in (None, "", [])}


def reader_for(provider: str, settings, anthropic_client=None, http: httpx.Client | None = None) -> InvoiceReader:
    """Construiește furnizorul sau explică în română ce variabile lipsesc."""
    if provider == "anthropic":
        if anthropic_client is not None:
            return AnthropicReader(anthropic_client)
        if not settings.anthropic_api_key:
            raise AINotConfigured(
                "Recunoașterea AI nu este configurată (lipsește ANTHROPIC_API_KEY); completați câmpurile manual"
            )
        from app.assistant.llm import AnthropicClient

        return AnthropicReader(AnthropicClient(settings.anthropic_api_key, settings.ai_model))
    if provider == "gemini":
        if not getattr(settings, "gemini_api_key", None):
            raise AINotConfigured("Recunoașterea AI prin Gemini nu este configurată (lipsește GEMINI_API_KEY); completați câmpurile manual")
        from app.assistant.llm import GeminiClient

        model = getattr(settings, "gemini_model", "gemini-3.5-flash-lite")
        strong = getattr(settings, "gemini_strong_model", None)
        return AnthropicReader(GeminiClient(settings.gemini_api_key, model, http),
                               GeminiClient(settings.gemini_api_key, strong, http, timeout=300, fallbacks=("gemini-3.6-flash",))
                               if strong and strong != model else None)  # fmt: skip
    if provider == "azure_openai":
        missing = [
            name
            for name, value in (
                ("AZURE_OPENAI_ENDPOINT", settings.azure_openai_endpoint),
                ("AZURE_OPENAI_API_KEY", settings.azure_openai_api_key),
                ("AZURE_OPENAI_DEPLOYMENT", settings.azure_openai_deployment),
            )
            if not value
        ]
        if missing:
            raise AINotConfigured(
                "Recunoașterea AI prin Azure OpenAI nu este configurată (lipsesc: " + ", ".join(missing) + "); "
                "completați câmpurile manual"
            )
        return AzureOpenAIReader(
            settings.azure_openai_endpoint, settings.azure_openai_api_key, settings.azure_openai_deployment,
            settings.azure_openai_api_version, http,
        )  # fmt: skip
    if provider == "azure_docint":
        missing = [
            name
            for name, value in (("AZURE_DOCINT_ENDPOINT", settings.azure_docint_endpoint), ("AZURE_DOCINT_KEY", settings.azure_docint_key))
            if not value
        ]
        if missing:
            raise AINotConfigured(
                "Recunoașterea AI prin Azure Document Intelligence nu este configurată (lipsesc: " + ", ".join(missing) + "); "
                "completați câmpurile manual"
            )
        return AzureDocIntReader(settings.azure_docint_endpoint, settings.azure_docint_key, http)
    raise AINotConfigured(f"AI_PROVIDER necunoscut: {provider!r} (alegeți: {', '.join(PROVIDERS)})")


def get_invoice_reader(anthropic_client=None) -> InvoiceReader:
    settings = get_settings()
    provider = (settings.ai_provider or "anthropic").strip().lower()
    if provider == "anthropic" and anthropic_client is None and not settings.anthropic_api_key:
        # AI_PROVIDER nu a ajuns în proces, dar cheile Azure există: folosim Azure în loc să cerem ANTHROPIC_API_KEY
        # Gemini întâi: pe facturile fiscale reale (poze cu scris de mână, PDF e-Factura) a citit toate rândurile corect,
        # Document Intelligence (prebuilt-invoice) pierde cantitățile și rupe rândurile; AI_PROVIDER alege explicit
        if getattr(settings, "gemini_api_key", None):
            provider = "gemini"
        elif settings.azure_docint_endpoint and settings.azure_docint_key:
            provider = "azure_docint"
        elif settings.azure_openai_endpoint and settings.azure_openai_api_key and settings.azure_openai_deployment:
            provider = "azure_openai"
    return reader_for(provider, settings, anthropic_client)
