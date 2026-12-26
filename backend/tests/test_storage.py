"""Stocarea externă a originalelor: Drive (transport simulat), folder local, coadă / reîncercări, mutare, izolare, roluri, audit."""

import base64
import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.audit.models import AuditLog
from app.core.config import get_settings
from app.core.enums import UserRole
from app.grants.models import BudgetLine, Grant
from app.storage import jobs, service
from app.storage.base import StorageError, safe_name
from app.storage.fake import InMemoryStorage
from app.storage.gdrive import GoogleDriveStorage
from app.storage.local import LocalFolderStorage
from app.storage.models import StorageConnection, StoredFile
from tests.conftest import auth_headers, make_org, make_user

PDF = b"%PDF-1.4 original"


def b64(data: bytes = PDF) -> str:
    return base64.b64encode(data).decode()


@pytest.fixture
def mem(monkeypatch):
    """Stocare în memorie + coadă captată (încărcarea o rulăm explicit, ca worker-ul)."""
    backend = InMemoryStorage()
    queued: list[uuid.UUID] = []
    monkeypatch.setattr(service, "_factory_override", lambda conn: backend)
    monkeypatch.setattr(service, "dispatcher", queued.append)
    return backend, queued


@pytest.fixture
def env(db):
    user = make_user(db, "stocare@test.md")
    org = make_org(db, user, "AO Stocare")
    grant = Grant(organization_id=org.id, code="G1", title="Proiect", funding_type="grant", currency="MDL",
                  total_amount=Decimal(1000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))  # fmt: skip
    db.add(grant)
    db.flush()
    line = BudgetLine(grant_id=grant.id, code="3.2", name="Comunicații", planned_amount=Decimal(500))
    db.add(line)
    db.flush()
    return user, org, grant, line, auth_headers(user), f"/organizations/{org.id}"


def configure(client, base, h, **kw):
    body = {"provider": "local", "name": "Test", "is_active": True, **kw}
    r = client.put(f"{base}/storage/connection", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def run_job(db, sid):
    db.flush()
    return jobs.upload_job(str(sid))


@pytest.fixture(autouse=True)
def _job_session(monkeypatch, db, connection):
    """Jobul folosește `SessionLocal`; în teste îl îndreptăm spre o sesiune proprie pe aceeași conexiune (ca la cereri)."""
    import app.core.db as core_db
    from sqlalchemy.orm import Session

    monkeypatch.setattr(core_db, "SessionLocal", lambda: Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False))


def invoice(client, base, h, line, supplier_id, number="F1"):
    return client.post(f"{base}/invoices", headers=h, json={
        "doc_number": number, "doc_date": "2026-11-05", "counterparty_id": supplier_id,
        "lines": [{"description": "Serviciu", "amount": "100.00", "line_kind": "service", "budget_line_id": str(line.id)}],
    })  # fmt: skip


def test_fara_configurare_nu_se_creeaza_nimic(client, env, mem):
    user, org, grant, line, h, base = env
    out = client.get(f"{base}/storage/connection", headers=h).json()
    assert out["configured"] is False and out["counts"] == {"pending": 0, "uploaded": 0, "error": 0}
    assert client.get(f"{base}/storage/files", headers=h).json() == []
    up = client.post("/x", headers=h)  # ruta inexistentă nu strică nimic
    assert up.status_code == 404


def test_scan_incarcat_ajunge_in_stocare_pe_cale_si_se_poate_deschide(client, db, env, mem):
    backend, queued = mem
    user, org, grant, line, h, base = env
    configure(client, base, h)
    r = client.post(f"{base}/scanned-documents", headers=h, json={"file_name": "scan1.pdf", "mime_type": "application/pdf", "content_base64": b64()})
    assert r.status_code == 201, r.text
    doc_id = r.json()["id"]
    assert len(queued) == 1  # pusă în coadă după commit
    f = client.get(f"{base}/storage/documents/{doc_id}/original", headers=h).json()
    assert f["status"] == "pending" and f["remote_path"] is None
    assert f["desired_path"].startswith("AO Stocare/Fără grant/Fără linie de buget/")
    # cât timp e în așteptare, conținutul se poate deschide din BD
    assert client.get(f"{base}/storage/files/{f['id']}/content", headers=h).content == PDF

    assert run_job(db, queued[0]) == "uploaded"
    f = client.get(f"{base}/storage/documents/{doc_id}/original", headers=h).json()
    assert f["status"] == "uploaded" and f["remote_url"].startswith("https://drive.example/") and f["last_error"] is None
    sf = db.get(StoredFile, uuid.UUID(f["id"]))
    assert sf.content is None and backend.files[sf.remote_id][1] == PDF
    assert client.get(f"{base}/storage/files/{f['id']}/content", headers=h).content == PDF  # descărcat din stocare
    assert client.get(f"{base}/storage/connection", headers=h).json()["counts"]["uploaded"] == 1


