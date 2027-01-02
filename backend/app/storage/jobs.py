"""Sarcinile RQ ale stocării: încărcarea unui fișier (cu reîncercări) și verificarea periodică."""

import uuid
from datetime import timedelta

from sqlalchemy import or_, select

from app.storage import service
from app.storage.base import StorageError
from app.storage.models import StoredFile

LOCK_KEY = "contahub:storage-sweep:scheduled"
MAX_SWEEP = 200
MAX_ATTEMPTS = 20  # verificarea periodică nu mai reîncearcă după atâtea eșecuri (rămâne „eroare”, retry manual)


def upload_job(stored_file_id: str) -> str:
    """Sarcina RQ: o încercare. La eșec salvează eroarea și o ridică din nou, ca RQ să reîncerce cu pauze crescânde."""
    from app.core.db import SessionLocal

    sid = uuid.UUID(stored_file_id)
    with SessionLocal() as db:
        try:
            sf = service.process_stored_file(db, sid)
            db.commit()
            return sf.status if sf else "missing"
        except StorageError as exc:
            db.rollback()
            service.record_failure(db, sid, str(exc))
            db.commit()
            raise


def pending_ids(db) -> list[uuid.UUID]:
    q = (
        select(StoredFile.id)
        .where(or_(StoredFile.status == "pending", StoredFile.status == "error"), StoredFile.attempts < MAX_ATTEMPTS)
        .order_by(StoredFile.updated_at).limit(MAX_SWEEP)
    )  # fmt: skip
    return list(db.scalars(q))


def sweep() -> dict:
    """Reia încărcările rămase în așteptare sau cu eroare (Redis căzut, worker oprit), apoi se reprogramează."""
    from app.core.db import SessionLocal

    done = failed = 0
    try:
        with SessionLocal() as db:
            ids = pending_ids(db)
        for sid in ids:
            try:
                upload_job(str(sid))
                done += 1
            except StorageError:
                failed += 1
    finally:
        schedule_sweep()
    return {"ok": done, "errors": failed}


def schedule_sweep(*, first: bool = False) -> bool:
    from rq import Queue

    from app.core.config import get_settings
    from app.worker import QUEUE_NAME, connection

    tick = get_settings().storage_sweep_minutes
    if tick <= 0:
        return False
    conn = connection()
    ttl = tick * 60 * 2 + 60
    if first:
        if not conn.set(LOCK_KEY, "1", nx=True, ex=ttl):
            return False
        Queue(QUEUE_NAME, connection=conn).enqueue(sweep)
        return True
    conn.set(LOCK_KEY, "1", ex=ttl)
    Queue(QUEUE_NAME, connection=conn).enqueue_in(timedelta(minutes=tick), sweep)
    return True


def archive_payroll(db, organization_id: uuid.UUID, year: int, month: int) -> str | None:
    """Borderoul de calcul al lunii (PDF) în arhiva aleasă: `<organizație>/Salarii/<an-lună>/`. None = fără arhivă."""
    from app.l5 import borderou
    from app.storage.base import safe_name
    from app.workspaces.models import Organization

    conn = service.get_connection(db, organization_id)
    if conn is None:
        return None
    data = borderou.to_pdf(borderou.build(db, organization_id, year, month))
    org = db.get(Organization, organization_id)
    parts = [safe_name(org.name if org else None, "Organizație"), "Salarii", f"{year}-{month:02d}"]
    ref = service.build_backend(conn).upload(parts, f"Borderou de calcul {month:02d}.{year}.pdf", data, "application/pdf")
    return ref.path


def payroll_job(organization_id: str, year: int, month: int) -> str:
    from app.core.db import SessionLocal

    with SessionLocal() as db:
        return archive_payroll(db, uuid.UUID(organization_id), year, month) or "fără arhivă"
