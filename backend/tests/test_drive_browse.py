"""Google Drive din ecranul facturilor: răsfoirea folderelor, previzualizarea, preluarea fișierelor alese și
folderul de salvare — cu un Drive simulat (fără rețea)."""

import json
import urllib.parse

import pytest

from app.storage import service
from app.storage.gdrive import FOLDER_MIME, GoogleDriveStorage
from app.storage.models import StorageConnection
from tests.conftest import auth_headers, make_org, make_user

FILES = {
    "root": {"id": "ROOTID", "name": "My Drive", "mimeType": FOLDER_MIME},
    "F1": {"id": "F1", "name": "Facturi 2026", "mimeType": FOLDER_MIME, "parents": ["ROOTID"]},
    "P1": {"id": "P1", "name": "factura.pdf", "mimeType": "application/pdf", "size": "12", "parents": ["F1"]},
    "D1": {"id": "D1", "name": "Notițe", "mimeType": "application/vnd.google-apps.document", "parents": ["F1"]},
}
CONTENT = {"P1": b"%PDF-1.4 factura de test"}
UPLOADED: list = []


def transport(method, url, headers, body):
    if "oauth2" in url:
        return 200, json.dumps({"access_token": "t", "expires_in": 3600}).encode()
    u = urllib.parse.urlparse(url)
    if "/upload/" in url:
        UPLOADED.append(body)
        return 200, json.dumps({"id": "NEW", "webViewLink": "https://drive/x"}).encode()
    q = urllib.parse.parse_qs(u.query)
    fid = u.path.rsplit("/", 1)[-1]
    if fid != "files":
        if q.get("alt") == ["media"]:
            return 200, CONTENT[fid]
        f = FILES.get(fid) or next((x for x in FILES.values() if x["id"] == fid), None)
        return (200, json.dumps(f).encode()) if f else (404, b"{}")
    parent = q["q"][0].split("'")[1]
    parent = "ROOTID" if parent == "root" else parent
    return 200, json.dumps({"files": [f for k, f in FILES.items() if parent in f.get("parents", [])]}).encode()


@pytest.fixture
def drive(monkeypatch):
    g = GoogleDriveStorage(auth_mode="oauth", root_id=None, oauth={"client_id": "c", "client_secret": "s", "refresh_token": "r"},
                           transport=transport)  # fmt: skip
    monkeypatch.setattr(service, "_factory_override", lambda conn: g)
    return g


def test_rasfoire_previzualizare_preluare(client, db, drive, monkeypatch):
    import app.fix6.scans as scans
    from app.ai.providers import AINotConfigured

    user = make_user(db, "drive-b@exemplu.md")
    org = make_org(db, user, "SRL Drive Răsfoire")
    h, base = auth_headers(user), f"/organizations/{org.id}/drive"
    assert client.get(f"{base}/browse", headers=h).status_code == 409  # neconectat
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", is_active=True, is_default=True,
                             auth_mode="oauth", credentials_enc="x"))  # fmt: skip
    db.flush()
    top = client.get(f"{base}/browse", headers=h).json()
    assert [i["name"] for i in top["items"]] == ["Facturi 2026"] and top["path"][0]["name"] == "Drive-ul meu"
    sub = client.get(f"{base}/browse?folder=F1", headers=h).json()
    assert [i["name"] for i in sub["items"]] == ["factura.pdf"]  # documentele Google nu apar
    assert [p["name"] for p in sub["path"]] == ["Drive-ul meu", "Facturi 2026"]
    r = client.get(f"{base}/files/P1", headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")

    def no_ai():
        raise AINotConfigured("x")

    monkeypatch.setattr("app.ai.providers.get_invoice_reader", no_ai)
    out = client.post(f"{base}/import", json={"file_ids": ["P1"]}, headers=h).json()
    assert out["imported"] == 1 and out["errors"] == []
    assert client.post(f"{base}/import", json={"file_ids": ["P1"]}, headers=h).json()["duplicates"] == 1
    saved = client.put(f"{base}/save-folder", json={"folder_id": "F1"}, headers=h).json()
    assert saved == {"save_folder": "F1", "name": "Facturi 2026"}
    doc_id = out["document_ids"][0]
    res = client.post(f"{base}/save", json={"document_ids": [doc_id]}, headers=h).json()
    assert res["saved"] == 1 and res["folder"] == "F1" and b'"parents": ["F1"]' in UPLOADED[-1]
    _ = scans


def test_salvare_fisier_facut_de_program_in_mapa_aleasa(client, db, drive):
    import base64

    user = make_user(db, "drive-up@exemplu.md")
    org = make_org(db, user, "SRL Drive Salvare")
    h, base = auth_headers(user), f"/organizations/{org.id}/drive"
    body = {"file_name": "raport.xlsx", "content_base64": base64.b64encode(b"PK test").decode(), "folder_id": "F1"}
    assert client.post(f"{base}/upload", headers=h, json=body).status_code == 409  # Drive neconectat
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", is_active=True, is_default=True,
                             auth_mode="oauth", credentials_enc="x"))  # fmt: skip
    db.flush()
    UPLOADED.clear()
    r = client.post(f"{base}/upload", headers=h, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == "NEW" and r.json()["folder"] == "F1"
    assert b'"parents": ["F1"]' in UPLOADED[-1] and b"PK test" in UPLOADED[-1]
    bad = client.post(f"{base}/upload", headers=h, json={**body, "content_base64": "@@@@"})
    assert bad.status_code == 422


def test_arhiva_pe_calculator_pastreaza_google_drive(client, db, drive):
    user = make_user(db, "drive-local@exemplu.md")
    org = make_org(db, user, "SRL Drive și Local")
    h, base = auth_headers(user), f"/organizations/{org.id}"
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", is_active=True, is_default=True,
                             auth_mode="oauth", credentials_enc="x"))  # fmt: skip
    db.flush()
    r = client.put(f"{base}/storage/connection", headers=h, json={"provider": "local", "name": "Calculator", "is_active": True})
    assert r.status_code == 200 and r.json()["provider"] == "local"  # arhiva merge pe calculator
    st = client.get(f"{base}/drive/status", headers=h).json()
    assert st["connected"] is True  # Drive rămâne pentru răsfoire și „Salvează în Drive”
    assert client.get(f"{base}/drive/browse?folder=F1", headers=h).status_code == 200
    r = client.put(f"{base}/storage/connection", headers=h, json={"provider": "google_drive", "auth_mode": "oauth", "name": "Drive", "is_active": True})
    assert r.json()["provider"] == "google_drive" and r.json()["has_refresh_token"] is True  # înapoi pe Drive, tokenul păstrat
    from sqlalchemy import func, select

    n = db.scalar(select(func.count()).select_from(StorageConnection).where(StorageConnection.organization_id == org.id))
    assert n == 2
