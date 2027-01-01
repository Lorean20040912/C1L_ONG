"""Lotul L8: service — marcate, duplicate, interdicție, backup / restabilire, integritate, blocări, drepturi, tipar, convoluție."""

import gzip
import io
import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text

from app.auth.models import OrganizationMember
from app.catalogs.models import Account, Counterparty, Department
from app.core.enums import AccountKind, DocumentType, SubcontoType, UserRole
from app.documents.models import Document
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document, unpost_document
from app.posting.models import AccountingPeriod, AccountTurnover, EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user


@pytest.fixture
def env(db):
    admin = make_user(db, "adm-svc@exemplu.md")
    org = make_org(db, admin, "AO Service", role=UserRole.admin)
    acc = make_accounts(db, org, "242", "521", "537", "000")
    chief = make_user(db, "sef-svc@exemplu.md")
    acct = make_user(db, "ctb-svc@exemplu.md")
    db.add_all([OrganizationMember(organization_id=org.id, user_id=chief.id, role=UserRole.chief_accountant), OrganizationMember(organization_id=org.id, user_id=acct.id, role=UserRole.accountant)])
    db.flush()
    return admin, chief, acct, org, acc


def count(db, model, id_):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(model.id == id_))


def post(db, org, user, acc, amount, on, cp=None, number="D1"):
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number=number, doc_date=on, uploaded_by=user.id, total_amount=Decimal(amount))
    db.add(doc)
    db.flush()
    an = [AnalyticsInput("K", SubcontoType.counterparty, cp.id)] if cp else []
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id,
                  lines=[LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["521"].id, amount=Decimal(amount), entry_date=on, analytics=an)])
    return doc


def test_marcare_si_stergere_cu_controlul_referintelor(client, env, db):
    admin, chief, acct, org, acc = env
    base = f"/organizations/{org.id}/service"
    free = Counterparty(organization_id=org.id, name="Liber SRL", idno="1111111111111")
    used = Counterparty(organization_id=org.id, name="Folosit SRL", idno="2222222222222")
    db.add_all([free, used])
    db.flush()
    post(db, org, admin, acc, "10", date(2026, 3, 5), cp=used)
    d = Document(organization_id=org.id, type=DocumentType.invoice, counterparty_id=used.id, doc_number="F1")
    db.add(d)
    db.flush()
    fid, uid = free.id, used.id
    h = auth_headers(chief)
    for cp in (free, used):
        assert client.post(f"{base}/marked", json={"entity_table": "counterparties", "entity_id": str(cp.id)}, headers=h).status_code == 201
    assert client.post(f"{base}/marked", json={"entity_table": "users", "entity_id": str(free.id)}, headers=h).status_code == 422
    assert client.post(f"{base}/marked", json={"entity_table": "counterparties", "entity_id": str(free.id)}, headers=h).status_code == 409
    marked = {m["label"]: m for m in client.get(f"{base}/marked", headers=h).json()}
    assert marked["Liber SRL"]["deletable"] and not marked["Folosit SRL"]["deletable"]
    res = client.post(f"{base}/marked/delete", json={}, headers=h).json()
    assert res["deleted"] == 1 and res["blocked"][0]["label"] == "Folosit SRL"
    assert count(db, Counterparty, fid) == 0 and count(db, Counterparty, uid) == 1
    assert client.post(f"{base}/marked", json={"entity_table": "counterparties", "entity_id": str(used.id)}, headers=auth_headers(acct)).status_code == 403


def test_documente_marcate_neinregistrate_se_sterg_cu_anexe(client, env, db):
    admin, chief, _, org, acc = env
    base = f"/organizations/{org.id}/service"
    h = auth_headers(chief)
    posted = post(db, org, admin, acc, "5", date(2026, 3, 6), number="P1")
    free = Document(organization_id=org.id, type=DocumentType.other, doc_number="X", deletion_mark=True)
    db.add(free)
    db.flush()
    posted.deletion_mark = True
    db.flush()
    free_id = free.id
    res = client.post(f"{base}/marked/delete", json={}, headers=h).json()
    assert res["deleted"] == 1 and len(res["blocked"]) == 1
    assert count(db, Document, free_id) == 0


