"""Împărțirea unui PDF scanat cu mai multe facturi (pachetul din scaner, 50–300 de pagini, facturile pe luni) în câte un
document pentru fiecare factură.

1. Stratul de text (PDF generat sau scanat cu OCR): factura nouă începe la o serie + număr nou („EBP000685705”,
   „Seria EAA nr. 1234567”); „pagina 2 din 3” / „2/3” e continuarea. Gratuit, fără AI.
2. Altfel (scan doar imagine): AI-ul primește paginile în loturi (~8 pe cerere, imagini mici, ca să se păstreze cota
   gratuită) și spune pentru fiecare pagină dacă e goală, dacă începe un document nou și seria / numărul de pe ea.
3. Paginile goale (verso la scanarea față-verso) se scot; dacă AI-ul cade la mijloc, paginile rămase devin câte un
   document fiecare — nicio pagină nu se pierde.
"""

import base64
import io
import re
import threading
from dataclasses import dataclass, field
from typing import Any

from app.assistant.llm import LLMError
from app.documents.duplicates import _key

BATCH = 8  # pagini pe cererea AI
LONG_SIDE = 1400  # pixeli pe latura lungă a imaginii trimise AI-ului: numerele se citesc, cererea rămâne mică
MAX_PAGES = 400
MIN_TEXT = 40  # caractere (litere / cifre) de la care pagina „are text”

_PDFIUM = threading.Lock()  # PDFium nu e sigur pentru fire multiple (endpoint-urile rulează în threadpool)


class SplitError(Exception):
    """PDF-ul nu se poate împărți acum (prea multe pagini, AI-ul nu răspunde de la prima cerere): nu se salvează nimic,
    ca fișierul să poată fi încărcat din nou mai târziu."""


class SplitAIError(SplitError):
    """AI-ul n-a răspuns la primul lot de pagini (cota zilnică, serviciul căzut)."""


@dataclass
class Part:
    data: bytes
    pages: list[int]  # indicii paginilor din fișierul original, de la 0
    number: str | None = None  # seria + numărul văzute la împărțire (doar informativ)
    ungrouped: bool = False  # AI-ul s-a oprit înainte de pagină: pagina e document separat, negrupată


@dataclass
class Head:
    page: int  # de la 0
    blank: bool = False
    new_document: bool = False
    number: str | None = None  # seria + numărul, cum se văd
    page_x: int | None = None  # „pagina X din Y”
    unknown: bool = False  # AI-ul n-a răspuns pentru pagină: rămâne document separat
    extra: dict[str, Any] = field(default_factory=dict)


# ───────────────────────── stratul de text ─────────────────────────

_L = "A-ZĂÂÎȘȚŞŢ"
SERIA_RE = re.compile(rf"(?i:seri[ae])\s*[:.]?\s*([{_L}]{{2,4}})\s*(?:(?i:nr)\.?|№|N\s?o)?\s*[:.]?\s*(\d{{6,10}})(?!\d)")
GLUED_RE = re.compile(rf"(?<![{_L}A-Za-z0-9])([{_L}]{{2,4}})(\d{{6,10}})(?!\d)")
NOT_SERIES = {"TVA", "TEL", "NR", "MDL", "IDNO", "IDNP", "IBAN", "COD", "CF", "MD", "EUR", "USD", "RON", "FAX", "BIC", "SWIFT", "CUI"}
PAGE_RE = re.compile(r"(?i)(?:pagina|pag\.?|page|стр\.?|страница|лист)\s*(\d{1,3})\s*(?:din|из|of|/|de)\s*(\d{1,3})")
BARE_PAGE_RE = re.compile(r"(?m)^\s*(\d{1,2})\s*/\s*(\d{1,2})\s*$")


def find_number(text: str) -> str | None:
    """Seria + numărul facturii fiscale din text: întâi „Seria EAA nr. 1234567”, apoi forma lipită „EBP000685705”."""
    for rx in (SERIA_RE, GLUED_RE):
        for m in rx.finditer(text or ""):
            if m.group(1).upper() not in NOT_SERIES:
                return f"{m.group(1).upper()}{m.group(2)}"
    return None


