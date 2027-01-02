"""Facturile scanate puse în Drive („De încărcat/<lună>”) se preiau singure, se recunosc și se mută în „Preluate”."""

import pytest

from app.ai.providers import AnthropicReader
from app.fix6 import scans
from app.storage import service
from app.storage.fake import InMemoryStorage
from app.storage.models import StorageConnection
from tests.conftest import auth_headers, make_org, make_user
from tests.test_fix6 import FakeLLM


@pytest.fixture
def mem(monkeypatch):
    backend = InMemoryStorage()
    monkeypatch.setattr(service, "_factory_override", lambda conn: backend)
    monkeypatch.setattr(service, "dispatcher", lambda *_: None)
    return backend


def test_preluare_din_drive(client, db, mem, monkeypatch):
    user = make_user(db, "drive@exemplu.md")
    org = make_org(db, user, "SRL Drive Demo")
    h = auth_headers(user)
    url = f"/organizations/{org.id}/scanned-documents/drive-inbox"
    assert client.post(url, headers=h).status_code == 409  # fără stocare conectată
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", is_active=True, is_default=True))
    db.flush()
    mem.put("De încărcat/2026-01/factura1.pdf", b"%PDF-1.4 unu")
    mem.put("De încărcat/2026-01/poza.JPG", b"\xff\xd8\xff poza")
    mem.put("De încărcat/2026-01/copie.pdf", b"%PDF-1.4 unu")  # același conținut: dublură
    mem.put("De încărcat/note.txt", b"x")
    llm = FakeLLM({"document_type": "invoice", "doc_number": "AB0000001", "doc_date": "2026-01-15", "total_amount": 99.5, "currency": "MDL"})
    monkeypatch.setattr(scans, "get_invoice_reader", lambda: AnthropicReader(llm))
    r = client.post(url, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["found"], out["imported"], out["recognized"], out["duplicates"]) == (4, 2, 2, 1)
    assert out["skipped"] == ["note.txt"] and out["errors"] == []
    paths = sorted(p for p, _ in mem.files.values())
    assert "De încărcat/Preluate/2026-01/factura1.pdf" in paths and "De încărcat/note.txt" in paths
    scans_list = client.get(f"/organizations/{org.id}/scanned-documents", headers=h).json()
    assert len(scans_list) == 2 and {s["status"] for s in scans_list} == {"to_review"}
    again = client.post(url, headers=h).json()  # a doua oară: nimic nou
    assert again["imported"] == 0 and again["found"] == 1


def test_folder_local_listeaza_si_muta(tmp_path):
    from app.storage.local import LocalFolderStorage

    st = LocalFolderStorage(str(tmp_path), "firma")
    assert st.list_files(["De încărcat"]) == []
    (tmp_path / "firma" / "De încărcat" / "2026-02").mkdir(parents=True)
    (tmp_path / "firma" / "De încărcat" / "2026-02" / "f.pdf").write_bytes(b"%PDF x")
    (tmp_path / "firma" / "De încărcat" / "Preluate").mkdir()
    (tmp_path / "firma" / "De încărcat" / "Preluate" / "vechi.pdf").write_bytes(b"%PDF y")
    files = st.list_files(["De încărcat"], skip="Preluate")
    assert [rel for _, rel in files] == ["2026-02/f.pdf"]
    st.move(files[0][0], ["De încărcat", "Preluate", "2026-02"], "f.pdf")
    assert st.list_files(["De încărcat"], skip="Preluate") == []