def test_reincercari_eroare_apoi_succes(client, db, env, mem):
    backend, queued = mem
    user, org, grant, line, h, base = env
    configure(client, base, h)
    doc_id = client.post(f"{base}/scanned-documents", headers=h, json={"file_name": "s.pdf", "mime_type": "application/pdf", "content_base64": b64()}).json()["id"]
    backend.fail_next = 2
    for expected_attempts in (1, 2):
        with pytest.raises(StorageError):
            run_job(db, queued[0])
        f = client.get(f"{base}/storage/documents/{doc_id}/original", headers=h).json()
        assert f["status"] == "error" and f["attempts"] == expected_attempts and "simulată" in f["last_error"]
    assert client.get(f"{base}/storage/connection", headers=h).json()["counts"]["error"] == 1
    # verificarea periodică reia fișierul cu eroare
    assert jobs.pending_ids(db) == [queued[0]]
    assert run_job(db, queued[0]) == "uploaded"
    assert client.get(f"{base}/storage/documents/{doc_id}/original", headers=h).json()["status"] == "uploaded"


def test_reincercare_manuala_si_in_lot(client, db, env, mem):
    backend, queued = mem
    user, org, grant, line, h, base = env
    configure(client, base, h)
    doc_id = client.post(f"{base}/scanned-documents", headers=h, json={"file_name": "s.pdf", "mime_type": "application/pdf", "content_base64": b64()}).json()["id"]
    backend.fail_next = 1
    with pytest.raises(StorageError):
        run_job(db, queued[0])
    fid = client.get(f"{base}/storage/documents/{doc_id}/original", headers=h).json()["id"]
    r = client.post(f"{base}/storage/files/{fid}/retry", headers=h).json()
    assert r["status"] == "pending" and r["attempts"] == 0 and len(queued) == 2
    assert client.post(f"{base}/storage/retry-failed", headers=h).json() == {"requeued": 0}


def test_mutare_la_schimbarea_liniei_si_a_grantului(client, db, env, mem):
    from app.catalogs.models import Counterparty

    backend, queued = mem
    user, org, grant, line, h, base = env
    configure(client, base, h)
    cp = Counterparty(organization_id=org.id, name="Furnizor", idno="1002600000003")
    db.add(cp)
    db.flush()
    r = invoice(client, base, h, line, str(cp.id))
    assert r.status_code == 201, r.text
    doc_id = r.json()["document_id"]
    a = client.post(f"{base}/storage/documents/{doc_id}/original", headers=h, json={"file_name": "factura.pdf", "mime_type": "application/pdf", "content_base64": b64()})
    assert a.status_code == 201, a.text
    run_job(db, queued[-1])
    sf = db.scalar(select(StoredFile).where(StoredFile.document_id == uuid.UUID(doc_id)))
    assert sf.remote_path.startswith("AO Stocare/G1 Proiect/3.2 Comunicații/2026-11/")
    assert "factură F1" in sf.remote_path and sf.remote_path.endswith("factura.pdf")
    rid, before = sf.remote_id, len(queued)

    # linie nouă în același grant → mutare (același id de fișier, fără încărcare nouă)
    line2 = BudgetLine(grant_id=grant.id, code="4.1", name="Echipament", planned_amount=Decimal(100))
    db.add(line2)
    db.flush()
    body = {"doc_number": "F1", "doc_date": "2026-11-05", "counterparty_id": str(cp.id),
            "lines": [{"description": "Serviciu", "amount": "100.00", "line_kind": "service", "budget_line_id": str(line2.id)}]}  # fmt: skip
    assert client.put(f"{base}/invoices/{doc_id}", json=body, headers=h).status_code == 200
    db.refresh(sf)
    assert sf.status == "pending" and sf.desired_path.split("/")[2] == "4.1 Echipament" and len(queued) == before + 1
    run_job(db, queued[-1])
    db.refresh(sf)
    assert sf.status == "uploaded" and sf.remote_id == rid and sf.remote_path.split("/")[2] == "4.1 Echipament"
    assert backend.calls.count("upload") == 1 and backend.calls.count("move") == 1

    # redenumirea grantului mută fișierul în folderul nou
    g = client.get(f"{base}/grants/{grant.id}", headers=h).json()
    g.update(title="Proiect redenumit")
    assert client.put(f"{base}/grants/{grant.id}", json={k: g[k] for k in ("code", "title", "funding_type", "designation_year", "currency", "total_amount", "account_id", "start_date", "end_date") if k in g}, headers=h).status_code == 200
    db.refresh(sf)
    assert sf.status == "pending" and "G1 Proiect redenumit" in sf.desired_path
    run_job(db, queued[-1])
    db.refresh(sf)
    assert sf.remote_path.split("/")[1] == "G1 Proiect redenumit" and backend.calls.count("move") == 2


