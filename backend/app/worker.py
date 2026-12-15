"""Worker-ul pentru sarcinile lungi (OCR, import bancar, rapoarte mari...).

Pornire: `python -m app.worker`. Sarcinile se pun în coadă cu `enqueue(...)`.
"""

from redis import Redis
from rq import Queue, Worker

from app.core.config import get_settings

QUEUE_NAME = "default"


def connection() -> Redis:
    return Redis.from_url(get_settings().redis_url)


def enqueue(func, *args, **kwargs):
    return Queue(QUEUE_NAME, connection=connection()).enqueue(func, *args, **kwargs)


def ping() -> str:
    """Sarcină de verificare: worker-ul primește și execută lucrări."""
    return "pong"


def main() -> None:
    from app.fix6.sync import schedule_next

    try:
        schedule_next(first=True)  # sincronizarea surselor de documente: prima verificare la pornire
    except Exception:  # noqa: BLE001 - worker-ul pornește și fără sincronizare
        pass
    try:
        from app.storage.jobs import schedule_sweep

        schedule_sweep(first=True)  # verificarea periodică a încărcărilor în așteptare / cu eroare (stocare externă)
        from app.notifications.jobs import schedule_next as schedule_notifications

        schedule_notifications(first=True)  # notificările pe e-mail: scanare periodică
        from app.efactura.sync import schedule_next as schedule_efactura

        schedule_efactura(first=True)  # facturile primite din e-Factura (API), zilnic
        from app.registry.jobs import schedule_next as schedule_registry

        schedule_registry(first=True)  # registrele ASP / SFS pentru căutarea după IDNO, săptămânal
    except Exception:  # noqa: BLE001
        pass
    Worker([QUEUE_NAME], connection=connection()).work(with_scheduler=True)


if __name__ == "__main__":
    main()