def test_duplicate_cautare_si_comasare(client, env, db):
    admin, chief, acct, org, acc = env
    base = f"/organizations/{org.id}/service"
    h = auth_headers(chief)
    a = Counterparty(organization_id=org.id, name="Alfa SRL", idno="3333333333333")
    b = Counterparty(organization_id=org.id, name="ALFA  S.R.L", idno=None)
    c = Counterparty(organization_id=org.id, name="alfa srl", idno="4444444444444")
    db.add_all([a, b, c])
    db.flush()
    post(db, org, admin, acc, "7", date(2026, 3, 7), cp=b)
    a_id, b_id = a.id, b.id
    groups = client.get(f"{base}/duplicates", params={"directory": "counterparties"}, headers=h).json()
    assert groups and any(len(g["items"]) >= 2 for g in groups)
    r = client.post(f"{base}/duplicates/merge", json={"directory": "counterparties", "keep_id": str(a_id), "remove_ids": [str(b_id)]}, headers=h)
    assert r.status_code == 200 and r.json()["references_moved"] >= 1
    assert count(db, Counterparty, b_id) == 0
    n = db.scalar(text("select count(*) from entry_line_analytics where ref_id=:i"), {"i": a_id})
    assert n == 1
    assert client.post(f"{base}/duplicates/merge", json={"directory": "counterparties", "keep_id": str(a_id), "remove_ids": [str(a_id)]}, headers=h).status_code == 422
    assert client.post(f"{base}/duplicates/merge", json={"directory": "counterparties", "keep_id": str(a_id), "remove_ids": [str(uuid.uuid4())]}, headers=h).status_code == 404
    assert client.get(f"{base}/duplicates", params={"directory": "counterparties"}, headers=auth_headers(acct)).status_code == 403


def test_data_interzicerii_modificarii(client, env, db):
    admin, chief, acct, org, acc = env
    base = f"/organizations/{org.id}/service"
    doc = post(db, org, acct, acc, "20", date(2026, 2, 10))
    assert client.put(f"{base}/modification-ban", json={"ban_date": "2026-02-28"}, headers=auth_headers(acct)).status_code == 403
    assert client.put(f"{base}/modification-ban", json={"ban_date": "2026-02-28"}, headers=auth_headers(chief)).status_code == 200
    with pytest.raises(PostingError, match="interzisă"):
        unpost_document(db, organization_id=org.id, document_id=doc.id, user_id=acct.id)
    with pytest.raises(PostingError, match="interzisă"):
        post(db, org, acct, acc, "1", date(2026, 2, 28), number="D2")
    post(db, org, acct, acc, "1", date(2026, 3, 1), number="D3")  # după data interzicerii
    # excepție pentru un utilizator (șeful poate corecta)
    assert client.put(f"{base}/modification-ban", json={"ban_date": None, "user_id": str(chief.id)}, headers=auth_headers(chief)).status_code == 200
    unpost_document(db, organization_id=org.id, document_id=doc.id, user_id=chief.id)
    assert client.get(f"{base}/modification-ban", headers=auth_headers(acct)).json()["effective_for_me"] == "2026-02-28"


