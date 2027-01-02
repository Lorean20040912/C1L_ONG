"""Notificări pe e-mail: configurare SMTP, preferințe, scanare, deduplicare, rezumat, reîncercări, jurnal, atribuire, RLS.

Serverul SMTP e unul fals, pornit local într-un fir (fără rețea externă)."""

import socketserver
import threading
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app.auth.models import OrganizationMember
from app.core.config import get_settings
from app.core.enums import UserRole
from app.notifications import jobs
from app.notifications.models import NotificationLog, NotificationPreference
from app.notifications.service import deliver, due_for_delivery, scan_organization
from app.regulated.models import ReportForm, ReportingCalendar
from app.tasks.models import Task
from app.workspaces.models import Organization
from tests.conftest import auth_headers, make_org, make_user


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        srv = self.server
        self.wfile.write(b"220 fake ESMTP\r\n")
        data_mode, buf = False, []
        for raw in self.rfile:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if data_mode:
                if line == ".":
                    data_mode = False
                    if srv.fail:
                        self.wfile.write(b"451 serverul refuza temporar\r\n")
                    else:
                        srv.messages.append((srv.rcpt, "\n".join(buf)))
                        self.wfile.write(b"250 ok\r\n")
                else:
                    buf.append(line[1:] if line.startswith("..") else line)
                continue
            cmd = line.upper()
            if cmd.startswith("EHLO") or cmd.startswith("HELO"):
                self.wfile.write(b"250 fake\r\n")
            elif cmd.startswith("MAIL"):
                self.wfile.write(b"250 ok\r\n")
            elif cmd.startswith("RCPT"):
                srv.rcpt = line.split("<")[1].split(">")[0]
                self.wfile.write(b"250 ok\r\n")
            elif cmd == "DATA":
                data_mode, buf = True, []
                self.wfile.write(b"354 go\r\n")
            elif cmd == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


