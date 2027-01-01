"""Stocarea originalelor: alegerea furnizorului, calea (organizație / grant / linie / an-lună), înregistrarea
fișierelor, mutarea la schimbarea grantului sau liniei și logica unei încercări de încărcare (rulată de worker).

Funcțiile de aici nu fac commit (regula proiectului); încărcarea se pune în coadă DOAR după commit-ul tranzacției
(`queue_upload` memorează id-ul în sesiune, ascultătorul `after_commit` îl trimite în coadă).
"""

import uuid
from collections.abc import Callable
from datetime import date, datetime, timezone

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.bank.models import BankAccount, BankImport
from app.core.config import get_settings
from app.core.crypto import decrypt
from app.documents.models import Document, Invoice, InvoiceLine, PaymentOrder, PaymentOrderLine
from app.grants.models import BudgetLine, Grant
from app.storage.base import StorageBackend, StorageError, join_path, safe_name
from app.storage.gdrive import GoogleDriveStorage, service_account_from_env
from app.storage.local import LocalFolderStorage
from app.storage.models import StorageConnection, StoredFile
from app.workspaces.models import Organization

TYPE_LABELS = {
    "invoice": "factură", "e_invoice": "e-factură", "payment_order": "ordin de plată", "bank_statement": "extras",
    "contract": "contract", "act": "act", "receipt": "chitanță", "individual_payment": "plată", "other": "document",
}  # fmt: skip

# înlocuibil în teste: (conexiune) -> StorageBackend
BackendFactory = Callable[[StorageConnection], StorageBackend]
_factory_override: BackendFactory | None = None


def set_backend_factory(factory: BackendFactory | None) -> None:
    global _factory_override
    _factory_override = factory


def build_backend(conn: StorageConnection) -> StorageBackend:
    if _factory_override:
        return _factory_override(conn)
    s = get_settings()
    if conn.provider == "local":
        return LocalFolderStorage(s.storage_local_root, conn.root_path)
    if conn.provider == "google_drive":
        oauth = None
        if conn.auth_mode == "oauth":
            oauth = {
                "client_id": s.google_oauth_client_id, "client_secret": s.google_oauth_client_secret,
                "refresh_token": decrypt(conn.credentials_enc) if conn.credentials_enc else None,
            }  # fmt: skip
        return GoogleDriveStorage(
            auth_mode=conn.auth_mode or "service_account", root_id=conn.root_path,
            service_account=service_account_from_env() if conn.auth_mode != "oauth" else None, oauth=oauth,
        )  # fmt: skip
    raise StorageError("Furnizor de stocare necunoscut")


def get_connection(db: Session, organization_id: uuid.UUID, only_active: bool = True, provider: str | None = None) -> StorageConnection | None:
    """Fără `provider`: arhiva aleasă (rândul implicit). Cu `provider`: conexiunea acelui furnizor (Drive rămâne pentru
    răsfoire și salvare chiar dacă arhiva e pe calculator)."""
    q = select(StorageConnection).where(StorageConnection.organization_id == organization_id)
    if provider:
        q = q.where(StorageConnection.provider == provider)
    if only_active:
        q = q.where(StorageConnection.is_active.is_(True))
    return db.scalars(q.order_by(StorageConnection.is_default.desc().nulls_last(), StorageConnection.id).limit(1)).first()


# ---------------------------------------------------------------- calea

def _month(d: date | datetime | None) -> str:
    return f"{d:%Y-%m}" if d else "fără dată"


def _line_and_grant(db: Session, doc: Document) -> tuple[BudgetLine | None, Grant | None]:
    line_id = grant_id = None
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    if inv:
        line_id = db.scalar(
            select(InvoiceLine.budget_line_id)
            .where(InvoiceLine.invoice_id == inv.id, InvoiceLine.budget_line_id.is_not(None))
            .order_by(InvoiceLine.position).limit(1)
        )  # fmt: skip
    else:
        po = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc.id))
        if po:
            line_id, grant_id = po.nko_budget_line_id, po.nko_grant_id
            if not (line_id or grant_id):
                grant_id = db.scalar(
                    select(PaymentOrderLine.grant_id).where(PaymentOrderLine.payment_order_id == po.id, PaymentOrderLine.grant_id.is_not(None)).limit(1)
                )
            if not (line_id or grant_id) and po.bank_account_id:
                grant_id = db.scalar(select(BankAccount.grant_id).where(BankAccount.id == po.bank_account_id))
    line = db.get(BudgetLine, line_id) if line_id else None
    if line:
        grant_id = line.grant_id
    grant = db.get(Grant, grant_id) if grant_id else None
    return line, grant


KIND_FOLDERS = {
    "invoice": "Facturi", "e_invoice": "Facturi", "payment_order": "Bancă", "bank_statement": "Bancă",
    "contract": "Contracte", "act": "Acte", "receipt": "Casă", "individual_payment": "Bancă",
}  # fmt: skip