def test_backup_si_restabilire_complete(client, env, db):
    admin, chief, acct, org, acc = env
    base = f"/organizations/{org.id}/service"
    h = auth_headers(admin)
    dep_a = Department(organization_id=org.id, name="Sediu")
    db.add(dep_a)
    db.flush()
    db.add(Department(organization_id=org.id, name="Filiala", parent_id=dep_a.id))  # autoreferință
    cp = Counterparty(organization_id=org.id, name="Client Backup", idno="5555555555555")
    db.add(cp)
    db.flush()
    post(db, org, admin, acc, "100", date(2026, 4, 1), cp=cp)
    before_lines = db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == org.id))
    before_turn = db.scalar(select(func.sum(AccountTurnover.debit)).where(AccountTurnover.organization_id == org.id))
    assert client.post(f"{base}/backups", headers=auth_headers(chief)).status_code == 403  # doar administratorul
    b = client.post(f"{base}/backups", headers=h).json()
    assert b["rows_count"] > 5 and b["tables_count"] > 3
    dl = client.get(f"{base}/backups/{b['id']}/download", headers=h)
    pkg = json.loads(gzip.decompress(dl.content))
    assert pkg["format"] == "contahub-backup" and "entry_lines" in pkg["tables"]
    # stricăm datele, apoi restabilim
    post(db, org, admin, acc, "999", date(2026, 4, 2), number="D9")
    db.execute(text("delete from entry_lines where organization_id=:o and description is null and amount=100"), {"o": org.id}) if False else None
    cp.name = "Schimbat"
    db.flush()
    wrong = client.post(f"{base}/backups/{b['id']}/restore", data={"confirm": "123"}, headers=h)
    assert wrong.status_code == 422
    ok = client.post(f"{base}/backups/{b['id']}/restore", data={"confirm": org.idno}, headers=h)
    assert ok.status_code == 200, ok.text
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == org.id)) == before_lines
    assert db.scalar(select(func.sum(AccountTurnover.debit)).where(AccountTurnover.organization_id == org.id)) == before_turn
    assert db.scalar(select(Counterparty.name).where(Counterparty.id == cp.id)) == "Client Backup"
    assert db.scalar(select(Department.parent_id).where(Department.name == "Filiala", Department.organization_id == org.id)) == dep_a.id
    assert ok.json()["safety_backup_id"]
    # după restabilire se poate înregistra din nou (secvențele sunt corecte)
    post(db, org, admin, acc, "1", date(2026, 4, 3), number="D10")
    # fișierul altei organizații e refuzat
    other = make_org(db, admin, "Alta", role=UserRole.admin)
    r = client.post(f"/organizations/{other.id}/service/backups/restore-upload", files={"file": ("b.gz", io.BytesIO(dl.content))}, data={"confirm": other.idno}, headers=h)
    assert r.status_code == 422 and "altei organizații" in r.text
    # fișier invalid
    r = client.post(f"{base}/backups/restore-upload", files={"file": ("b.gz", io.BytesIO(b"nu-e-backup"))}, data={"confirm": org.idno}, headers=h)
    assert r.status_code == 422


