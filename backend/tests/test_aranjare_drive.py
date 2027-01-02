"""„Aranjează documentele în Drive” (pe proiect / linie; fără proiect: an / fel), idempotent, cu previzualizare și
varianta zip; „Import mape confirmative” (potrivire după număr / sumă / dată / partener, confirmare). Drive simulat."""

import base64
import io
import uuid
import zipfile
from datetime import date

from sqlalchemy import select

from app.catalogs.models import Counterparty
from app.core.enums import DocumentType
from app.documents.models import Document
from app.fix6.models import ScannedFile
from app.storage.arrange import ATTACHED_NOTE, clues
from app.storage.models import StoredFile
from tests.test_storage import (  # noqa: F401 — fixture-urile comune
    PDF,
    _job_session,
    b64,
    configure,
    env,
    invoice,
    mem,
    run_job,
)


def _setup(client, db, env, with_storage=True):  # noqa: F811
    user, org, grant, line, h, base = env
    cp = Counterparty(organization_id=org.id, name="SRL Furnizor Fictiv", idno="1099000000028")
    db.add(cp)
    db.flush()
    if with_storage:
        configure(client, base, h)
    inv = invoice(client, base, h, line, str(cp.id)).json()["document_id"]
    if with_storage:
        r = client.post(f"{base}/storage/documents/{inv}/original", headers=h,
                        json={"file_name": "scan factura.pdf", "mime_type": "application/pdf", "content_base64": b64()})  # fmt: skip
        assert r.status_code == 201, r.text
    # un act fără proiect, cu scan local (încărcat înainte de configurarea stocării)
    act = Document(organization_id=org.id, type=DocumentType.act, doc_number="A-7", doc_date=date(2026, 3, 2), counterparty_id=cp.id,
                   file_name="act.jpg", mime_type="image/jpeg")  # fmt: skip
    db.add(act)
    db.flush()
    db.add(ScannedFile(document_id=act.id, organization_id=org.id, content=b"JPEG-act"))
    db.flush()
    return inv, str(act.id), cp