def find_page_x(text: str) -> int | None:
    """„pagina 2 din 3”, „Стр. 2 из 3” sau „2/3” singur pe rând → 2 (dacă X ≤ Y)."""
    for rx in (PAGE_RE, BARE_PAGE_RE):
        for m in rx.finditer(text or ""):
            x, y = int(m.group(1)), int(m.group(2))
            if 1 <= x <= y and y > 1:
                return x
    return None


def _meaningful(text: str) -> bool:
    return len(re.findall(r"\w", text or "")) >= MIN_TEXT


def text_heads(texts: list[str]) -> list[Head] | None:
    """Capetele paginilor din stratul de text; None dacă textul nu ajunge (pagini fără text, fără număr pe prima pagină
    sau pagini care nu au nici număr, nici „pagina X din Y” — atunci decide AI-ul)."""
    if not texts or not all(_meaningful(t) for t in texts):
        return None
    heads = []
    for i, t in enumerate(texts):
        number, page_x = find_number(t), find_page_x(t)
        heads.append(Head(page=i, new_document=bool(number) and (page_x or 1) == 1, number=number, page_x=page_x))
    if heads[0].number is None or any(h.number is None and h.page_x is None for h in heads[1:]):
        return None
    return heads


# ───────────────────────── AI ─────────────────────────

PAGE_TOOL = {
    "name": "page_heads",
    "description": "Pentru fiecare pagină primită: dacă e goală, dacă începe un document nou și datele din antet.",
    "input_schema": {
        "type": "object",
        "properties": {
            "pages": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "page": {"type": "integer", "description": "numărul paginii, cum e dat în text"},
                        "blank": {"type": "boolean", "description": "pagină goală (verso alb, fără conținut)"},
                        "new_document": {"type": "boolean", "description": "aici începe alt document decât pe pagina precedentă"},
                        "doc_type": {"type": "string", "enum": ["invoice", "receipt", "act", "contract", "other"]},
                        "series": {"type": "string", "description": "seria (litere), ex. EAA"},
                        "number": {"type": "string", "description": "numărul documentului (cifre)"},
                        "supplier_idno": {"type": "string"},
                        "supplier_name": {"type": "string"},
                        "page_x": {"type": "integer", "description": "X din „pagina X din Y”, dacă e tipărit"},
                        "page_y": {"type": "integer", "description": "Y din „pagina X din Y”"},
                    },
                    "required": ["page"],
                },
            }
        },
        "required": ["pages"],
    },
}
SYSTEM = (
    "Primești paginile scanate, în ordine, dintr-un pachet de documente contabile din Republica Moldova (facturi fiscale, "
    "acte, bonuri), câte unul sau mai multe pe pagină. Nu citești conținutul, doar împarți pachetul: pentru FIECARE "
    "pagină spui dacă e goală, dacă începe un document nou și, dacă se vede în antet, seria (litere, ex. EAA, EBP) și "
    "numărul facturii, IDNO-ul (13 cifre) și denumirea furnizorului, „pagina X din Y”. Pagina a doua a aceleiași facturi "
    "(tabelul continuă, antetul repetat cu același număr) NU e document nou. Ce nu se vede se omite; nu inventa."
)


def _render(pdf, i: int) -> bytes:
    page = pdf[i]
    w, h = page.get_size()
    scale = max(0.5, min(2.0, LONG_SIDE / max(w, h, 1)))
    out = io.BytesIO()
    page.render(scale=scale, grayscale=True).to_pil().save(out, format="PNG", optimize=True)
    return out.getvalue()


def _looks_blank(pdf, i: int) -> bool:
    """Verificarea locală a paginii „goale” spuse de AI: aproape fără pixeli închiși. Altfel pagina se păstrează
    (o factură scoasă din greșeală s-ar pierde fără urmă)."""
    img = pdf[i].render(scale=0.25, grayscale=True).to_pil().convert("L")
    hist = img.histogram()
    return sum(hist[:160]) <= 0.004 * max(1, img.width * img.height)