def test_import_merge_adauga_doar_ce_lipseste(client, env, db):
    admin, _, _, org, acc = env
    base = f"/organizations/{org.id}/service"
    h = auth_headers(admin)
    cp = Counterparty(organization_id=org.id, name="Pachet", idno="6666666666666")
    db.add(cp)
    db.flush()
    b = client.post(f"{base}/backups", headers=h).json()
    raw = client.get(f"{base}/backups/{b['id']}/download", headers=h).content
    db.delete(cp)
    db.flush()
    r = client.post(f"{base}/backups/restore-upload", files={"file": ("p.gz", io.BytesIO(raw))}, data={"confirm": org.idno, "mode": "merge"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["skipped_existing"] > 0 and r.json()["safety_backup_id"] is None
    assert count(db, Counterparty, cp.id) == 1


def test_integritate_si_reconstruirea_totalurilor(client, env, db):
    admin, chief, _, org, acc = env
    base = f"/organizations/{org.id}/service"
    h = auth_headers(chief)
    post(db, org, admin, acc, "50", date(2026, 5, 1))
    assert client.get(f"{base}/integrity", headers=h).json()["ok"] is True
    db.execute(text("update account_turnovers set debit = debit + 7 where organization_id=:o and account_id=:a"), {"o": org.id, "a": acc["242"].id})
    db.flush()
    r = client.get(f"{base}/integrity", headers=h).json()
    assert not r["ok"] and not next(c for c in r["checks"] if c["code"] == "turnover_drift")["ok"]
    fixed = client.post(f"{base}/integrity/fix", headers=h).json()
    assert all(c["ok"] for c in fixed["checks"])
    job = client.post(f"{base}/jobs", json={"kind": "integrity_check"}, headers=h).json()
    assert job["status"] == "done" and job["result"]["ok"]
    assert client.post(f"{base}/jobs", json={"kind": "nu-exista"}, headers=h).status_code == 422
    assert len(client.get(f"{base}/jobs", headers=h).json()) >= 1
    r = client.put(f"{base}/routine-jobs/integrity_check", json={"enabled": True, "interval_minutes": 60}, headers=h)
    assert r.status_code == 200
    assert next(x for x in client.get(f"{base}/routine-jobs", headers=h).json() if x["code"] == "integrity_check")["enabled"]


def test_utilizatori_activi_blocare_si_mentenanta(client, env, db):
    admin, chief, acct, org, acc = env
    base = f"/organizations/{org.id}/service"
    ha, hc, hu = auth_headers(admin), auth_headers(chief), auth_headers(acct)
    assert client.post(f"{base}/heartbeat", json={"session_key": "sesiune-contabil-1", "screen": "Facturi"}, headers=hu).json() == {"terminated": False}
    active = client.get(f"{base}/active-users", headers=hc).json()
    assert [a["email"] for a in active] == ["ctb-svc@exemplu.md"]
    assert client.post(f"{base}/active-users/{active[0]['id']}/terminate", headers=hc).status_code == 403
    assert client.post(f"{base}/active-users/{active[0]['id']}/terminate", headers=ha).status_code == 204
    assert client.post(f"{base}/heartbeat", json={"session_key": "sesiune-contabil-1"}, headers=hu).json()["terminated"] is True
    # blocarea utilizatorului
    assert client.post(f"{base}/users/{admin.id}/block", json={}, headers=ha).status_code == 422
    assert client.post(f"{base}/users/{acct.id}/block", json={"reason": "concediu"}, headers=ha).status_code == 204
    assert client.get(f"/organizations/{org.id}/info", headers=hu).status_code == 403
    assert next(u for u in client.get(f"{base}/users", headers=ha).json() if u["email"] == "ctb-svc@exemplu.md")["blocked"]
    assert client.post(f"{base}/users/{acct.id}/unblock", headers=ha).status_code == 204
    assert client.get(f"/organizations/{org.id}/info", headers=hu).status_code == 200
    # blocarea activității (mentenanță): administratorul rămâne activ
    assert client.put(f"{base}/lock", json={"is_locked": True, "message": "Mentenanță"}, headers=hc).status_code == 403
    assert client.put(f"{base}/lock", json={"is_locked": True, "message": "Mentenanță"}, headers=ha).status_code == 200
    r = client.get(f"/organizations/{org.id}/info", headers=hu)
    assert r.status_code == 423 and "Mentenanță" in r.text
    assert client.get(f"/organizations/{org.id}/info", headers=ha).status_code == 200
    client.put(f"{base}/lock", json={"is_locked": False}, headers=ha)
    assert client.get(f"/organizations/{org.id}/info", headers=hu).status_code == 200
    # parola temporară
    tmp = client.post(f"{base}/users/{acct.id}/reset-password", headers=ha).json()["temporary_password"]
    assert len(tmp) >= 8
    db.expire_all()
    assert acct.must_change_password is True


def test_drepturi_pe_roluri_si_utilizatori(client, env):
    admin, chief, acct, org, _ = env
    base = f"/organizations/{org.id}"
    ha = auth_headers(admin)
    me = client.get(f"{base}/rights/me", headers=auth_headers(acct)).json()
    assert me["documents.post"] and not me["service.backup"]
    assert client.put(f"{base}/rights", json={"subject_kind": "role", "subject": "accountant", "permission": "documents.post", "allowed": False}, headers=auth_headers(chief)).status_code == 403
    assert client.put(f"{base}/rights", json={"subject_kind": "role", "subject": "accountant", "permission": "documents.post", "allowed": False}, headers=ha).status_code == 200
    assert client.get(f"{base}/rights/me", headers=auth_headers(acct)).json()["documents.post"] is False
    assert client.put(f"{base}/rights", json={"subject_kind": "user", "subject": str(acct.id), "permission": "documents.post", "allowed": True}, headers=ha).status_code == 200
    assert client.get(f"{base}/rights/me", headers=auth_headers(acct)).json()["documents.post"] is True
    assert client.put(f"{base}/rights", json={"subject_kind": "role", "subject": "admin", "permission": "users.manage", "allowed": False}, headers=ha).status_code == 422
    assert client.get(f"{base}/rights/matrix", headers=ha).json()["roles"]["accountant"]["documents.post"] is False
    assert client.put(f"{base}/rights", json={"subject_kind": "user", "subject": str(uuid.uuid4()), "permission": "documents.post", "allowed": True}, headers=ha).status_code == 404


def test_machete_de_tipar_si_variante_de_rapoarte(client, env, db):
    admin, chief, acct, org, _ = env
    base = f"/organizations/{org.id}"
    h = auth_headers(chief)
    cp = Counterparty(organization_id=org.id, name="Furnizor <b>", idno="7777777777777")
    db.add(cp)
    db.flush()
    doc = Document(organization_id=org.id, type=DocumentType.invoice, doc_number="A-9", doc_date=date(2026, 6, 1), counterparty_id=cp.id, total_amount=Decimal("12.50"))
    db.add(doc)
    db.flush()
    tpls = client.get(f"{base}/print-templates", headers=h).json()
    inv = next(t for t in tpls if t["doc_type"] == "invoice")
    html = client.post(f"{base}/print-templates/{inv['id']}/render", json={"document_id": str(doc.id)}, headers=h).text
    assert "A-9" in html and "12.50" in html and "Furnizor &lt;b&gt;" in html  # escapat
    assert client.post(f"{base}/print-templates", json={"code": "x", "name": "x", "doc_type": "other", "body": "<script>alert(1)</script>"}, headers=h).status_code == 422
    new = client.post(f"{base}/print-templates", json={"code": "mea", "name": "Macheta mea", "doc_type": "other", "body": "<p>{{org.name}} / {{doc_number}}</p>"}, headers=h).json()
    assert client.put(f"{base}/print-templates/{new['id']}", json={"code": "mea", "name": "Macheta mea", "doc_type": "other", "body": "<p>v2 {{doc_number}}</p>"}, headers=h).json()["version"] == 2
    assert client.post(f"{base}/print-templates", json={"code": "mea2", "name": "x", "doc_type": "other", "body": "x"}, headers=auth_headers(acct)).status_code == 403
    assert client.post(f"{base}/print-templates/{new['id']}/render", json={"document_id": str(uuid.uuid4())}, headers=h).status_code == 404
    # variante
    v = client.post(f"{base}/report-variants", json={"report_code": "osv", "name": "Doar 5xx", "settings": {"prefix": "5"}}, headers=auth_headers(acct)).json()
    assert client.post(f"{base}/report-variants", json={"report_code": "osv", "name": "Comună", "shared": True}, headers=auth_headers(acct)).status_code == 403
    assert client.post(f"{base}/report-variants", json={"report_code": "osv", "name": "Comună", "shared": True}, headers=h).status_code == 201
    mine = client.get(f"{base}/report-variants", params={"report_code": "osv"}, headers=auth_headers(acct)).json()
    assert {x["name"] for x in mine} == {"Doar 5xx", "Comună"}
    assert {x["name"] for x in client.get(f"{base}/report-variants", headers=h).json()} == {"Comună"}  # personalele nu se văd
    assert client.delete(f"{base}/report-variants/{v['id']}", headers=h).status_code == 404
    assert client.delete(f"{base}/report-variants/{v['id']}", headers=auth_headers(acct)).status_code == 204


def test_sincronizare_si_jurnal_extins(client, env, db):
    admin, chief, acct, org, _ = env
    base = f"/organizations/{org.id}"
    h = auth_headers(admin)
    n = client.post(f"{base}/sync-nodes", json={"name": "Filiala Nord", "kind": "file_exchange", "direction": "send", "object_filter": {"tables": ["counterparties"]}}, headers=h)
    assert n.status_code == 201
    assert client.post(f"{base}/sync-nodes", json={"name": "Rău", "kind": "ftp"}, headers=h).status_code == 422
    assert client.post(f"{base}/sync-nodes", json={"name": "Http", "kind": "api", "endpoint": "http://nesigur"}, headers=h).status_code == 422
    db.add(Counterparty(organization_id=org.id, name="Pentru schimb", idno="8888888888888"))
    db.flush()
    pkg = client.post(f"{base}/sync-nodes/{n.json()['id']}/export", headers=h)
    assert pkg.status_code == 200 and set(json.loads(gzip.decompress(pkg.content))["tables"]) == {"counterparties"}
    assert client.get(f"{base}/sync-nodes/{n.json()['id']}/log", headers=h).json()[0]["direction"] == "send"
    # jurnal
    cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == org.id))
    client.post(f"{base}/contact-info-types", json={"name": "Fax", "kind": "other"}, headers=h)
    csv_ = client.get(f"{base}/audit/export", headers=h)
    assert csv_.status_code == 200 and "contact_info_types" in csv_.text
    assert client.get(f"{base}/audit/search", params={"q": "Fax"}, headers=h).json()
    assert client.get(f"{base}/audit/export", headers=auth_headers(acct)).status_code == 403
    assert cp is not None


