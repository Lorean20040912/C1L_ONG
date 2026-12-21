"""Calendarul termenelor: zile nelucrătoare, tipuri de evenimente, „Amintește-mi”, mesaje cu termenul efectiv."""

from datetime import date, timedelta

from sqlalchemy import select

from app.auth.models import OrganizationMember
from app.core.enums import UserRole
from app.notifications import calendar_service as cs
from app.notifications.models import CalendarEvent, CalendarEventType, NotificationLog, NotificationPreference
from app.notifications.service import deliver, due_for_delivery, scan_organization
from app.workspaces.models import Organization
from tests.conftest import auth_headers, make_org, make_user
from tests.test_notifications import smtp  # noqa: F401  (fixture)


def _cu_toate_obligatiile(db, org):
    """Organizație cu salariați, plătitoare de TVA și cu bunuri impozabile: îi privesc toate termenele."""
    from decimal import Decimal

    from app.features.models import OrganizationFeature
    from app.localtax.models import LocalTaxObject

    o = db.get(Organization, org.id)
    o.vat_payer_from = date(2020, 1, 1)
    db.add(OrganizationFeature(organization_id=org.id, feature_code="payroll", enabled_from=date(2020, 1, 1)))
    db.add(LocalTaxObject(organization_id=org.id, kind="building", name="Sediu", taxable_value=Decimal("100000"),
                          rate_pct=Decimal("0.3"), owned_from=date(2020, 1, 1)))  # fmt: skip
    db.flush()


def test_termenul_se_muta_in_prima_zi_lucratoare(db):
    u = make_user(db, "cal1@x.md")
    org = make_org(db, u, "Org C1")
    hm = cs.holiday_map(db, org.id)
    assert cs.effective_due(date(2026, 12, 25), hm) == date(2026, 12, 28)  # Crăciun (vineri) + weekend → luni
    assert cs.effective_due(date(2026, 12, 25) - timedelta(days=1), hm) == date(2026, 12, 24)  # joi, lucrătoare
    assert cs.effective_due(date(2026, 10, 25), hm) == date(2026, 10, 26)  # duminică → luni
    assert cs.effective_due(date(2027, 5, 9), hm) == date(2027, 5, 11)  # 9 mai (duminică) + Paștele Blajinilor 10.05 → marți
    assert cs.effective_due(date(2026, 4, 13), hm) == date(2026, 4, 14)  # a doua zi de Paști


def test_zile_proprii_si_anulare_a_unei_zile_standard(client, db):
    u = make_user(db, "cal2@x.md")
    org = make_org(db, u, "Org C2")
    h, base = auth_headers(u), f"/organizations/{org.id}/calendar"
    std = client.get(f"{base}/holidays?year=2026", headers=h).json()
    assert len(std) >= 13 and all(x["standard"] for x in std)
    assert client.get(f"{base}/working-day?day=2026-12-25", headers=h).json()["effective"] == "2026-12-28"
    # o sâmbătă lucrată (zi mutată) și o zi liberă proprie
    assert client.post(f"{base}/holidays", json={"day": "2026-12-26", "name": "Sâmbătă lucrată", "is_working": True}, headers=h).status_code == 201
    assert client.post(f"{base}/holidays", json={"day": "2026-12-26", "name": "dublură"}, headers=h).status_code == 409
    assert client.get(f"{base}/working-day?day=2026-12-26", headers=h).json()["working"] is True
    # organizația anulează o sărbătoare standard
    r = client.post(f"{base}/holidays", json={"day": "2026-12-25", "name": "lucrăm", "is_working": True}, headers=h)
    assert client.get(f"{base}/working-day?day=2026-12-25", headers=h).json()["effective"] == "2026-12-25"
    assert client.delete(f"{base}/holidays/{r.json()['id']}", headers=h).status_code == 204
    # fără anulare: Crăciunul → sâmbăta lucrată (26.12), adăugată mai sus
    assert client.get(f"{base}/working-day?day=2026-12-25", headers=h).json()["effective"] == "2026-12-26"
    assert client.delete(f"{base}/holidays/{std[0]['id']}", headers=h).status_code == 404  # standard: nu se șterge
    # rolurile non-administrative nu editează
    m = make_user(db, "cal2b@x.md")
    db.add(OrganizationMember(organization_id=org.id, user_id=m.id, role=UserRole.accountant))
    db.flush()
    assert client.post(f"{base}/holidays", json={"day": "2027-02-02", "name": "x"}, headers=auth_headers(m)).status_code == 403