def test_atasare_duplicata_si_validari(client, env, mem):
    user, org, grant, line, h, base = env
    doc = client.post(f"{base}/scanned-documents", headers=h, json={"file_name": "s.pdf", "mime_type": "application/pdf", "content_base64": b64()})  # fără stocare: fără legătură
    doc_id = doc.json()["id"]
    r = client.get(f"{base}/storage/documents/{doc_id}/original", headers=h)
    assert r.status_code == 200 and r.json() is None
    r = client.post(f"{base}/storage/documents/{doc_id}/original", headers=h, json={"file_name": "x.pdf", "content_base64": b64()})
    assert r.status_code == 409  # stocare neconfigurată
    configure(client, base, h)
    assert client.post(f"{base}/storage/documents/{doc_id}/original", headers=h, json={"file_name": "x.pdf", "content_base64": "@@@"}).status_code == 422
    assert client.post(f"{base}/storage/documents/{doc_id}/original", headers=h, json={"file_name": "x.pdf", "content_base64": b64()}).status_code == 201
    assert client.post(f"{base}/storage/documents/{doc_id}/original", headers=h, json={"file_name": "x.pdf", "content_base64": b64()}).status_code == 409


def test_backfill_si_extras_bancar(client, db, env, mem):
    backend, queued = mem
    user, org, grant, line, h, base = env
    for n in (b"%PDF-1.4 a", b"%PDF-1.4 b"):
        client.post(f"{base}/scanned-documents", headers=h, json={"file_name": "s.pdf", "mime_type": "application/pdf", "content_base64": b64(n)})
    assert client.post(f"{base}/storage/backfill", headers=h).status_code == 409  # fără configurare
    configure(client, base, h)
    assert client.post(f"{base}/storage/backfill", headers=h).json() == {"queued": 2}
    assert client.post(f"{base}/storage/backfill", headers=h).json() == {"queued": 0}
    assert client.post(f"{base}/storage/resync-paths", headers=h).json() == {"changed": 0}