def test_convolutia_bazei(client, env, db):
    admin, chief, _, org, acc = env
    base = f"/organizations/{org.id}/service"
    h = auth_headers(admin)
    cp = Counterparty(organization_id=org.id, name="Furnizor Conv", idno="9999999999999")
    db.add(cp)
    db.flush()
    post(db, org, admin, acc, "300", date(2024, 6, 1), cp=cp, number="C1")
    post(db, org, admin, acc, "50", date(2025, 2, 1), cp=cp, number="C2")
    pre = client.get(f"{base}/convolution/preview", params={"closed_up_to": "2025-12-31"}, headers=h).json()
    assert pre["blockers"] and any("neînchise" in b for b in pre["blockers"])
    assert client.post(f"{base}/convolution", json={"closed_up_to": "2025-12-31", "confirm": org.idno}, headers=h).status_code == 422
    for y in (2024, 2025):
        for m in range(1, 13):
            db.add(AccountingPeriod(organization_id=org.id, year=y, month=m, is_closed=True))
    db.flush()
    assert client.get(f"{base}/convolution/preview", params={"closed_up_to": "2025-12-31"}, headers=h).json()["blockers"] == []
    assert client.post(f"{base}/convolution", json={"closed_up_to": "2025-12-31", "confirm": "gresit"}, headers=h).status_code == 422
    assert client.post(f"{base}/convolution", json={"closed_up_to": "2025-12-31", "confirm": org.idno}, headers=auth_headers(chief)).status_code == 403
    r = client.post(f"{base}/convolution", json={"closed_up_to": "2025-12-31", "confirm": org.idno}, headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    # istoricul dispare, soldurile se reportează la 01.01.2026 cu analitica contrapartidei
    assert db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == org.id, EntryLine.entry_date <= date(2025, 12, 31))) == 0
    bal = db.execute(text("select a.code, e.debit_account_id=a.id, e.amount from entry_lines e join accounts a on a.id in (e.debit_account_id, e.credit_account_id) "
                          "where e.organization_id=:o and a.code in ('242','521') order by a.code"), {"o": org.id}).all()
    assert {(c, d, a) for c, d, a in bal} == {("242", True, Decimal("350.00")), ("521", False, Decimal("350.00"))}
    assert db.scalar(text("select count(*) from entry_line_analytics where ref_id=:c"), {"c": cp.id}) == 1
    # data interzicerii s-a mutat și nu mai poate fi coborâtă
    ban = client.get(f"{base}/modification-ban", headers=h).json()
    assert ban["organization"]["ban_date"] == "2025-12-31"
    assert client.put(f"{base}/modification-ban", json={"ban_date": "2025-06-30"}, headers=h).status_code == 422
    with pytest.raises(PostingError):
        post(db, org, admin, acc, "1", date(2025, 12, 1), number="C3")
    integ = client.get(f"{base}/integrity", headers=h).json()
    assert integ["ok"], [c for c in integ["checks"] if not c["ok"]]
    # backup de siguranță păstrat
    assert any(b["kind"] == "pre_convolution" for b in client.get(f"{base}/backups", headers=h).json())


