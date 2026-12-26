"""PDF-ul din scaner cu mai multe facturi se împarte în câte un document pe factură: din stratul de text (fără AI) sau,
la scanurile doar imagine, cu AI pe loturi de pagini. Date fictive."""

import base64
import io
import uuid

import pypdfium2 as pdfium
import pytest

from app.ai.providers import AnthropicReader
from app.assistant.llm import LLMError, LLMReply, ToolCall
from app.catalogs.models import Counterparty
from app.fix6 import scans
from app.fix6.split import Head, find_number, find_page_x, group, split_pdf
from app.main import app
from app.storage import service
from app.storage.fake import InMemoryStorage
from app.storage.models import StorageConnection
from tests.conftest import auth_headers, make_accounts, make_org, make_user

PDF_MIME = "application/pdf"


def text_pdf(pages: list[list[str]]) -> bytes:
    """PDF minimal cu text (Helvetica) pe fiecare pagină, scris de mână."""
    n = len(pages)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [" + " ".join(f"{3 + 2 * i} 0 R" for i in range(n)) + f"] /Count {n} >>"]  # fmt: skip
    font = 3 + 2 * n
    for i, lines in enumerate(pages):
        ops = ["BT", "/F1 11 Tf", "14 TL", "50 800 Td"]
        ops += ["(" + ln.replace("(", "\\(").replace(")", "\\)") + ") Tj T*" for ln in lines]
        stream = "\n".join([*ops, "ET"])
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font} 0 R >> >> "
                    f"/Contents {4 + 2 * i} 0 R >>")  # fmt: skip
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out, offs = b"%PDF-1.4\n", []
    for k, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{k} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in offs).encode()
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def image_pdf(n: int) -> bytes:
    """PDF fără text (ca un scan doar imagine): pagini goale pentru PDFium, „citite” de AI-ul fals."""
    pdf = pdfium.PdfDocument.new()
    for _ in range(n):
        pdf.new_page(595, 842)
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def pages_of(data: bytes) -> int:
    return len(pdfium.PdfDocument(data))


BODY = ["Furnizor: SRL Exemplu Fictiv, IDNO 1099000000011, cod TVA 0999123, tel 22123456",
        "Cumparator: AO Demo Test, IDNO 1099000000022", "Denumirea marfii   cantitatea   pretul   suma"]  # fmt: skip
INVOICES = [["FACTURA FISCALA Seria EAA nr. 1234567", *BODY],
            ["FACTURA FISCALA EBP000685705", *BODY, "pagina 1 din 2"],
            ["FACTURA FISCALA EBP000685705 (continuare)", *BODY, "pagina 2 din 2"],
            ["FACTURA FISCALA Seria AAZ 7270039", *BODY]]  # fmt: skip


class FakeLLM:
    """`page_heads`: câte o listă de pagini pe lot (sau o excepție); `fill_fields`: câmpurile pe rând."""

    def __init__(self, batches=(), fields=()):
        self.batches = list(batches)
        self.fields = list(fields)
        self.calls = []

    def complete(self, system, messages, tools):
        name = tools[0]["name"]
        self.calls.append(name)
        if name == "page_heads":
            got = self.batches.pop(0)
            if isinstance(got, Exception):
                raise got
            return LLMReply(tool_calls=[ToolCall("p", "page_heads", {"pages": got})])
        return LLMReply(tool_calls=[ToolCall("f", "fill_fields", self.fields.pop(0))] if self.fields else [])


# ───────────── reguli ─────────────


def test_split_numarul_si_pagina_din_text():
    assert find_number("FACTURA Seria EAA nr. 1234567 din 05.03.2026") == "EAA1234567"
    assert find_number("Seria: AAZ № 7270039") == "AAZ7270039"
    assert find_number("e-Factura EBP000685705") == "EBP000685705"
    # codul TVA, telefonul, IBAN-ul și IDNO-ul nu sunt numere de factură
    assert find_number("cod TVA 0999123, TVA0999123, tel 22123456, MD24AG000225100013104168, IDNO 1099000000011") is None
    assert find_page_x("pagina 2 din 3") == 2 and find_page_x("Стр. 1 из 2") == 1 and find_page_x("x\n 2/3 \ny") == 2
    assert find_page_x("data 1/12/2026") is None and find_page_x("pagina 4 din 3") is None


def test_split_gruparea():
    heads = [Head(0, new_document=True, number="EAA1"), Head(1, blank=True), Head(2, new_document=True, number="EAA 0001"),
             Head(3, new_document=False, number="EAA2"), Head(4, page_x=2), Head(5, new_document=True, number="1"),
             Head(6, unknown=True), Head(7)]  # fmt: skip
    # același număr (zerouri / spații) continuă; alt număr începe altul chiar dacă AI zice „continuare”; seria lipsă se tolerează
    assert [[h.page for h in g] for g in group(heads)] == [[0, 2], [3, 4], [5], [6], [7]]