def test_izolare_roluri_si_audit(client, db, env, mem):
    backend, queued = mem
    user, org, grant, line, h, base = env
    configure(client, base, h)
    doc_id = client.post(f"{base}/scanned-documents", headers=h, json={"file_name": "s.pdf", "mime_type": "application/pdf", "content_base64": b64()}).json()["id"]
    fid = client.get(f"{base}/storage/documents/{doc_id}/original", headers=h).json()["id"]

    other = make_user(db, "altul@test.md")
    org2 = make_org(db, other, "AO Alta")
    h2, base2 = auth_headers(other), f"/organizations/{org2.id}"
    assert client.get(f"{base}/storage/connection", headers=h2).status_code == 404  # nu e membru
    assert client.get(f"{base2}/storage/documents/{doc_id}/original", headers=h2).status_code == 404
    assert client.get(f"{base2}/storage/files/{fid}/content", headers=h2).status_code == 404
    assert client.post(f"{base2}/storage/files/{fid}/retry", headers=h2).status_code == 404
    assert client.get(f"{base2}/storage/files", headers=h2).json() == []

    # roluri: auditorul citește, dar nu configurează și nu reîncearcă
    from app.auth.models import OrganizationMember

    aud = make_user(db, "auditor@test.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=aud.id, role=UserRole.auditor))
    acc = make_user(db, "contabil2@test.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=acc.id, role=UserRole.accountant))
    db.flush()
    ha, hc = auth_headers(aud), auth_headers(acc)
    assert client.get(f"{base}/storage/connection", headers=ha).status_code == 200
    assert client.put(f"{base}/storage/connection", headers=ha, json={"provider": "local"}).status_code == 403
    assert client.post(f"{base}/storage/files/{fid}/retry", headers=ha).status_code == 403
    assert client.put(f"{base}/storage/connection", headers=hc, json={"provider": "local"}).status_code == 403  # setările: doar ADMIN_ROLES
    assert client.post(f"{base}/storage/files/{fid}/retry", headers=hc).status_code == 200
    assert client.post(f"{base}/storage/documents/{doc_id}/original", headers=ha, json={"file_name": "x", "content_base64": b64()}).status_code == 403

    actions = {(a.entity, a.action) for a in db.scalars(select(AuditLog).where(AuditLog.organization_id == org.id))}
    assert {("storage_connections", "create"), ("stored_files", "retry")} <= actions


def test_rls_pe_tabelele_de_stocare(db, env, mem):
    user, org, grant, line, h, base = env
    db.add(StorageConnection(organization_id=org.id, provider="local", name="c"))
    db.flush()
    other = make_user(db, "rls@test.md")
    org2 = make_org(db, other, "AO Rls")
    for t in ("storage_connections", "stored_files"):
        assert db.scalar(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = :t"), {"t": t})
    from app.core.rls import ORG_CONDITION  # noqa: F401 - politica există pe ambele tabele

    n = db.scalar(text("SELECT count(*) FROM pg_policies WHERE policyname = 'org_isolation' AND tablename IN ('storage_connections','stored_files')"))
    assert n == 2 and org2.id != org.id


def test_refresh_token_criptat_si_nu_apare_in_raspuns(client, db, env):
    user, org, grant, line, h, base = env
    out = configure(client, base, h, provider="google_drive", auth_mode="oauth", root_path="folder1", refresh_token="TOKEN-SECRET")
    assert out["has_refresh_token"] is True and "TOKEN-SECRET" not in json.dumps(out)
    c = db.scalar(select(StorageConnection).where(StorageConnection.organization_id == org.id))
    assert c.credentials_enc and "TOKEN-SECRET" not in c.credentials_enc
    assert client.put(f"{base}/storage/connection", headers=h, json={"provider": "google_drive"}).status_code == 422  # lipsește modul de autentificare


def test_verificare_conexiune_folder_local(client, env, tmp_path, monkeypatch):
    user, org, grant, line, h, base = env
    monkeypatch.setattr(get_settings(), "storage_local_root", None)
    configure(client, base, h)
    out = client.post(f"{base}/storage/connection/check", headers=h).json()
    assert out["last_check_ok"] is False and "STORAGE_LOCAL_ROOT" in out["last_check_message"]
    monkeypatch.setattr(get_settings(), "storage_local_root", str(tmp_path / "radacina"))
    out = client.post(f"{base}/storage/connection/check", headers=h).json()
    assert out["last_check_ok"] is True


def test_folder_local_incarca_muta_si_blocheaza_iesirea_din_radacina(tmp_path):
    st = LocalFolderStorage(str(tmp_path))
    ref = st.upload(["Org", "G1", "../../etc"], "a/b.pdf", b"x", None)
    assert (tmp_path / ref.remote_id).read_bytes() == b"x" and ".." not in ref.remote_id
    ref2 = st.move(ref.remote_id, ["Org", "G2"], "c.pdf")
    assert not (tmp_path / ref.remote_id).exists() and st.download(ref2.remote_id) == b"x"
    with pytest.raises(StorageError):
        st.download("../ceva")
    with pytest.raises(StorageError):
        LocalFolderStorage(None)
    assert safe_name("a/b\\c:d. ") == "a b c d"


class FakeDrive:
    """Un Drive simplificat: foldere, fișiere, token; înregistrează cererile."""

    def __init__(self):
        self.items: dict[str, dict] = {}
        self.requests: list[tuple[str, str]] = []
        self.n = 0
        self.quota_error = False

    def __call__(self, method, url, headers, body):
        from urllib.parse import parse_qs, urlparse

        u = urlparse(url)
        q = parse_qs(u.query)
        self.requests.append((method, u.path))
        if u.netloc == "oauth2.googleapis.com":
            assert b"refresh_token" in body or b"assertion" in body
            return 200, json.dumps({"access_token": "tok", "expires_in": 3600}).encode()
        assert headers["Authorization"] == "Bearer tok"
        if u.path.startswith("/upload/"):
            if self.quota_error:
                return 403, json.dumps({"error": {"errors": [{"reason": "storageQuotaExceeded"}]}}).encode()
            raw = body.decode("latin-1")
            meta = json.loads(raw.split("\r\n\r\n")[1].split("\r\n--")[0])
            self.n += 1
            fid = f"f{self.n}"
            self.items[fid] = {"name": meta["name"], "parents": meta["parents"], "mime": "file", "data": body}
            return 200, json.dumps({"id": fid, "webViewLink": f"https://drive.google.com/file/{fid}"}).encode()
        fid = u.path.rsplit("/", 1)[-1]
        if method == "GET" and u.path.endswith("/files"):
            qs = q["q"][0]
            name = qs.split("name = '")[1].split("' and")[0].replace("\\'", "'")
            parent = qs.split("and '")[1].split("' in parents")[0]
            hits = [{"id": k} for k, v in self.items.items() if v["mime"] == "folder" and v["name"] == name and parent in v["parents"]]
            return 200, json.dumps({"files": hits}).encode()
        if method == "POST":
            meta = json.loads(body)
            self.n += 1
            self.items[f"f{self.n}"] = {"name": meta["name"], "parents": meta["parents"], "mime": "folder"}
            return 200, json.dumps({"id": f"f{self.n}"}).encode()
        if method == "GET" and "alt" in q:
            return 200, b"continut"
        if method == "GET":
            if fid == "ROOT":
                return 200, json.dumps({"id": "ROOT", "name": "Contabilitate", "mimeType": "application/vnd.google-apps.folder"}).encode()
            return 200, json.dumps({"parents": self.items[fid]["parents"]}).encode()
        if method == "PATCH":
            it = self.items[fid]
            it["name"] = json.loads(body)["name"]
            it["parents"] = [p for p in it["parents"] if p not in q.get("removeParents", [""])[0].split(",")] + q["addParents"]
            return 200, json.dumps({"id": fid, "webViewLink": f"https://drive.google.com/file/{fid}"}).encode()
        return 404, b"{}"


def _rsa_pem() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def test_google_drive_cont_de_serviciu_foldere_incarcare_mutare():
    drive = FakeDrive()
    sa = {"client_email": "svc@proiect.iam.gserviceaccount.com", "private_key": _rsa_pem()}
    st = GoogleDriveStorage(auth_mode="service_account", root_id="ROOT", service_account=sa, transport=drive)
    assert "Contabilitate" in st.check()
    ref = st.upload(["AO", "G1", "O'Neil"], "f.pdf", b"abc", "application/pdf")
    assert ref.url == "https://drive.google.com/file/f4" and ref.path == "AO/G1/O'Neil/f.pdf"
    folders = [v["name"] for v in drive.items.values() if v["mime"] == "folder"]
    assert folders == ["AO", "G1", "O'Neil"]
    # al doilea fișier refolosește folderele (nu le creează din nou)
    st2 = GoogleDriveStorage(auth_mode="service_account", root_id="ROOT", service_account=sa, transport=drive)
    st2.upload(["AO", "G1", "O'Neil"], "g.pdf", b"abc", None)
    assert len([v for v in drive.items.values() if v["mime"] == "folder"]) == 3
    old_parent = drive.items[ref.remote_id]["parents"][0]
    moved = st.move(ref.remote_id, ["AO", "G2"], "nou.pdf")
    assert moved.remote_id == ref.remote_id and drive.items[ref.remote_id]["name"] == "nou.pdf"
    assert old_parent not in drive.items[ref.remote_id]["parents"]
    assert st.download(ref.remote_id) == b"continut"


def test_google_drive_erori_clare_si_configurare():
    sa = {"client_email": "x@y", "private_key": _rsa_pem()}
    with pytest.raises(StorageError, match="cheia contului de serviciu"):
        GoogleDriveStorage(auth_mode="service_account", root_id="R", service_account=None)
    with pytest.raises(StorageError, match="unitate partajată"):
        GoogleDriveStorage(auth_mode="service_account", root_id=None, service_account=sa)
    with pytest.raises(StorageError, match="OAuth"):
        GoogleDriveStorage(auth_mode="oauth", root_id=None, oauth={"client_id": "a"})
    drive = FakeDrive()
    drive.quota_error = True
    st = GoogleDriveStorage(auth_mode="oauth", root_id=None, oauth={"client_id": "a", "client_secret": "b", "refresh_token": "c"}, transport=drive)
    with pytest.raises(StorageError, match="spațiu"):
        st.upload([], "f.pdf", b"x", None)
    bad = GoogleDriveStorage(auth_mode="oauth", root_id=None, oauth={"client_id": "a", "client_secret": "b", "refresh_token": "c"}, transport=lambda *a: (400, b"{}"))
    with pytest.raises(StorageError, match="autentificarea"):
        bad.check()