def _kind_folder(db: Session, doc: Document) -> str:
    """Mapa documentelor fără proiect: Salarii (plata salariului și a contribuțiilor), Bancă, Casă, Facturi, Contracte…"""
    kind = doc.type.value if doc.type else "other"
    from app.sales.models import SalesInvoice  # import local: sales depinde indirect de stocare

    if db.scalar(select(SalesInvoice.id).where(SalesInvoice.document_id == doc.id)):
        return "Facturi emise"
    if kind in ("invoice", "e_invoice") or db.scalar(select(Invoice.id).where(Invoice.document_id == doc.id)):
        return "Facturi primite"
    if kind == "payment_order":
        po = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == doc.id))
        if po and (po.tax_kind or db.scalar(select(PaymentOrderLine.id).where(PaymentOrderLine.payment_order_id == po.id, PaymentOrderLine.payroll_entry_id.is_not(None)).limit(1))):
            return "Salarii"
    return KIND_FOLDERS.get(kind, "Alte documente")


def compute_placement(db: Session, sf: StoredFile) -> tuple[list[str], str]:
    """(foldere, nume fișier): `<organizație>/<grant>/<linie de buget>/<an-lună>/<fișier>`; fără grant: `<organizație>/<fel>/<an-lună>/<fișier>`.
    Cu aranjarea „pe proiecte” (`storage_connections.layout = project`): `arrange.project_placement`."""
    org = db.get(Organization, sf.organization_id)
    org_name = safe_name(org.name if org else None, "Organizație")
    original = safe_name(sf.file_name, "original", 100)
    conn = db.get(StorageConnection, sf.connection_id) if sf.connection_id else None
    if sf.document_id and conn is not None and conn.layout == "project":
        from app.storage.arrange import project_placement, unique_in_storage

        parts, name = project_placement(db, db.get(Document, sf.document_id), sf.file_name, sf.mime_type)
        return parts, unique_in_storage(db, sf, parts, name)
    if sf.document_id:
        doc = db.get(Document, sf.document_id)
        line, grant = _line_and_grant(db, doc)
        month = _month(doc.doc_date or doc.created_at)
        if grant:  # ONG: proiect → linie de buget → lună
            parts = [
                org_name,
                safe_name(f"{grant.code} {grant.title}"),
                safe_name(f"{line.code} {line.name}" if line else None, "Fără linie de buget"),
                month,
            ]
        else:  # restul: pe feluri de documente → lună
            parts = [org_name, _kind_folder(db, doc), month]
        label = TYPE_LABELS.get(doc.type.value if doc.type else "other", "document")
        stem = " ".join(x for x in (f"{doc.doc_date:%Y-%m-%d}" if doc.doc_date else "", label, doc.doc_number or "") if x)
        return parts, safe_name(f"{stem} [{str(doc.id)[:8]}] {original}", "original", 150)
    imp = db.get(BankImport, sf.bank_import_id)
    bank = db.get(BankAccount, imp.bank_account_id)
    iban = bank.iban
    parts = [org_name, "Bancă", "Extrase", safe_name(f"{bank.bank_name or 'Banca'} {iban[-4:]}"), _month(imp.imported_at)]
    return parts, safe_name(f"[{str(imp.id)[:8]}] {original}", "extras", 150)


def _desired(db: Session, sf: StoredFile) -> str:
    parts, name = compute_placement(db, sf)
    return join_path(parts, name)


# ---------------------------------------------------------------- înregistrare / coadă

def queue_upload(db: Session, stored_file_id: uuid.UUID) -> None:
    db.info.setdefault("storage_jobs", set()).add(stored_file_id)


def enqueue_job(stored_file_id: uuid.UUID) -> None:  # înlocuibil în teste
    from rq import Retry

    from app.storage.jobs import upload_job
    from app.worker import enqueue

    enqueue(upload_job, str(stored_file_id), retry=Retry(max=4, interval=[30, 120, 600, 1800]))


dispatcher: Callable[[uuid.UUID], None] = enqueue_job


def enqueue_payroll(organization_id: uuid.UUID, year: int, month: int) -> None:  # înlocuibil în teste
    from rq import Retry

    from app.storage.jobs import payroll_job
    from app.worker import enqueue

    enqueue(payroll_job, str(organization_id), year, month, retry=Retry(max=3, interval=[60, 600, 1800]))


payroll_dispatcher: Callable[[uuid.UUID, int, int], None] = enqueue_payroll


def payroll_paid(db: Session, organization_id: uuid.UUID, year: int, month: int) -> None:
    """Salariul lunii s-a plătit: borderoul de calcul pleacă în arhivă (în fundal, dacă arhiva e configurată)."""
    if get_connection(db, organization_id) is None:
        return
    try:
        payroll_dispatcher(organization_id, year, month)
    except Exception:  # noqa: BLE001 - coada indisponibilă: se poate pune de mână din „Arhiva documentelor”
        pass