def _as_int(v) -> int | None:
    try:
        return int(v) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def _head_from(p: dict, i: int) -> Head:
    series = re.sub(r"[^\w]", "", str(p.get("series") or "")).upper()
    number = re.sub(r"\s+", "", str(p.get("number") or ""))
    full = (number if series and number.upper().startswith(series) else f"{series}{number}") if number else None
    return Head(page=i, blank=bool(p.get("blank")), new_document=bool(p.get("new_document")), number=full or None,
                page_x=_as_int(p.get("page_x")),
                extra={k: p.get(k) for k in ("doc_type", "supplier_idno", "supplier_name", "page_y") if p.get(k)})  # fmt: skip


def ai_heads(pdf, llm, n: int) -> list[Head]:
    """Capetele paginilor de la AI, în loturi. Dacă primul lot nu primește răspuns: `SplitAIError` (nu se salvează
    nimic). La o eroare mai târziu AI-ul nu se mai cheamă: paginile rămase sunt „necunoscute” (câte un document)."""
    heads: list[Head] = []
    prev = ""
    for start in range(0, n, BATCH):
        idx = list(range(start, min(n, start + BATCH)))
        images: dict[int, bytes] = {}
        with _PDFIUM:
            for i in idx:
                try:
                    images[i] = _render(pdf, i)
                except Exception:  # noqa: BLE001 - pagina care nu se desenează rămâne document separat
                    pass
        blocks: list[dict] = []
        if prev:
            blocks.append({"type": "text", "text": f"Pagina precedentă ({start}): {prev}."})
        for i in idx:
            if i in images:
                blocks.append({"type": "text", "text": f"Pagina {i + 1}:"})
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                           "data": base64.b64encode(images[i]).decode()}})  # fmt: skip
        shown = [i for i in idx if i in images]
        call, why = None, "AI-ul nu a răspuns la împărțirea PDF-ului."
        if shown:
            blocks.append({"type": "text", "text": f"Apelează page_heads cu câte un element pentru paginile {shown[0] + 1}–{shown[-1] + 1}."})
            try:
                reply = llm.complete(SYSTEM, [{"role": "user", "content": blocks}], [PAGE_TOOL])
                call = next((c for c in reply.tool_calls if c.name == "page_heads"), None)
            except LLMError as exc:
                why = str(exc)
        if call is None and shown:
            if not heads:
                raise SplitAIError(why)
            heads += [Head(page=i, unknown=True) for i in range(start, n)]
            return heads
        got: dict[int, dict] = {}
        items = [p for p in ((call.input or {}).get("pages") or [] if call else []) if isinstance(p, dict)]
        numbered = any((_as_int(p.get("page")) or 0) - 1 in shown for p in items)
        for k, p in enumerate(items):
            num = _as_int(p.get("page"))
            if numbered:
                i = num - 1 if num is not None and num - 1 in shown else None
            else:  # modelul a numerotat altfel (1–8 la fiecare lot): după poziție, dacă numărul se potrivește
                i = shown[k] if len(items) == len(shown) else None
            if i is not None:
                got.setdefault(i, p)
        for i in idx:
            h = _head_from(got[i], i) if i in got else Head(page=i, unknown=True)
            if h.blank:
                with _PDFIUM:
                    try:
                        h.blank = _looks_blank(pdf, i)
                    except Exception:  # noqa: BLE001
                        h.blank = False
            heads.append(h)
        last = heads[-1]
        prev = ("goală" if last.blank else "necunoscută" if last.unknown else
                f"documentul {last.number or 'fără număr'}" + (f", pagina {last.page_x}" if last.page_x else ""))  # fmt: skip
    return heads


# ───────────────────────── gruparea ─────────────────────────


def _same(a: str | None, b: str | None) -> bool:
    """Același număr: fără deosebire de spații / zerouri; seria lipsă pe una din părți se tolerează."""
    if not a or not b:
        return False
    ka, kb = _key(a), _key(b)
    if ka == kb:
        return True
    (la, da), (lb, db_) = (re.match(r"(\D*)0*(.*)", k).groups() for k in (ka, kb))
    return bool(da) and da == db_ and (not la or not lb)


