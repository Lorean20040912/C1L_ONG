"""Preluarea zilnică a facturilor primite din SIA e-Factura prin API (ca cumpărător), cu înregistrarea automată
a rândurilor după regula furnizorului (`app.autopost`). Funcțiile nu fac commit, în afară de sarcina din worker."""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crypto import decrypt
from app.efactura.api import ROLE_BUYER, EfacturaApiError, EfacturaClient
from app.efactura.models import EfacturaApiSettings, EfacturaMessage
from app.efactura.service import EfacturaError, import_invoice

DRAFT, REFUSED, CANCELLED = 0, 2, 5
OVERLAP_DAYS = 3  # facturile semnate cu întârziere: fereastra se suprapune câteva zile


@dataclass
class SyncResult:
    found: int = 0
    imported: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def client_for(settings: EfacturaApiSettings, http=None) -> EfacturaClient:
    return EfacturaClient(settings.username, decrypt(settings.password_enc), settings.url, http=http)


def sync_received(db: Session, org: uuid.UUID, client: EfacturaClient, date_from: date, date_to: date,
                  user_id=None) -> SyncResult:  # fmt: skip
    res = SyncResult()
    remote = [r for r in client.search(role=ROLE_BUYER, date_from=date_from, date_to=date_to)
              if r.status not in (DRAFT, CANCELLED, REFUSED) and r.seria and r.number]  # fmt: skip
    res.found = len(remote)
    known = set(db.scalars(select(EfacturaMessage.efactura_id).where(EfacturaMessage.organization_id == org,
                                                                      EfacturaMessage.direction == "received")))  # fmt: skip
    todo = [r for r in remote if not any(k.endswith(f":{r.seria}{r.number}") for k in known)]
    res.skipped = len(remote) - len(todo)
    from app.efactura import sfs
    from app.efactura.remote import other_company
    from app.workspaces.models import Organization

    org_idno = db.get(Organization, org).idno
    for i in range(0, len(todo), 20):
        batch = todo[i:i + 20]
        for inv in client.xml_by_seria_number([(r.seria, r.number) for r in batch]):
            if not inv.xml:
                res.errors.append(f"{inv.seria}{inv.number}: {inv.message or 'fără XML'}")
                continue
            try:
                other = other_company(org_idno, ROLE_BUYER, (sfs.parse(inv.xml, inv.seria, inv.number) or [None])[0]) if sfs.is_sfs(inv.xml) else None
            except sfs.SfsFormatError:
                other = None
            if other:
                res.errors.append(f"{inv.seria}{inv.number}: cumpărătorul are IDNO {other}, nu e firma deschisă")
                continue
            sp = db.begin_nested()
            try:
                import_invoice(db, organization_id=org, user_id=user_id, text=inv.xml, seria=inv.seria, number=inv.number)
                sp.commit()
                res.imported += 1
            except EfacturaError as exc:
                sp.rollback()
                if "deja" in str(exc):
                    res.skipped += 1
                else:
                    res.errors.append(f"{inv.seria}{inv.number}: {exc}")
    return res


def run_for(db: Session, settings: EfacturaApiSettings, today: date | None = None, http=None) -> SyncResult:
    today = today or date.today()
    # prima preluare (nicio factură primită încă): ultimele 12 luni; apoi de la ultima preluare
    had = db.scalar(select(EfacturaMessage.id).where(EfacturaMessage.organization_id == settings.organization_id,
                                                     EfacturaMessage.direction == "received").limit(1))  # fmt: skip
    start = (settings.synced_until - timedelta(days=OVERLAP_DAYS)) if settings.synced_until and had else today - timedelta(days=365)
    settings.last_sync_at = datetime.now()
    try:
        res = sync_received(db, settings.organization_id, client_for(settings, http), start, today)
    except EfacturaApiError as exc:
        settings.last_status, settings.last_error = "error", str(exc)
        db.flush()
        raise
    settings.last_status = "ok" if not res.errors else "partial"
    settings.last_error = "; ".join(res.errors[:10]) or None
    settings.synced_until = today
    db.flush()
    return res


def run_daily() -> dict:
    """Sarcina din worker: toate organizațiile cu sincronizare automată, apoi reprogramare peste 24 de ore."""
    from app.core.db import SessionLocal

    done = failed = 0
    try:
        with SessionLocal() as db:
            for s in db.scalars(select(EfacturaApiSettings).where(EfacturaApiSettings.auto_sync.is_(True))).all():
                try:
                    run_for(db, s)
                    done += 1
                except EfacturaApiError:
                    failed += 1
                db.commit()
    finally:
        schedule_next()
    return {"organizations": done, "errors": failed}


LOCK_KEY = "contahub:efactura-sync:scheduled"


def schedule_next(*, first: bool = False) -> bool:
    from rq import Queue

    from app.worker import QUEUE_NAME, connection

    conn = connection()
    if first:
        if not conn.set(LOCK_KEY, "1", nx=True, ex=26 * 3600):
            return False
        Queue(QUEUE_NAME, connection=conn).enqueue_in(timedelta(minutes=5), run_daily)
        return True
    conn.set(LOCK_KEY, "1", ex=26 * 3600)
    Queue(QUEUE_NAME, connection=conn).enqueue_in(timedelta(hours=24), run_daily)
    return True