_ = (Account, AccountKind)


def test_pachet_portabil_se_deschide_pe_alta_instalare_cu_alte_chei(client, env, db, monkeypatch):
    """Pachetul pentru alt calculator: datele criptate se recriptează cu cheile instalării care îl primește;
    organizația cu același IDNO îl primește chiar dacă are alt identificator."""
    from app.bank.models import BankAccount
    from app.core import crypto, crypto_bank
    from app.core.config import get_settings
    from app.payroll.models import Person

    admin, _, _, org, acc = env
    h = auth_headers(admin)
    ba = BankAccount(organization_id=org.id, currency="MDL", account_id=acc["242"].id)
    ba.iban = "MD24AG000000022512345678"
    person = Person(organization_id=org.id, full_name="Persoana Test", idnp_enc=crypto.encrypt("2099000000001"))
    # criptat cu o cheie veche (nu se mai poate citi): câmpul pleacă gol, pachetul se face
    stale = Person(organization_id=org.id, full_name="Persoana Veche", idnp_enc="gAAAAABcheie-veche-necitibila")
    db.add_all([ba, person, stale])
    db.flush()
    post(db, org, admin, acc, "250", date(2026, 5, 1))
    resp = client.get(f"/organizations/{org.id}/service/backups/portable", headers=h)
    assert resp.headers.get("X-Unreadable") == "persons.idnp_enc=1"
    raw = resp.content
    pkg = json.loads(gzip.decompress(raw))
    assert pkg["portable"] is True
    assert "MD24AG000000022512345678" in json.dumps(pkg["tables"]["bank_accounts"])
    # „alt calculator”: alte chei, altă organizație cu același IDNO
    settings = get_settings()
    monkeypatch.setattr(settings, "encryption_key", "alta-cheie-de-criptare-pe-alt-calculator")
    monkeypatch.setattr(settings, "personal_data_key", None)
    monkeypatch.setattr(settings, "jwt_secret", "alt-secret-jwt-pe-alt-calculator")
    crypto._fernet.cache_clear()
    from app.service_admin import backup as bk

    head = db.scalar(text("select version_num from alembic_version limit 1"))
    bk.restore_org(db, org.id, {"schema": head, "organization": {"id": str(org.id)}, "tables": {}})  # pe alt calculator datele sursei nu există
    idno = org.idno
    org.idno = "1099999999999"
    db.flush()
    target = make_org(db, admin, "AO Service (alt calculator)", role=UserRole.admin)
    target.idno = idno
    db.flush()
    h = auth_headers(admin)
    r = client.post(f"/organizations/{target.id}/service/backups/restore-upload", files={"file": ("p.gz", io.BytesIO(raw))}, data={"confirm": idno}, headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    got = db.scalar(select(BankAccount).where(BankAccount.organization_id == target.id))
    assert got.iban == "MD24AG000000022512345678"
    assert crypto_bank.is_encrypted(got.iban_enc)
    assert crypto.decrypt(db.scalar(select(Person.idnp_enc).where(Person.organization_id == target.id))) == "2099000000001"
    assert db.scalar(select(func.sum(EntryLine.amount)).where(EntryLine.organization_id == target.id)) == Decimal("250")
    # o copie obișnuită (neportabilă) a altei organizații rămâne refuzată
    b = client.post(f"/organizations/{org.id}/service/backups", headers=h).json()
    plain = client.get(f"/organizations/{org.id}/service/backups/{b['id']}/download", headers=h).content
    crypto._fernet.cache_clear()
    r = client.post(f"/organizations/{target.id}/service/backups/restore-upload", files={"file": ("b.gz", io.BytesIO(plain))}, data={"confirm": idno}, headers=h)
    assert r.status_code == 422
    monkeypatch.undo()
    crypto._fernet.cache_clear()


def test_copia_contine_tot_si_inlocuirea_merge_peste_rulajele_pe_proiecte(env, db):
    """Linia de buget fără articol de cost intră în copie; „Înlocuiește” peste o bază cu rulaje pe două proiecte
    și unul fără proiect pe același cont și aceeași lună (golirea legăturii ar da două rânduri „fără proiect”)."""
    from app.grants.models import BudgetLine, Grant
    from app.service_admin import backup as bk

    admin, _, _, org, acc = env
    grants = [Grant(organization_id=org.id, code=f"P-{i}", title="Proiect", funding_type="grant", currency="MDL",
                    total_amount=Decimal(100), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)) for i in (1, 2)]  # fmt: skip
    db.add_all(grants)
    db.flush()
    db.add(BudgetLine(grant_id=grants[0].id, code="1.1", name="Fără articol", planned_amount=Decimal(100)))
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number="P1", doc_date=date(2026, 5, 1), uploaded_by=admin.id)
    db.add(doc)
    db.flush()
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=admin.id, lines=[
        LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["521"].id, amount=Decimal(10), entry_date=date(2026, 5, 1), grant_id=g)
        for g in (grants[0].id, grants[1].id, None)])  # fmt: skip
    raw, meta = bk.export_org(db, org.id, {"id": str(org.id), "name": org.name, "idno": org.idno})
    pkg = bk.read_package(raw)
    assert [r["name"] for r in pkg["tables"]["budget_lines"]] == ["Fără articol"]
    before = db.scalar(select(func.count()).select_from(AccountTurnover).where(AccountTurnover.organization_id == org.id))
    bk.restore_org(db, org.id, pkg, "replace")
    bk.restore_org(db, org.id, pkg, "replace")
    assert db.scalar(select(func.count()).select_from(AccountTurnover).where(AccountTurnover.organization_id == org.id)) == before
    assert db.scalar(select(func.count()).select_from(BudgetLine).where(BudgetLine.grant_id == grants[0].id)) == 1