class FakeSmtp(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.messages: list[tuple[str, str]] = []
        self.fail = False
        self.rcpt = ""


@pytest.fixture
def smtp(monkeypatch):
    server = FakeSmtp()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_PORT", str(server.server_address[1]))
    monkeypatch.setenv("SMTP_FROM", "contahub@test.local")
    monkeypatch.setenv("SMTP_STARTTLS", "false")
    monkeypatch.setenv("NOTIFICATIONS_MAX_ATTEMPTS", "2")
    get_settings.cache_clear()
    queued: list[str] = []
    monkeypatch.setattr(jobs, "enqueue_delivery", lambda log_id: queued.append(str(log_id)) or True)
    server.queued = queued
    yield server
    server.shutdown()
    server.server_close()
    get_settings.cache_clear()


def _enable(db, org, user, **kw):
    pref = NotificationPreference(organization_id=org.id, user_id=user.id, enabled=True, **kw)
    db.add(pref)
    db.flush()
    return pref


def _task(db, org, owner, title, due, **kw):
    t = Task(organization_id=org.id, owner_user_id=owner.id, title=title, due_date=due, status="open", **kw)
    db.add(t)
    db.flush()
    return t


def test_smtp_neconfigurat_test_refuzat(client, db, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    get_settings.cache_clear()
    u = make_user(db, "ntf0@x.md")
    org = make_org(db, u, "Org N0")
    h = auth_headers(u)
    prefs = client.get(f"/organizations/{org.id}/notifications/preferences", headers=h).json()
    assert prefs["smtp_configured"] is False and prefs["enabled"] is False and prefs["days_before"] == 3
    assert client.post(f"/organizations/{org.id}/notifications/test", headers=h).status_code == 409
    get_settings.cache_clear()


def test_preferinte_si_mesaj_de_test(client, db, smtp):
    u = make_user(db, "ntf1@x.md")
    org = make_org(db, u, "Org N1")
    h, base = auth_headers(u), f"/organizations/{org.id}/notifications"
    r = client.put(f"{base}/preferences", json={"enabled": True, "days_before": 5, "daily_digest": True}, headers=h)
    assert r.status_code == 200 and r.json()["days_before"] == 5 and r.json()["daily_digest"] is True
    assert client.put(f"{base}/preferences", json={"days_before": 999}, headers=h).status_code == 422
    assert client.get(f"{base}/preferences", headers=h).json()["enabled"] is True
    t = client.post(f"{base}/test", headers=h)
    assert t.status_code == 200 and t.json()["status"] == "sent" and t.json()["kind"] == "test"
    assert [m[0] for m in smtp.messages] == ["ntf1@x.md"]
    assert "Subject:" in smtp.messages[0][1]
    log = client.get(f"{base}/log", headers=h).json()
    assert len(log) == 1 and log[0]["status"] == "sent" and log[0]["attempts"] == 1
    actions = db.execute(text("select entity from audit_log where organization_id = :o"), {"o": org.id}).scalars().all()
    assert "notification_preferences" in actions and "notification_log" in actions


def test_scanare_sarcini_calendar_si_deduplicare(db, smtp):
    u = make_user(db, "ntf2@x.md")
    org = make_org(db, u, "Org N2")
    org.created_at = datetime(2026, 10, 31, tzinfo=timezone.utc)  # baza există în perioada raportată (octombrie)
    today = date(2026, 12, 4)
    _enable(db, org, u, days_before=3)
    _task(db, org, u, "Sarcină apropiată", today + timedelta(days=2))
    _task(db, org, u, "Sarcină restantă", today - timedelta(days=4))
    _task(db, org, u, "Sarcină departe", today + timedelta(days=30))
    form = db.scalar(select(ReportForm).where(ReportForm.code == "ONG17")) or db.scalars(select(ReportForm)).first()
    db.add(ReportingCalendar(organization_id=org.id, form_id=form.id, period_from=date(2026, 10, 1), period_to=date(2026, 10, 31), due_date=today + timedelta(days=1)))
    db.flush()
    o = db.get(Organization, org.id)
    ids = scan_organization(db, o, today)
    assert len(ids) == 3  # apropiată + restantă + termen de raportare; „departe” nu
    assert scan_organization(db, o, today) == []  # deduplicare: același eveniment nu se repune în coadă
    for log_id in due_for_delivery(db):
        assert deliver(db, log_id).status == "sent"
    assert len(smtp.messages) == 3
    assert any(form.code in m[1] for m in smtp.messages)
    # nu se retrimite nici după livrare
    assert scan_organization(db, o, today) == []
    # restanța se repetă în săptămâna următoare
    assert len(scan_organization(db, o, today + timedelta(days=7))) >= 1


def test_preferinte_inactive_si_rezumat_zilnic(db, smtp):
    u1, u2 = make_user(db, "ntf3a@x.md"), make_user(db, "ntf3b@x.md")
    org = make_org(db, u1, "Org N3")
    db.add(OrganizationMember(organization_id=org.id, user_id=u2.id, role=UserRole.accountant))
    today = date(2026, 12, 4)
    _task(db, org, u1, "A", today + timedelta(days=1))
    _task(db, org, u1, "B", today - timedelta(days=1))
    _task(db, org, u2, "C", today)
    o = db.get(Organization, org.id)
    assert scan_organization(db, o, today) == []  # nimeni nu a activat notificările
    _enable(db, org, u1, daily_digest=True, notify_calendar=False)
    _enable(db, org, u2, notify_tasks=False, notify_calendar=False)
    ids = scan_organization(db, o, today)
    assert len(ids) == 1  # u1: un singur rezumat; u2: tot dezactivat
    deliver(db, ids[0])
    assert smtp.messages[0][0] == "ntf3a@x.md" and "Rezumat zilnic" in smtp.messages[0][1]
    assert scan_organization(db, o, today) == []  # rezumatul zilei nu se repetă
    assert len(scan_organization(db, o, today + timedelta(days=1))) == 1  # a doua zi — rezumat nou


def test_reincercari_si_esec_definitiv(client, db, smtp):
    u = make_user(db, "ntf4@x.md")
    org = make_org(db, u, "Org N4")
    h, base = auth_headers(u), f"/organizations/{org.id}/notifications"
    smtp.fail = True
    r = client.post(f"{base}/test", headers=h).json()
    assert r["status"] == "retry" and r["attempts"] == 1 and "451" in r["error"] and r["next_attempt_at"]
    log_id = uuid.UUID(r["id"])
    # înainte de pauza de reîncercare nu se mai încearcă
    assert deliver(db, log_id, now=datetime.now()).attempts == 1
    assert log_id not in due_for_delivery(db)
    later = datetime.now() + timedelta(hours=1)
    assert log_id in due_for_delivery(db, later)
    assert deliver(db, log_id, now=later).status == "failed"  # a doua încercare = limita (2)
    assert smtp.messages == []
    smtp.fail = False
    ok = client.post(f"{base}/log/{log_id}/retry", headers=h)
    assert ok.status_code == 200 and ok.json()["status"] == "sent" and ok.json()["attempts"] == 1
    assert client.post(f"{base}/log/{log_id}/retry", headers=h).status_code == 409  # deja trimis


def test_rularea_periodica(db, smtp, monkeypatch):
    u = make_user(db, "ntf5@x.md")
    org = make_org(db, u, "Org N5")
    _enable(db, org, u)
    _task(db, org, u, "Termen mâine", date.today() + timedelta(days=1))
    db.commit = db.flush  # sesiunea de test e într-o tranzacție externă
    from app.core import db as core_db

    monkeypatch.setattr(core_db, "SessionLocal", lambda: _Ctx(db))
    res = jobs.run_scan()
    assert res["queued"] >= 1 and res["sent"] >= 1
    assert any(m[0] == "ntf5@x.md" for m in smtp.messages)
    assert jobs.run_scan()["queued"] == 0  # a doua rulare nu retrimite


class _Ctx:
    def __init__(self, s):
        self.s = s

    def __enter__(self):
        return self.s

    def __exit__(self, *a):
        return False


def test_atribuirea_sarcinii_trimite_mesaj(client, db, smtp):
    boss, worker = make_user(db, "ntf6a@x.md"), make_user(db, "ntf6b@x.md")
    org = make_org(db, boss, "Org N6")
    db.add(OrganizationMember(organization_id=org.id, user_id=worker.id, role=UserRole.accountant))
    stranger = make_user(db, "ntf6c@x.md")
    make_org(db, stranger, "Altă organizație")
    _enable(db, org, worker)
    t = _task(db, org, boss, "Raport lunar", date(2026, 12, 20))
    priv = _task(db, org, boss, "Personală", date(2026, 12, 20), is_private=True)
    h, base = auth_headers(boss), f"/organizations/{org.id}"
    assert client.get(f"{base}/tasks/assignees", headers=h).status_code == 200
    r = client.post(f"{base}/tasks/{t.id}/assign", json={"user_id": str(worker.id)}, headers=h)
    assert r.status_code == 200 and r.json()["owner_user_id"] == str(worker.id)
    assert len(smtp.queued) == 1  # trimiterea a intrat în coada RQ
    row = db.get(NotificationLog, uuid.UUID(smtp.queued[0]))
    assert row.kind == "assignment" and row.recipient == "ntf6b@x.md" and row.status == "queued"
    assert deliver(db, row.id).status == "sent" and "Raport lunar" in smtp.messages[0][1]
    # aceeași persoană din nou: nimic nou; străin și sarcină privată: refuzate
    assert client.post(f"{base}/tasks/{t.id}/assign", json={"user_id": str(worker.id)}, headers=h).status_code == 200
    assert len(smtp.queued) == 1
    assert client.post(f"{base}/tasks/{t.id}/assign", json={"user_id": str(stranger.id)}, headers=h).status_code == 404
    assert client.post(f"{base}/tasks/{priv.id}/assign", json={"user_id": str(worker.id)}, headers=h).status_code == 422
    # un auditor nu poate atribui
    aud = make_user(db, "ntf6d@x.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=aud.id, role=UserRole.auditor))
    db.flush()
    assert client.post(f"{base}/tasks/{t.id}/assign", json={"user_id": str(boss.id)}, headers=auth_headers(aud)).status_code == 403


def test_jurnal_izolat_pe_organizatie_si_rol(client, db, smtp):
    a, b = make_user(db, "ntf7a@x.md"), make_user(db, "ntf7b@x.md")
    org_a, org_b = make_org(db, a, "Org A7"), make_org(db, b, "Org B7")
    member = make_user(db, "ntf7c@x.md")
    db.add(OrganizationMember(organization_id=org_a.id, user_id=member.id, role=UserRole.project_manager))
    db.flush()
    for u, org in ((a, org_a), (b, org_b), (member, org_a)):
        assert client.post(f"/organizations/{org.id}/notifications/test", headers=auth_headers(u)).status_code == 200
    la = client.get(f"/organizations/{org_a.id}/notifications/log", headers=auth_headers(a)).json()
    assert sorted(r["recipient"] for r in la) == ["ntf7a@x.md", "ntf7c@x.md"]  # administratorul vede toată organizația
    lm = client.get(f"/organizations/{org_a.id}/notifications/log", headers=auth_headers(member)).json()
    assert [r["recipient"] for r in lm] == ["ntf7c@x.md"]  # ceilalți doar mesajele lor
    lb = client.get(f"/organizations/{org_b.id}/notifications/log", headers=auth_headers(b)).json()
    assert [r["recipient"] for r in lb] == ["ntf7b@x.md"]
    # alt utilizator nu intră în organizația străină, nici nu rulează scanarea fără rol
    assert client.get(f"/organizations/{org_a.id}/notifications/log", headers=auth_headers(b)).status_code == 404
    assert client.post(f"/organizations/{org_a.id}/notifications/run", headers=auth_headers(member)).status_code == 403
    r = client.post(f"/organizations/{org_a.id}/notifications/run", headers=auth_headers(a))
    assert r.status_code == 200 and "queued" in r.json()


def test_rls_activ_pe_tabelele_notificarilor(db):
    rows = db.execute(
        text("select tablename from pg_policies where policyname = 'org_isolation' and tablename like 'notification_%'")
    ).scalars().all()
    assert sorted(rows) == ["notification_log", "notification_preferences"]


def test_amintire_personala_salariu_pe_fiecare_firma(db, smtp):
    u = make_user(db, "sal@x.md")
    org1, org2 = make_org(db, u, "Firma Unu"), make_org(db, u, "Firma Doi")
    for o, day in ((org1, 5), (org2, 20)):
        db.add(NotificationPreference(organization_id=o.id, user_id=u.id, enabled=False, salary_reminder=True, salary_day=day))
    db.flush()
    o1, o2 = db.get(Organization, org1.id), db.get(Organization, org2.id)
    assert scan_organization(db, o1, date(2026, 12, 4)) == []  # încă nu e ziua 5
    ids = scan_organization(db, o1, date(2026, 12, 5))
    assert len(ids) == 1 and scan_organization(db, o1, date(2026, 12, 9)) == []  # o singură dată pe lună
    assert scan_organization(db, o2, date(2026, 12, 9)) == []  # a doua firmă: ziua 20
    assert len(scan_organization(db, o2, date(2026, 12, 20))) == 1
    for log_id in due_for_delivery(db):
        deliver(db, log_id)
    texts = " ".join(m[1] for m in smtp.messages)
    assert "noiembrie 2026" in texts and "Firma Unu" in texts and "Firma Doi" in texts
    assert len(scan_organization(db, o1, date(2027, 1, 6))) == 1  # luna următoare: „decembrie 2026”
