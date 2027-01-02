"""Actualizarea săptămânală a registrelor publice în worker (ASP publică săptămânal, SFS anual/trimestrial)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

LOCK_KEY = "contahub:registry-update:scheduled"
EVERY = timedelta(days=7)


def _is_fresh(db) -> bool:
    from app.registry.models import RegistryImport

    last = db.scalar(select(RegistryImport.imported_at).where(RegistryImport.kind == "rsud"))
    if last is None:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last < EVERY - timedelta(hours=12)


def run_weekly() -> dict:
    """Descarcă și încarcă registrele dacă ultima încărcare e mai veche de o săptămână; apoi se reprogramează."""
    from app.core.db import SessionLocal
    from app.registry.update import update

    try:
        with SessionLocal() as db:
            if _is_fresh(db):
                return {"skipped": True}
            return update(db, log=lambda _m: None)
    finally:
        schedule_next()


def schedule_next(*, first: bool = False) -> bool:
    from rq import Queue

    from app.worker import QUEUE_NAME, connection

    conn = connection()
    if first:
        if not conn.set(LOCK_KEY, "1", nx=True, ex=8 * 24 * 3600):
            return False
        Queue(QUEUE_NAME, connection=conn).enqueue_in(timedelta(minutes=15), run_weekly, job_timeout=3600)
        return True
    conn.set(LOCK_KEY, "1", ex=8 * 24 * 3600)
    Queue(QUEUE_NAME, connection=conn).enqueue_in(EVERY, run_weekly, job_timeout=3600)
    return True