def test_split_fara_impartire_pentru_o_pagina_poze_si_pdf_stricat():
    one = text_pdf([INVOICES[0]])
    for data, mime in ((one, PDF_MIME), (b"\xff\xd8\xff poza", "image/jpeg"), (b"%PDF-1.4 stricat", PDF_MIME)):
        parts = split_pdf(data, AnthropicReader(FakeLLM()), mime)
        assert len(parts) == 1 and parts[0].data == data


# ───────────── stratul de text ─────────────


def test_split_din_stratul_de_text_fara_ai():
    llm = FakeLLM()
    parts = split_pdf(text_pdf(INVOICES), AnthropicReader(llm))
    assert [p.pages for p in parts] == [[0], [1, 2], [3]]
    assert [p.number for p in parts] == ["EAA1234567", "EBP000685705", "AAZ7270039"]
    assert [pages_of(p.data) for p in parts] == [1, 2, 1]
    assert llm.calls == []  # textul ajunge: nicio cerere AI


def test_split_text_aceeasi_factura_pe_mai_multe_pagini_ramane_intreaga():
    data = text_pdf([INVOICES[1], INVOICES[2]])
    parts = split_pdf(data, None)
    assert len(parts) == 1 and parts[0].data == data


# ───────────── AI ─────────────


def test_split_cu_ai_pe_loturi_pagina_goala_antet_repetat_si_pagina_lipsa():
    first = [{"page": 1, "new_document": True, "series": "EAA", "number": "0000001"},
             {"page": 2, "blank": True},  # verso alb
             {"page": 3, "new_document": True, "series": "EAA", "number": "1"},  # antet repetat pe pagina 2
             {"page": 4, "new_document": True, "series": "EAA", "number": "2", "page_x": 1, "page_y": 2},
             {"page": 5, "page_x": 2},
             {"page": 6, "new_document": False, "number": "3"},  # „continuare”, dar alt număr: alt document
             {"page": 7, "new_document": True}]  # pagina 8 lipsește din răspuns: rămâne singură
    second = [{"page": 9, "new_document": True, "series": "EAA", "number": "5"}, {"page": 10, "page_x": 2},
              {"page": 11, "new_document": True, "number": "6"}]  # fmt: skip
    llm = FakeLLM([first, second])
    parts = split_pdf(image_pdf(11), AnthropicReader(llm))
    assert [p.pages for p in parts] == [[0, 2], [3, 4], [5], [6], [7], [8, 9], [10]]
    assert llm.calls == ["page_heads", "page_heads"]  # 8 pagini pe cerere


def test_split_ai_cade_la_mijloc_restul_paginilor_cate_una():
    llm = FakeLLM([[{"page": i, "new_document": i in (1, 5), "number": "7" if i < 5 else "8"} for i in range(1, 9)],
                   LLMError("Limita gratuită Gemini a fost atinsă.")])  # fmt: skip
    parts = split_pdf(image_pdf(20), AnthropicReader(llm))
    assert [p.pages for p in parts] == [[0, 1, 2, 3], [4, 5, 6, 7], *[[i] for i in range(8, 20)]]
    assert sum(len(p.pages) for p in parts) == 20  # nicio pagină pierdută
    assert llm.calls == ["page_heads", "page_heads"]  # după eroare AI-ul nu se mai cheamă


def test_split_furnizor_fara_llm_pachetul_mare_pagina_cu_pagina():
    class Other:
        def read(self, content, mime_type):
            return {}

    assert len(split_pdf(image_pdf(3), Other())) == 1  # pachet mic: se citește întreg, ca până acum
    assert [p.pages for p in split_pdf(image_pdf(7), Other())] == [[i] for i in range(7)]
    assert len(split_pdf(image_pdf(7), None)) == 1  # fără AI: nimic de decis


# ───────────── încărcarea ─────────────


@pytest.fixture
def env(db):
    user = make_user(db, "split@test.md")
    org = make_org(db, user, "AO Pachet Scanat")
    acc = make_accounts(db, org, "628", "521")
    cp = Counterparty(organization_id=org.id, name="SRL Exemplu Fictiv", idno="1099000000011")
    db.add(cp)
    db.flush()
    yield user, org, acc, cp, auth_headers(user), f"/organizations/{org.id}"
    app.dependency_overrides.pop(scans.optional_reader, None)
    app.dependency_overrides.pop(scans.invoice_reader, None)


def upload(client, base, h, data, name="scan_luna3.pdf"):
    return client.post(f"{base}/scanned-documents", headers=h,
                       json={"file_name": name, "mime_type": PDF_MIME, "content_base64": base64.b64encode(data).decode()})  # fmt: skip