def group(heads: list[Head], *, unmarked_continue: bool = True) -> list[list[Head]]:
    """Grupele de pagini, câte una pe document. Ordinea regulilor: același număr → continuare; alt număr (ambele
    citite) → document nou; „pagina X din Y” cu X > 1 → continuare; altfel ce spune `new_document`."""
    groups: list[list[Head]] = []
    cur: list[Head] | None = None
    cur_no: str | None = None
    for h in heads:
        if h.blank:
            continue
        if h.unknown:
            groups.append([h])
            cur, cur_no = None, None  # pagina necunoscută stă singură; următoarea începe alt document
            continue
        if cur is None:
            start = True
        elif _same(h.number, cur_no):
            start = False
        elif h.number and cur_no:
            start = True
        elif (h.page_x or 0) > 1:
            start = False
        else:
            start = h.new_document or not unmarked_continue
        if start:
            cur = [h]
            groups.append(cur)
            cur_no = h.number
        else:
            cur.append(h)
            cur_no = cur_no or h.number
    return groups


# ───────────────────────── împărțirea ─────────────────────────


def _build(pdf, pages: list[int]) -> bytes:
    import pypdfium2 as pdfium

    new = pdfium.PdfDocument.new()
    new.import_pages(pdf, pages)
    out = io.BytesIO()
    new.save(out)
    return out.getvalue()


def split_pdf(data: bytes, reader=None, mime: str = "application/pdf") -> list[Part]:
    """Părțile PDF-ului, câte una pe factură. O singură parte (cu fișierul neschimbat) când nu e nimic de împărțit:
    nu e PDF, are o pagină, nu se poate deschide sau toate paginile sunt același document. `SplitError` când nu se
    poate împărți acum (peste MAX_PAGES pagini, AI-ul nu răspunde deloc): atunci nu se salvează nimic."""
    whole = [Part(data=data, pages=[])]
    if mime != "application/pdf" or not data.startswith(b"%PDF"):
        return whole
    import pypdfium2 as pdfium

    try:
        with _PDFIUM:
            pdf = pdfium.PdfDocument(data)
            n = len(pdf)
            texts = [] if n <= 1 or n > MAX_PAGES else [pdf[i].get_textpage().get_text_range() or "" for i in range(n)]
    except Exception:  # noqa: BLE001 - PDF stricat / criptat: se păstrează întreg, ca până acum
        return whole
    if n <= 1:
        return whole
    if n > MAX_PAGES:
        raise SplitError(f"PDF-ul are {n} pagini (cel mult {MAX_PAGES}): împărțiți-l în fișiere mai mici, de exemplu pe luni.")
    heads = text_heads(texts)
    if heads is None:
        llm = getattr(reader, "llm", None)
        if llm is not None:
            heads = ai_heads(pdf, llm, n)
        elif any(find_number(t) for t in texts):
            heads = [Head(page=i, number=find_number(t), new_document=bool(find_number(t)), page_x=find_page_x(t))
                     for i, t in enumerate(texts)]  # fmt: skip
        elif reader is not None and n > 5:
            # furnizorul nu poate împărți (Azure): un pachet mare se ia pagină cu pagină, altfel s-ar citi doar începutul
            heads = [Head(page=i, unknown=True) for i in range(n)]
        else:
            return whole
    groups = group(heads)
    if len(groups) <= 1:
        return whole
    parts = []
    try:
        with _PDFIUM:
            for g in groups:
                pages = [h.page for h in g]
                parts.append(Part(data=_build(pdf, pages), pages=pages, number=next((h.number for h in g if h.number), None),
                                  ungrouped=all(h.unknown for h in g)))  # fmt: skip
    except Exception:  # noqa: BLE001 - o parte nu se poate construi: fișierul rămâne întreg
        return whole
    return parts


def part_name(file_name: str, k: int, pages: list[int]) -> str:
    """„scan_luna3 — factura 4 (pag. 7-8).pdf” (paginile de la 1); extensia rămâne la final, pentru stocare."""
    stem = file_name[:-4] if file_name.lower().endswith(".pdf") else file_name
    a, b = pages[0] + 1, pages[-1] + 1
    tail = f" — factura {k} (pag. {a}-{b}).pdf" if b > a else f" — factura {k} (pag. {a}).pdf"
    return stem[: 200 - len(tail)] + tail
