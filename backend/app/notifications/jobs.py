"""Sarcinile RQ ale notificărilor: trimiterea unui mesaj și rularea periodică (scanare + trimitere + reîncercări)."""

import uuid
from datetime import date, timedelta

from sqlalchemy import select

from app.core.config import get_settings

LOCK_KEY = "contahub:notifications:scheduled"


def deliver_log(log_id: str) -> str | None:
    """Sarcina RQ pentru un mesaj din jurnal."""
    from app.core.db import SessionLocal
    from app.notifications.service import deliver

    with SessionLocal() as db:
        row = deliver(db, uuid.UUID(log_id))
        return row.status if row else None


def enqueue_delivery(log_id: uuid.UUID) -> bool:
    """Pune trimiterea în coada worker-ului; fără Redis mesajul rămâne `queued` și îl preia rularea periodică."""
    try:
        from app.worker import enqueue

        enqueue(deliver_log, str(log_id))
        return True
    except Exception:  # noqa: BLE001 - coada indisponibilă nu trebuie să strice cererea
        return False


def run_scan(today: date | None = None) -> dict:
    """Scanează organizațiile, apoi trimite tot ce e scadent (mesaje noi și reîncercări)."""
    from app.core.db import SessionLocal
    from app.notifications.mailer import smtp_configured
    from app.notifications.service import deliver, due_for_delivery, scan_organization
    from app.workspaces.models import Organization

    today = today or date.today()
    if not smtp_configured():
        return {"queued": 0, "sent": 0, "skipped": "smtp"}
    queued = sent = failed = 0
    with SessionLocal() as db:
        for org in db.scalars(select(Organization)).all():
            try:
                queued += len(scan_organization(db, org, today))
                db.commit()
            except Exception:  # noqa: BLE001 - o organizație cu probleme nu oprește restul
                db.rollback()
        for log_id in due_for_delivery(db):
            row = deliver(db, log_id)
            sent += bool(row and row.status == "sent")
            failed += bool(row and row.status in ("retry", "failed"))
    return {"queued": queued, "sent": sent, "failed": failed}


def run_scheduled() -> dict:
    """Sarcina RQ periodică; lanțul continuă chiar dacă o rulare a eșuat."""
    try:
        return run_scan()
    finally:
        schedule_next()


def schedule_next(*, first: bool = False) -> bool:
    """Auto-reprogramare, ca la sincronizarea surselor: `first=True` (pornirea worker-ului) pornește lanțul
    doar dacă nu există deja unul activ (cheie Redis cu expirare)."""
    tick = get_settings().notifications_tick_minutes
    if tick <= 0:
        return False
    from rq import Queue

    from app.worker import QUEUE_NAME, connection

    conn = connection()
    ttl = tick * 60 * 2 + 60
    if first:
        if not conn.set(LOCK_KEY, "1", nx=True, ex=ttl):
            return False
        Queue(QUEUE_NAME, connection=conn).enqueue(run_scheduled)
        return True
    conn.set(LOCK_KEY, "1", ex=ttl)
    Queue(QUEUE_NAME, connection=conn).enqueue_in(timedelta(minutes=tick), run_scheduled)
    return True