def test_previzualizare_aplicare_idempotenta(client, db, env, mem):  # noqa: F811
    backend, queued = mem
    user, org, grant, line, h, base = env
    inv, act, cp = _setup(client, db, env)
    run_job(db, queued[-1])
    old = db.scalar(select(StoredFile).where(StoredFile.document_id == uuid.UUID(inv)))
    assert old.remote_path.split("/")[3] == "2026-11"  # aranjarea de până acum: pe lună

    r = client.get(f"{base}/storage/arrange/preview", headers=h)
    assert r.status_code == 200, r.text
    items = {i["document_id"]: i for i in r.json()["items"]}
    assert items[inv]["action"] == "move"
    assert items[inv]["path"] == "AO Stocare/G1 – Proiect/3.2 – Comunicații/2026-11-05 factură F1 SRL Furnizor Fictiv.pdf"
    assert items[act]["action"] == "upload"
    assert items[act]["path"] == "AO Stocare/Fără proiect/2026/Acte/2026-03-02 act A-7 SRL Furnizor Fictiv.jpg"
    assert len(backend.files) == 1 and not queued[1:]  # previzualizarea nu schimbă nimic

    r = client.post(f"{base}/storage/arrange/apply", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == {"queued_uploads": 1, "queued_moves": 1}
    for sid in dict.fromkeys(queued[1:]):
        run_job(db, sid)
    paths = sorted(p for p, _ in backend.files.values())
    assert paths == [items[inv]["path"], items[act]["path"]][::-1] or paths == sorted([items[inv]["path"], items[act]["path"]])
    assert backend.calls.count("upload") == 2 and backend.calls.count("move") == 1  # mutat, nu copiat
    # a doua oară: nimic nou
    before = len(queued)
    r = client.post(f"{base}/storage/arrange/apply", headers=h)
    assert r.json()["applied"] == {"queued_uploads": 0, "queued_moves": 0} and len(queued) == before
    assert {i["action"] for i in client.get(f"{base}/storage/arrange/preview", headers=h).json()["items"]} == {"same"}
    assert len(backend.files) == 2
    # un document nou pe linie ajunge direct în mapa proiectului
    inv2 = invoice(client, base, h, line, str(cp.id), number="F2").json()["document_id"]
    client.post(f"{base}/storage/documents/{inv2}/original", headers=h, json={"file_name": "f2.pdf", "mime_type": "application/pdf", "content_base64": b64()})
    sf2 = db.scalar(select(StoredFile).where(StoredFile.document_id == uuid.UUID(inv2)))
    assert sf2.desired_path.startswith("AO Stocare/G1 – Proiect/3.2 – Comunicații/2026-11-05 factură F2")


def test_zip_fara_drive_acelasi_arbore(client, db, env, mem):  # noqa: F811
    user, org, grant, line, h, base = env
    inv, act, cp = _setup(client, db, env, with_storage=False)
    assert client.post(f"{base}/storage/arrange/apply", headers=h).status_code == 409
    prev = client.get(f"{base}/storage/arrange/preview", headers=h).json()
    assert prev["connected"] is False and [i["action"] for i in prev["items"]] == ["zip_only"]
    r = client.get(f"{base}/storage/arrange/zip", headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.namelist() == ["AO Stocare/Fără proiect/2026/Acte/2026-03-02 act A-7 SRL Furnizor Fictiv.jpg"]
    assert z.read(z.namelist()[0]) == b"JPEG-act"


def test_indicii_din_nume():
    c = clues("Raport/03 martie/F-45 SRL Furnizor 1 234,50 din 05.03.2026.pdf")
    assert date(2026, 3, 5) in c["dates"] and "f-45" in c["tokens"]
    assert [str(a) for a in c["amounts"]] == ["1234.50"]  # data nu devine sumă


def test_import_mape_confirmative(client, db, env, mem):  # noqa: F811
    backend, queued = mem
    user, org, grant, line, h, base = env
    inv, act, cp = _setup(client, db, env)
    inv2 = invoice(client, base, h, line, str(cp.id), number="FX-2026-17").json()["document_id"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Proiect/3.2/FX-2026-17 Furnizor Fictiv 100.00.pdf", PDF)
        z.writestr("Proiect/3.2/F1 factura.pdf", PDF)
        z.writestr("Proiect/poza vacanta.jpg", b"JPEG")
        z.writestr("__MACOSX/._x.pdf", b"x")
    payload = {"file_name": "mape.zip", "content_base64": base64.b64encode(buf.getvalue()).decode()}
    r = client.post(f"{base}/storage/supporting/preview", json=payload, headers=h)
    assert r.status_code == 200, r.text
    files = {f["path"]: f for f in r.json()["files"]}
    assert set(files) == {"Proiect/3.2/FX-2026-17 Furnizor Fictiv 100.00.pdf", "Proiect/3.2/F1 factura.pdf", "Proiect/poza vacanta.jpg"}
    top = files["Proiect/3.2/FX-2026-17 Furnizor Fictiv 100.00.pdf"]["suggestions"][0]
    assert top["document_id"] == inv2 and {"numărul", "suma", "partenerul"} <= set(top["reasons"]) and not top["has_original"]
    f1 = files["Proiect/3.2/F1 factura.pdf"]["suggestions"]
    assert f1 == [] or all(s["document_id"] != inv2 for s in f1)
    assert files["Proiect/poza vacanta.jpg"]["suggestions"] == []
    matches = [{"path": "Proiect/3.2/FX-2026-17 Furnizor Fictiv 100.00.pdf", "document_id": inv2},
               {"path": "Proiect/3.2/F1 factura.pdf", "document_id": inv}]  # fmt: skip
    r = client.post(f"{base}/storage/supporting/apply", json={**payload, "matches": matches}, headers=h)
    assert r.status_code == 200, r.text
    assert [x["result"] for x in r.json()] == ["pus ca original", "documentul are deja original"]
    scan = db.get(ScannedFile, uuid.UUID(inv2))
    assert scan.content == PDF and scan.note == ATTACHED_NOTE
    assert db.scalar(select(StoredFile).where(StoredFile.document_id == uuid.UUID(inv2))) is not None  # pus și în stocare
    # a doua oară: nu se dublează
    r = client.post(f"{base}/storage/supporting/apply", json={**payload, "matches": matches[:1]}, headers=h)
    assert r.json()[0]["result"] == "documentul are deja original"