def test_split_incarcarea_creeaza_cate_un_document_si_refuza_acelasi_fisier(client, env):
    user, org, acc, cp, h, base = env
    llm = FakeLLM([[{"page": 1, "new_document": True, "number": "11"}, {"page": 2, "blank": True},
                    {"page": 3, "new_document": True, "number": "12"}, {"page": 4, "page_x": 2}]])  # fmt: skip
    app.dependency_overrides[scans.optional_reader] = lambda: AnthropicReader(llm)
    data = image_pdf(4)
    r = upload(client, base, h, data)
    assert r.status_code == 201, r.text
    out = r.json()
    assert len(out["parts"]) == 2 and out["parts"][0] == out["id"]
    assert out["file_name"] == "scan_luna3 — factura 1 (pag. 1).pdf"
    listed = client.get(f"{base}/scanned-documents", headers=h).json()
    assert [s["file_name"] for s in listed] == ["scan_luna3 — factura 1 (pag. 1).pdf", "scan_luna3 — factura 2 (pag. 3-4).pdf"]
    second = client.get(f"{base}/scanned-documents/{out['parts'][1]}/file", headers=h)
    assert second.status_code == 200 and pages_of(second.content) == 2
    # același fișier încă o dată: refuzat înainte de împărțire, fără cereri AI
    again = upload(client, base, h, data, "copie.pdf")
    assert again.status_code == 409 and llm.calls == ["page_heads"]
    # PDF peste 10 MB trece (limita PDF e 50 MB); poza peste 10 MB nu
    big = client.post(f"{base}/scanned-documents", headers=h, json={"file_name": "p.jpg", "mime_type": "image/jpeg",
                      "content_base64": base64.b64encode(b"\xff" * (10 * 1024 * 1024 + 1)).decode()})  # fmt: skip
    assert big.status_code == 422


def test_split_factura_deja_din_efactura_e_prinsa_la_validare(client, env):
    user, org, acc, cp, h, base = env
    # factura venită din e-Factura: seria separată, numărul cu zerouri
    inv = {"doc_number": "000685705", "series": "EBP", "doc_date": "2026-03-05", "counterparty_id": str(cp.id),
           "lines": [{"description": "Servicii", "amount": "100.00", "line_kind": "service", "account_id": str(acc["628"].id)}]}  # fmt: skip
    assert client.post(f"{base}/invoices", json=inv, headers=h).status_code == 201
    app.dependency_overrides[scans.optional_reader] = lambda: None  # fără AI: împărțirea din text
    out = upload(client, base, h, text_pdf(INVOICES)).json()
    assert len(out["parts"]) == 3
    common = {"document_type": "invoice", "supplier_idno": "1099000000011", "doc_date": "2026-03-05", "total_amount": 100, "currency": "MDL"}
    llm = FakeLLM(fields=[{**common, "series": "EAA", "doc_number": "1234567"}, {**common, "series": "EBP", "doc_number": "000685705"},
                          {**common, "series": "AAZ", "doc_number": "7270039"}])  # fmt: skip
    app.dependency_overrides[scans.invoice_reader] = lambda: AnthropicReader(llm)
    for doc_id in out["parts"]:
        assert client.post(f"{base}/scanned-documents/{doc_id}/extract", headers=h).status_code == 200
    first, dup, third = (client.post(f"{base}/scanned-documents/{d}/validate", headers=h) for d in out["parts"])
    assert first.status_code == 200 and third.status_code == 200
    assert dup.status_code == 409 and "685705" in dup.json()["detail"]


def test_split_preluarea_din_drive_numara_facturile(client, db, env, monkeypatch):
    user, org, acc, cp, h, base = env
    mem = InMemoryStorage()
    monkeypatch.setattr(service, "_factory_override", lambda conn: mem)
    monkeypatch.setattr(service, "dispatcher", lambda *_: None)
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", is_active=True, is_default=True))
    db.flush()
    mem.put("De încărcat/2026-03/a_pachet.pdf", text_pdf(INVOICES))
    mem.put("De încărcat/2026-03/b_alta.pdf", b"%PDF-1.4 alta")
    common = {"document_type": "invoice", "doc_date": "2026-03-05", "total_amount": 50, "currency": "MDL"}
    llm = FakeLLM(fields=[{**common, "doc_number": str(n)} for n in range(1, 5)])
    monkeypatch.setattr(scans, "get_invoice_reader", lambda: AnthropicReader(llm))
    monkeypatch.setattr(scans, "INBOX_BATCH", 2)  # pragul în facturi: pachetul început se termină, următorul fișier așteaptă
    out = client.post(f"{base}/scanned-documents/drive-inbox", headers=h).json()
    assert (out["files"], out["imported"], out["split"], out["recognized"], out["left"]) == (1, 3, 1, 3, 1), out
    assert llm.calls == ["fill_fields"] * 3
    rest = client.post(f"{base}/scanned-documents/drive-inbox", headers=h).json()
    assert (rest["imported"], rest["left"]) == (1, 0)
    assert len(client.get(f"{base}/scanned-documents", headers=h).json()) == 4