def test_pachetul_de_pe_alta_instalare_gaseste_formularele_dupa_cod(env, db):
    """Formularele (și cotele, formatele de extras) vin din migrări cu alți identificatori pe alt calculator:
    rândurile organizației le găsesc după cheia naturală (cod + versiune)."""
    from app.regulated.models import ReportForm, ReportingCalendar
    from app.service_admin import backup as bk

    _, _, _, org, _ = env
    form = db.scalars(select(ReportForm).limit(1)).first()
    db.add(ReportingCalendar(organization_id=org.id, form_id=form.id, period_from=date(2026, 1, 1),
                             period_to=date(2026, 3, 31), due_date=date(2026, 4, 25)))  # fmt: skip
    db.flush()
    raw, _ = bk.export_org(db, org.id, {"id": str(org.id), "name": org.name, "idno": org.idno}, portable=True)
    pkg = bk.read_package(raw)
    foreign = str(uuid.uuid4())  # identificatorul aceluiași formular pe instalarea sursă
    pkg["refs"]["report_forms"][foreign] = pkg["refs"]["report_forms"].pop(str(form.id))
    for r in pkg["tables"]["reporting_calendar"]:
        r["form_id"] = foreign
    bk.restore_org(db, org.id, pkg, "replace")
    assert [c.form_id for c in db.scalars(select(ReportingCalendar).where(ReportingCalendar.organization_id == org.id))] == [form.id]