@event.listens_for(Session, "after_commit")
def _dispatch_after_commit(session: Session) -> None:
    ids = session.info.pop("storage_jobs", None)
    for sid in ids or ():
        try:
            dispatcher(sid)
        except Exception:  # noqa: BLE001 - coada indisponibilă: rămâne „în așteptare”, o preia verificarea periodică
            pass


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session: Session) -> None:
    session.info.pop("storage_jobs", None)


def _new(db: Session, conn: StorageConnection, **kw) -> StoredFile:
    sf = StoredFile(organization_id=conn.organization_id, connection_id=conn.id, status="pending", **kw)
    db.add(sf)
    db.flush()
    sf.desired_path = _desired(db, sf)
    queue_upload(db, sf.id)
    return sf


def register_document(db: Session, doc: Document, data: bytes, file_name: str | None = None, mime: str | None = None) -> StoredFile | None:
    """Pune originalul documentului la încărcare (None dacă organizația nu are stocare activă)."""
    conn = get_connection(db, doc.organization_id)
    if conn is None:
        return None
    existing = db.scalar(select(StoredFile).where(StoredFile.document_id == doc.id))
    if existing:
        return existing
    return _new(db, conn, document_id=doc.id, file_name=file_name or doc.file_name, mime_type=mime or doc.mime_type, size_bytes=len(data), content=data)


def register_bank_import(db: Session, record: BankImport, data: bytes) -> StoredFile | None:
    conn = get_connection(db, record.organization_id)
    if conn is None or db.scalar(select(StoredFile.id).where(StoredFile.bank_import_id == record.id)):
        return None
    return _new(db, conn, bank_import_id=record.id, file_name=record.file_name, mime_type="application/octet-stream", size_bytes=len(data), content=data)


# ---------------------------------------------------------------- mutare la schimbări

def _reconcile(db: Session, sf: StoredFile) -> bool:
    want = _desired(db, sf)
    if want == sf.desired_path and not (sf.remote_id and sf.remote_path != want):
        return False
    sf.desired_path = want
    if sf.remote_id and sf.remote_path != want:
        sf.status, sf.updated_at = "pending", datetime.now(timezone.utc)
        queue_upload(db, sf.id)
    return True


def reconcile_document(db: Session, document_id: uuid.UUID) -> None:
    """După schimbarea grantului / liniei / datei documentului: recalculează calea și pune mutarea în coadă."""
    db.flush()
    sf = db.scalar(select(StoredFile).where(StoredFile.document_id == document_id))
    if sf:
        _reconcile(db, sf)


def reconcile_org(db: Session, organization_id: uuid.UUID) -> int:
    """După redenumirea / modificarea unui grant sau a unei linii de buget: toate fișierele organizației."""
    db.flush()
    n = 0
    for sf in db.scalars(select(StoredFile).where(StoredFile.organization_id == organization_id).limit(5000)):
        n += _reconcile(db, sf)
    return n


# ---------------------------------------------------------------- o încercare de încărcare / mutare

def process_stored_file(db: Session, stored_file_id: uuid.UUID) -> StoredFile | None:
    """Încarcă (sau mută) fișierul; la eșec ridică `StorageError` (jobul înregistrează eroarea și RQ reîncearcă)."""
    sf = db.scalar(select(StoredFile).where(StoredFile.id == stored_file_id).with_for_update())
    if sf is None:
        return None
    want = _desired(db, sf)
    sf.desired_path = want
    if sf.status == "uploaded" and sf.remote_path == want:
        return sf
    conn = db.get(StorageConnection, sf.connection_id) if sf.connection_id else None
    if conn is None or not conn.is_active:
        raise StorageError("Organizația nu mai are o conexiune de stocare activă")
    backend = build_backend(conn)
    parts, name = compute_placement(db, sf)
    if sf.remote_id:
        ref = backend.move(sf.remote_id, parts, name)
    else:
        if sf.content is None:
            raise StorageError("Conținutul originalului lipsește; încărcați-l din nou")
        ref = backend.upload(parts, name, sf.content, sf.mime_type)
    now = datetime.now(timezone.utc)
    sf.remote_id, sf.remote_url, sf.remote_path = ref.remote_id, ref.url, ref.path
    sf.content = None
    sf.status, sf.last_error, sf.uploaded_at, sf.updated_at = "uploaded", None, now, now
    conn.last_sync_at = now
    return sf


def record_failure(db: Session, stored_file_id: uuid.UUID, message: str) -> None:
    sf = db.get(StoredFile, stored_file_id)
    if sf:
        sf.status, sf.last_error = "error", message[:500]
        sf.attempts = (sf.attempts or 0) + 1
        sf.updated_at = datetime.now(timezone.utc)