def test_tipuri_de_evenimente_si_generare(client, db):
    u = make_user(db, "cal3@x.md")
    org = make_org(db, u, "Org C3")
    _cu_toate_obligatiile(db, org)
    o = db.get(Organization, org.id)
    h, base = auth_headers(u), f"/organizations/{org.id}/calendar"
    codes = {t["code"]: t for t in client.get(f"{base}/event-types", headers=h).json()}
    assert {"TVA12", "IPC21", "ONG17", "5-CON", "RSF2", "PLATA_IMPOZIT_VENIT", "PLATA_CNAS", "PLATA_CNAM"} <= set(codes)
    assert codes["PLATA_IMPOZIT_VENIT"]["cumulative"] is True and codes["SALARIU"]["is_active"] is False
    # tip nou (TL13, trimestrial, plată), validări, dezactivarea unui tip standard printr-un tip propriu
    new = {"code": "tl13", "name": "Declarația TL13", "kind": "file", "periodicity": "quarter", "due_day": 25, "due_month_offset": 1, "link_title": "TL13"}
    r = client.post(f"{base}/event-types", json=new, headers=h)
    assert r.status_code == 201 and r.json()["code"] == "TL13" and not r.json()["standard"]
    assert client.post(f"{base}/event-types", json=new, headers=h).status_code == 409
    assert client.post(f"{base}/event-types", json={**new, "code": "X1", "kind": "nope"}, headers=h).status_code == 422
    off = client.post(f"{base}/event-types", json={**codes["RSF2"], "is_active": False}, headers=h)
    assert off.status_code == 201
    # evenimentele se generează pentru perioadele încheiate (organizația „veche” de un an)
    o.created_at = o.created_at.replace(year=o.created_at.year - 1)
    db.flush()
    today = date(2026, 12, 4)
    cs.sync_events(db, o, today)
    types = {e.type_code for e in db.scalars(select(CalendarEvent).where(CalendarEvent.organization_id == org.id))}
    assert {"TVA12", "PLATA_CNAS", "TL13"} <= types and "RSF2" not in types and "SALARIU" not in types
    ev = db.scalar(select(CalendarEvent).where(CalendarEvent.organization_id == org.id, CalendarEvent.type_code == "PLATA_CNAS", CalendarEvent.period_from == date(2026, 11, 1)))
    assert ev.due_date == date(2026, 12, 25) and ev.cumulative
    cs.sync_events(db, o, today)  # idempotent
    assert db.scalar(select(CalendarEvent.id).where(CalendarEvent.id == ev.id)) == ev.id
    # plata se marchează manual; depunerea din calendar nu
    done = client.post(f"{base}/events/{ev.id}/done", headers=h)
    assert done.status_code == 204
    listed = {e["id"]: e for e in client.get(f"{base}/events", headers=h).json()}
    assert listed[str(ev.id)]["state"] == "done" and listed[str(ev.id)]["shifted"] is True and listed[str(ev.id)]["effective_due"] == "2026-12-28"
    assert client.post(f"{base}/events/{ev.id}/reopen", headers=h).status_code == 204


def test_aminteste_mi_pe_eveniment(client, db, smtp):  # noqa: F811
    boss, other = make_user(db, "cal4@x.md"), make_user(db, "cal4b@x.md")
    org = make_org(db, boss, "Org C4")
    _cu_toate_obligatiile(db, org)
    db.add(OrganizationMember(organization_id=org.id, user_id=other.id, role=UserRole.accountant))
    o = db.get(Organization, org.id)
    o.created_at = o.created_at.replace(year=o.created_at.year - 1)
    db.flush()
    today = date(2026, 12, 21)  # luni; plata din 25.12 se mută luni 28.12
    h, base = auth_headers(boss), f"/organizations/{org.id}/calendar"
    cs.sync_events(db, o, today)
    ev = db.scalar(select(CalendarEvent).where(CalendarEvent.organization_id == org.id, CalendarEvent.type_code == "PLATA_CNAM", CalendarEvent.period_from == date(2026, 11, 1)))
    assert client.post(f"{base}/events/{ev.id}/subscribe", json={"days_before": 10}, headers=h).status_code == 200
    # utilizatorul NU are notificările globale active — abonarea pe eveniment funcționează totuși
    assert db.scalar(select(NotificationPreference.id).where(NotificationPreference.user_id == boss.id)) is None
    early = date(2026, 12, 10)  # 28.12 − 10 zile = 18.12; încă prea devreme la 10.12
    assert scan_organization(db, o, early) == []
    ids = scan_organization(db, o, today)
    assert len(ids) == 1
    row = db.get(NotificationLog, ids[0])
    assert row.recipient == "cal4@x.md" and "CNAM" in row.subject
    assert "28.12.2026" in row.body and "nelucrătoare" in row.body and "Ordine de plată" in row.body
    assert deliver(db, ids[0]).status == "sent"
    assert scan_organization(db, o, today) == []  # nu se repetă
    assert scan_organization(db, o, today + timedelta(days=2)) == []  # nici la rulările următoare
    # altă persoană nu primește nimic; anularea oprește mesajul
    assert client.get(f"{base}/events", headers=auth_headers(other)).status_code == 200
    ev2 = db.scalar(select(CalendarEvent).where(CalendarEvent.organization_id == org.id, CalendarEvent.type_code == "PLATA_CNAS", CalendarEvent.period_from == date(2026, 11, 1)))
    assert client.post(f"{base}/events/{ev2.id}/subscribe", json={"days_before": 30}, headers=h).status_code == 200
    assert client.delete(f"{base}/events/{ev2.id}/subscribe", headers=h).status_code == 204
    assert scan_organization(db, o, today) == []
    # un eveniment deja închis nu mai notifică
    assert client.post(f"{base}/events/{ev2.id}/subscribe", json={"days_before": 30}, headers=h).status_code == 200
    assert client.post(f"{base}/events/{ev2.id}/done", headers=h).status_code == 204
    assert scan_organization(db, o, today) == []
    assert due_for_delivery(db) == []