def test_split_ai_numeroteaza_altfel_paginile_se_iau_dupa_pozitie():
    first = [{"page": i, "new_document": i == 1, "number": "21" if i == 1 else None} for i in range(1, 9)]
    second = [{"page": 1, "new_document": True, "number": "22"}, {"page": 2, "page_x": 2}]  # 1–2 în loc de 9–10
    parts = split_pdf(image_pdf(10), AnthropicReader(FakeLLM([first, second])))
    assert [p.pages for p in parts] == [list(range(8)), [8, 9]]


def test_split_ai_cade_de_la_inceput_nu_salveaza_nimic_si_se_poate_reincerca(client, env):
    user, org, acc, cp, h, base = env
    data = image_pdf(3)
    app.dependency_overrides[scans.optional_reader] = lambda: AnthropicReader(FakeLLM([LLMError("Limita zilnică gratuită Gemini a fost atinsă.")]))
    r = upload(client, base, h, data)
    assert r.status_code == 502 and "Limita zilnică" in r.json()["detail"]
    assert client.get(f"{base}/scanned-documents", headers=h).json() == []
    llm = FakeLLM([[{"page": 1, "new_document": True, "number": "31"}, {"page": 2, "new_document": True, "number": "32"},
                    {"page": 3, "page_x": 2}]])  # fmt: skip
    app.dependency_overrides[scans.optional_reader] = lambda: AnthropicReader(llm)
    again = upload(client, base, h, data)
    assert again.status_code == 201 and len(again.json()["parts"]) == 2


def test_split_ai_cade_la_mijloc_avertizeaza_la_incarcare(client, env):
    user, org, acc, cp, h, base = env
    llm = FakeLLM([[{"page": i, "new_document": True, "number": str(40 + i)} for i in range(1, 9)], LLMError("Gemini nu răspunde.")])
    app.dependency_overrides[scans.optional_reader] = lambda: AnthropicReader(llm)
    out = upload(client, base, h, image_pdf(10)).json()
    assert len(out["parts"]) == 10 and "de la 9" in out["split_warning"]


def test_split_drive_fara_citire_tot_imparte(client, db, env, monkeypatch):
    user, org, acc, cp, h, base = env
    mem = InMemoryStorage()
    monkeypatch.setattr(service, "_factory_override", lambda conn: mem)
    monkeypatch.setattr(service, "dispatcher", lambda *_: None)
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", is_active=True, is_default=True))
    db.flush()
    mem.put("De încărcat/pachet.pdf", image_pdf(3))
    llm = FakeLLM([[{"page": 1, "new_document": True, "number": "51"}, {"page": 2, "new_document": True, "number": "52"},
                    {"page": 3, "new_document": True, "number": "53"}]])  # fmt: skip
    monkeypatch.setattr(scans, "get_invoice_reader", lambda: AnthropicReader(llm))
    out = client.post(f"{base}/scanned-documents/drive-inbox?extract=false", headers=h).json()
    assert (out["imported"], out["split"], out["recognized"], len(out["document_ids"])) == (3, 1, 0, 3), out
    assert llm.calls == ["page_heads"]


def test_split_sincronizarea_sursei_creeaza_cate_un_document(client, db, env, tmp_path, monkeypatch):
    from app.core.config import get_settings
    from app.fix6.sync import sync_source

    user, org, acc, cp, h, base = env
    root = tmp_path / "scanari"
    (root / "org").mkdir(parents=True)
    monkeypatch.setattr(get_settings(), "document_sync_root", str(root))
    (root / "org" / "pachet.pdf").write_bytes(text_pdf(INVOICES))
    src = client.post(f"{base}/document-sources", headers=h,
                      json={"kind": "server_folder", "name": "Scanări", "location": str(root / "org")}).json()  # fmt: skip
    res = sync_source(db, uuid.UUID(src["id"]))
    assert (res.added, res.duplicates, res.failed) == (3, 0, 0), res.errors
    assert sync_source(db, uuid.UUID(src["id"])).duplicates == 1  # același pachet: nu se ia de două ori
    names = sorted(s["file_name"] for s in client.get(f"{base}/scanned-documents", headers=h).json())
    assert names == ["pachet — factura 1 (pag. 1).pdf", "pachet — factura 2 (pag. 2-3).pdf", "pachet — factura 3 (pag. 4).pdf"]