def test_izolare_calendar_pe_organizatii(client, db):
    a, b = make_user(db, "cal5a@x.md"), make_user(db, "cal5b@x.md")
    org_a, org_b = make_org(db, a, "Org A5"), make_org(db, b, "Org B5")
    ha, hb = auth_headers(a), auth_headers(b)
    client.post(f"/organizations/{org_a.id}/calendar/holidays", json={"day": "2027-03-03", "name": "doar A"}, headers=ha)
    assert "doar A" not in [x["name"] for x in client.get(f"/organizations/{org_b.id}/calendar/holidays?year=2027", headers=hb).json()]
    assert client.get(f"/organizations/{org_a.id}/calendar/holidays", headers=hb).status_code == 404
    t = client.post(f"/organizations/{org_a.id}/calendar/event-types", json={"code": "BIJ17", "name": "BIJ17", "kind": "file", "periodicity": "year"}, headers=ha).json()
    assert client.delete(f"/organizations/{org_b.id}/calendar/event-types/{t['id']}", headers=hb).status_code == 404
    assert db.scalar(select(CalendarEventType.id).where(CalendarEventType.id == t["id"])) is not None


def test_termene_pe_regim_fiscal_mutare_inapoi_si_ce_lipseste(db):
    from datetime import datetime

    from app.posting.models import AccountingPolicy

    u = make_user(db, "cal9@x.md")
    org = make_org(db, u, "Org C9")
    _cu_toate_obligatiile(db, org)
    o = db.get(Organization, org.id)
    o.created_at = datetime(2025, 1, 1)
    pol = AccountingPolicy(organization_id=org.id, valid_from=date(2025, 1, 1), settings={"it_park_resident": True})
    db.add(pol)
    db.flush()
    today = date(2026, 12, 8)
    cs.sync_events(db, o, today)
    codes = set(db.scalars(select(CalendarEvent.type_code).where(CalendarEvent.organization_id == org.id)))
    assert {"IU17", "TAXA_MITP", "IPC21"} <= codes
    assert not codes & {"PLATA_IMPOZIT_VENIT", "PLATA_IMM4", "TL13"}
    # IMM 4%: plata trimestrială, fără IU17
    pol.settings = {"tax_regime": "imm4"}
    db.flush()
    cs.sync_events(db, o, today)
    codes = set(db.scalars(select(CalendarEvent.type_code).where(CalendarEvent.organization_id == org.id)))
    assert "PLATA_IMM4" in codes
    # situațiile financiare: 30.05.2027 e duminică → vineri 28.05, nu luni
    hm = cs.holiday_map(db, org.id)
    assert cs.effective_due(date(2027, 5, 30), hm, back=True) == date(2027, 5, 28)
    # ce lipsește: salariile necalculate pe noiembrie pentru IPC21
    miss = cs.missing_for(db, org.id, "IPC21", date(2026, 11, 1), date(2026, 11, 30), {})
    assert any("salariile necalculate: 11.2026" in m for m in miss)
    assert cs.missing_for(db, org.id, "TVA12", date(2026, 11, 1), date(2026, 11, 30), {}) == []


def test_termene_doar_cele_care_privesc_organizatia(db):
    """Fără salariați, neplătitor de TVA, fără bunuri: fără IPC21, plăți salariale, TVA12, TL13; UNIF25 doar ÎI / GȚ."""
    from datetime import datetime

    from app.core.enums import EntityType

    u = make_user(db, "cal10@x.md")
    org = make_org(db, u, "Org C10")
    o = db.get(Organization, org.id)
    o.created_at = datetime(2025, 1, 1)
    db.flush()
    today = date(2026, 12, 8)
    skip = cs.not_applicable(db, o, today)
    assert {"IPC21", "PLATA_CNAS", "TVA12", "TL13", "BIJ17", "UNIF25"} <= skip
    cs.sync_events(db, o, today)
    codes = set(db.scalars(select(CalendarEvent.type_code).where(CalendarEvent.organization_id == org.id)))
    assert not codes & skip
    o.entity_type = EntityType.ii
    db.flush()
    assert "UNIF25" not in cs.not_applicable(db, o, today)
