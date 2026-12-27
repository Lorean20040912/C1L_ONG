"""e-Factura: import XML → factură primită, export XML al facturii, statutul mesajelor."""

from typing import Literal
import io
import uuid
import zipfile
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.efactura.models import EfacturaMessage
from app.efactura.l2_export import export_l2_sale, is_l2_sale, l2_sale_problems
from app.efactura.service import (
    STATUSES,
    TRANSITIONS,
    EfacturaError,
    export_invoice,
    export_sales_invoice,
    import_invoice,
    sales_invoice_problems,
)
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/efactura", tags=["e-Factura"])


class MessageOut(BaseModel):
    id: uuid.UUID
    direction: str
    efactura_id: str
    status: str | None
    document_id: uuid.UUID | None
    synced_at: datetime | None

    model_config = {"from_attributes": True}


class ImportIn(BaseModel):
    xml: str = Field(min_length=1, max_length=5_000_000)


class StatusIn(BaseModel):
    status: str


def _message(db: Session, ctx: OrgContext, message_id: uuid.UUID) -> EfacturaMessage:
    msg = db.scalar(
        select(EfacturaMessage).where(EfacturaMessage.id == message_id,
                                      EfacturaMessage.organization_id == ctx.organization_id)  # fmt: skip
    )
    if msg is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mesajul nu a fost găsit")
    return msg


def _fail(db: Session, exc: EfacturaError) -> HTTPException:
    db.rollback()
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))


@router.get("/messages", response_model=list[MessageOut])
def list_messages(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[EfacturaMessage]:
    return list(
        db.scalars(
            select(EfacturaMessage)
            .where(EfacturaMessage.organization_id == ctx.organization_id)
            .order_by(EfacturaMessage.synced_at.desc().nulls_last(), EfacturaMessage.efactura_id)
            .limit(500)
        )
    )


@router.post("/import", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
def import_xml(body: ImportIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> EfacturaMessage:
    ctx.require(POSTING_ROLES)
    try:
        _, msg = import_invoice(db, organization_id=ctx.organization_id, user_id=ctx.user.id, text=body.xml)
    except EfacturaError as exc:
        raise _fail(db, exc) from None
    db.commit()
    return msg


@router.post("/invoices/{document_id}/export", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
def export_xml(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> EfacturaMessage:
    ctx.require(POSTING_ROLES)
    org = db.get(Organization, ctx.organization_id)
    assert org is not None
    try:
        msg = export_invoice(db, organization_id=ctx.organization_id, user_id=ctx.user.id, document_id=document_id,
                             supplier_name=org.name, supplier_idno=org.idno)  # fmt: skip
    except EfacturaError as exc:
        raise _fail(db, exc) from None
    db.commit()
    return msg


@router.get("/messages/{message_id}/xml")
def message_xml(message_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    msg = _message(db, ctx, message_id)
    return Response(msg.payload_xml or "", media_type="application/xml")


@router.put("/messages/{message_id}/status", response_model=MessageOut)
def set_status(message_id: uuid.UUID, body: StatusIn, ctx: OrgContext = Depends(get_org_context),
               db: Session = Depends(get_db)) -> EfacturaMessage:  # fmt: skip
    """Statutul trimiterii (sent → signed → accepted / rejected), până la adaptorul SFS automat."""
    ctx.require(POSTING_ROLES)
    msg = _message(db, ctx, message_id)
    if msg.direction != "sent":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Statutul se schimbă doar pentru mesajele trimise")
    if body.status not in STATUSES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Statut necunoscut; valori: {', '.join(STATUSES)}")
    current = msg.status or "draft"
    if body.status not in TRANSITIONS.get(current, set()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Din „{current}” nu se poate trece la „{body.status}”")
    msg.status, msg.synced_at = body.status, datetime.now()
    db.commit()
    return msg


# ───────── facturi emise (vânzări): XML către SFS ─────────


class BatchIn(BaseModel):
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


def _export_sales(db: Session, ctx: OrgContext, document_id: uuid.UUID) -> list[EfacturaMessage]:
    """Factura emisă (un mesaj) sau documentul L2 de vânzare (un mesaj pe client)."""
    if is_l2_sale(db, ctx.organization_id, document_id):
        return export_l2_sale(db, organization_id=ctx.organization_id, user_id=ctx.user.id, document_id=document_id)
    org = db.get(Organization, ctx.organization_id)
    assert org is not None
    return [export_sales_invoice(db, organization_id=ctx.organization_id, user_id=ctx.user.id, document_id=document_id,
                                 supplier_name=org.name, supplier_idno=org.idno, supplier_vat=org.vat_code)]  # fmt: skip


@router.get("/sales/{document_id}/check")
def check_sales(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    problems = (l2_sale_problems if is_l2_sale(db, ctx.organization_id, document_id) else sales_invoice_problems)(
        db, ctx.organization_id, document_id)  # fmt: skip
    return {"ok": not problems, "problems": problems}


@router.post("/sales/{document_id}/export", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
def export_sales(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> EfacturaMessage:
    """XML e-Factura pentru o factură emisă / notă de stornare (se poate regenera cât timp e „draft”).
    La prestările multi-contrapartidă vezi `/sales/{id}/export-all` (un XML pe client); aici se întoarce primul."""
    ctx.require(POSTING_ROLES)
    try:
        msgs = _export_sales(db, ctx, document_id)
    except EfacturaError as exc:
        raise _fail(db, exc) from None
    db.commit()
    return msgs[0]


@router.post("/sales/{document_id}/export-all", response_model=list[MessageOut], status_code=status.HTTP_201_CREATED)
def export_sales_all(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[EfacturaMessage]:
    """Toate mesajele documentului (un XML pe client la prestări către mai multe contrapartide)."""
    ctx.require(POSTING_ROLES)
    try:
        msgs = _export_sales(db, ctx, document_id)
    except EfacturaError as exc:
        raise _fail(db, exc) from None
    db.commit()
    return msgs


@router.post("/sales/export-batch")
def export_sales_batch(body: BatchIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """ZIP cu XML-urile facturilor emise alese; dacă una nu e gata, nu se exportă nimic (se întoarce lista de probleme)."""
    ctx.require(POSTING_ROLES)
    msgs: list[EfacturaMessage] = []
    errors: dict[str, str] = {}
    for did in body.document_ids:
        try:
            msgs.extend(_export_sales(db, ctx, did))
        except EfacturaError as exc:
            errors[str(did)] = str(exc)
    if errors:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "; ".join(f"{k}: {v}" for k, v in errors.items()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for m in msgs:
            z.writestr(f"{m.efactura_id}.xml", m.payload_xml or "")
    db.commit()
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="e-factura.zip"'})  # fmt: skip


@router.get("/outbox")
def outbox(status_filter: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    """Registrul e-Facturilor emise (trimise) cu numărul, clientul și statutul."""
    from app.catalogs.models import Counterparty
    from app.documents.models import Document

    q = (select(EfacturaMessage, Document, Counterparty)
         .join(Document, Document.id == EfacturaMessage.document_id)
         .outerjoin(Counterparty, Counterparty.id == func.coalesce(EfacturaMessage.counterparty_id, Document.counterparty_id))
         .where(EfacturaMessage.organization_id == ctx.organization_id, EfacturaMessage.direction == "sent"))  # fmt: skip
    if status_filter:
        q = q.where(EfacturaMessage.status == status_filter)
    rows = db.execute(q.order_by(Document.doc_date.desc()).limit(500)).all()
    return [{"id": m.id, "efactura_id": m.efactura_id, "status": m.status, "document_id": m.document_id,
             "doc_number": d.doc_number, "doc_date": d.doc_date, "total": d.total_amount,
             "counterparty": c.name if c else None, "synced_at": m.synced_at} for m, d, c in rows]  # fmt: skip


# ───────────── API SIA e-Factura (utilizatorul API, preluarea zilnică) ─────────────


class ApiSettingsIn(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str | None = Field(default=None, max_length=500)  # gol = rămâne parola salvată
    url: str = Field(default="https://efactura-api.sfs.md/Service.svc", pattern=r"^https://[^\s]+$")
    auto_sync: bool = True


class ApiSettingsOut(BaseModel):
    configured: bool
    username: str | None = None
    url: str | None = None
    auto_sync: bool | None = None
    last_sync_at: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    synced_until: str | None = None


class SyncIn(BaseModel):
    date_from: str | None = None
    date_to: str | None = None


def _api_out(s) -> ApiSettingsOut:
    if s is None:
        return ApiSettingsOut(configured=False)
    return ApiSettingsOut(configured=True, username=s.username, url=s.url, auto_sync=s.auto_sync,
                          last_sync_at=s.last_sync_at, last_status=s.last_status, last_error=s.last_error,
                          synced_until=s.synced_until.isoformat() if s.synced_until else None)  # fmt: skip


@router.get("/api-settings", response_model=ApiSettingsOut)
def get_api_settings(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    from app.efactura.models import EfacturaApiSettings

    return _api_out(db.get(EfacturaApiSettings, ctx.organization_id))


@router.put("/api-settings", response_model=ApiSettingsOut)
def put_api_settings(body: ApiSettingsIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    from app.audit.service import write_audit
    from app.auth.deps import ADMIN_ROLES
    from app.core.crypto import encrypt
    from app.efactura.models import EfacturaApiSettings

    ctx.require(ADMIN_ROLES)
    s = db.get(EfacturaApiSettings, ctx.organization_id)
    if s is None:
        if not body.password:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Introduceți parola utilizatorului API")
        s = EfacturaApiSettings(organization_id=ctx.organization_id, username=body.username,
                                password_enc=encrypt(body.password), url=body.url, auto_sync=body.auto_sync)  # fmt: skip
        db.add(s)
    else:
        if s.username != body.username:
            s.synced_until = None  # alt utilizator API (altă firmă): preluarea începe din nou
        s.username, s.url, s.auto_sync = body.username, body.url, body.auto_sync
        if body.password:
            s.password_enc = encrypt(body.password)
    db.flush()
    write_audit(db, action="update", entity="efactura_api_settings", entity_id=ctx.organization_id,
                organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"username": body.username, "url": body.url, "auto_sync": body.auto_sync})  # fmt: skip
    db.commit()
    return _api_out(s)


@router.post("/api-sync")
def api_sync(body: SyncIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Preia acum facturile primite (implicit de la ultima preluare); conturile — după regula furnizorului."""
    from datetime import date as _date

    from app.efactura.api import EfacturaApiError
    from app.efactura.models import EfacturaApiSettings
    from app.efactura.sync import client_for, run_for, sync_received

    ctx.require(POSTING_ROLES)
    s = db.get(EfacturaApiSettings, ctx.organization_id)
    if s is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Configurați întâi utilizatorul API e-Factura")
    try:
        if body.date_from:
            res = sync_received(db, ctx.organization_id, client_for(s), _date.fromisoformat(body.date_from),
                                _date.fromisoformat(body.date_to) if body.date_to else _date.today(), ctx.user.id)  # fmt: skip
        else:
            res = run_for(db, s)
    except EfacturaApiError as exc:
        db.commit()  # starea erorii rămâne vizibilă
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Datele trebuie să fie AAAA-LL-ZZ") from None
    db.commit()
    return {"found": res.found, "imported": res.imported, "skipped": res.skipped, "errors": res.errors}


# ───────────── facturile primite din e-Factura: de verificat și de înregistrat ─────────────


class ReceivedOut(BaseModel):
    message_id: uuid.UUID
    efactura_id: str
    document_id: uuid.UUID | None
    doc_number: str | None
    doc_date: date | None
    supplier: str | None
    supplier_idno: str | None
    total: Decimal | None
    is_posted: bool
    lines: int
    lines_without_account: int
    synced_at: datetime | None


@router.get("/received", response_model=list[ReceivedOut])
def received(only_open: bool = False, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Facturile venite din e-Factura cu furnizorul, suma și dacă sunt înregistrate; câte rânduri n-au încă cont."""
    from app.catalogs.models import Counterparty
    from app.documents.models import Document, Invoice, InvoiceLine

    q = (select(EfacturaMessage, Document, Counterparty).outerjoin(Document, Document.id == EfacturaMessage.document_id)
         .outerjoin(Counterparty, Counterparty.id == Document.counterparty_id)
         .where(EfacturaMessage.organization_id == ctx.organization_id, EfacturaMessage.direction == "received")
         .order_by(Document.doc_date.desc().nulls_last(), EfacturaMessage.efactura_id).limit(500))  # fmt: skip
    if only_open:
        q = q.where(Document.is_posted.is_not(True))
    rows = db.execute(q).all()
    ids = [d.id for _, d, _ in rows if d is not None]
    counts: dict[uuid.UUID, tuple[int, int]] = {}
    if ids:
        for doc_id, n, missing in db.execute(
            select(Invoice.document_id, func.count(InvoiceLine.id),
                   func.count(InvoiceLine.id).filter(InvoiceLine.account_id.is_(None)))
            .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id).where(Invoice.document_id.in_(ids)).group_by(Invoice.document_id)
        ).all():  # fmt: skip
            counts[doc_id] = (n, missing)
    out = []
    for m, d, cp in rows:
        n, missing = counts.get(d.id, (0, 0)) if d is not None else (0, 0)
        out.append(ReceivedOut(message_id=m.id, efactura_id=m.efactura_id, document_id=d.id if d else None,
                               doc_number=d.doc_number if d else None, doc_date=d.doc_date if d else None,
                               supplier=cp.name if cp else None, supplier_idno=cp.idno if cp else None,
                               total=d.total_amount if d else None, is_posted=bool(d and d.is_posted), lines=n,
                               lines_without_account=missing, synced_at=m.synced_at))  # fmt: skip
    return out


class PostReceivedIn(BaseModel):
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class PostReceivedOut(BaseModel):
    posted: int
    errors: dict[str, str]


@router.post("/received/post", response_model=PostReceivedOut)
def post_received(body: PostReceivedIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Înregistrează dintr-o dată facturile primite bifate; cea cu problemă (ex. rând fără cont) rămâne, cu motivul."""
    from app.documents.models import Document
    from app.documents.posting import post_invoice
    from app.posting.engine import PostingError

    ctx.require(POSTING_ROLES)
    allowed = set(db.scalars(select(EfacturaMessage.document_id).where(
        EfacturaMessage.organization_id == ctx.organization_id, EfacturaMessage.direction == "received",
        EfacturaMessage.document_id.in_(body.document_ids))))  # fmt: skip
    posted, errors = 0, {}
    for doc_id in body.document_ids:
        doc = db.get(Document, doc_id) if doc_id in allowed else None
        label = f"{doc.doc_number}" if doc else str(doc_id)
        if doc is None:
            errors[label] = "nu e o factură primită din e-Factura a organizației"
            continue
        if doc.is_posted:
            continue
        sp = db.begin_nested()
        try:
            post_invoice(db, ctx.organization_id, doc_id, ctx.user.id)
            sp.commit()
            posted += 1
        except PostingError as exc:
            sp.rollback()
            errors[label] = str(exc)
    db.commit()
    return PostReceivedOut(posted=posted, errors=errors)


# ───────────── facturile din portal: listă pe perioadă, previzualizare, preluarea celor alese ─────────────


class RemoteIn(BaseModel):
    role: str = Field(pattern=r"^(buyer|supplier)$")  # buyer = facturi primite, supplier = facturi emise
    date_from: date
    date_to: date


class RemoteChoice(BaseModel):
    group: str | None = Field(default=None, pattern=r"^(lines|vat|kind)$")
    kinds: dict[str, str] = Field(default_factory=dict)  # indicele rândului → felul ales


class RemoteImportIn(RemoteIn):
    items: list[str] = Field(min_length=1, max_length=200)  # „seria|număr”
    group: str = Field(default="lines", pattern=r"^(lines|vat|kind)$")  # gruparea pentru toate facturile
    choices: dict[str, RemoteChoice] = Field(default_factory=dict)  # „seria|număr” → gruparea și felurile alese


class RemoteActionIn(BaseModel):
    action: Literal["accept", "reject", "cancel"]
    items: list[str] = Field(min_length=1, max_length=50)  # „seria|număr”
    comment: str | None = Field(default=None, max_length=500)


def _remote_client(db: Session, ctx: OrgContext):
    from app.efactura.models import EfacturaApiSettings
    from app.efactura.sync import client_for

    s = db.get(EfacturaApiSettings, ctx.organization_id)
    if s is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Conectați întâi e-Factura: utilizatorul API și parola")
    return client_for(s)


@router.post("/remote")
def remote_list(body: RemoteIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Facturile din e-Factura pe perioada aleasă, cu datele citite din XML și semnul „deja în program”."""
    from app.efactura.api import ROLE_BUYER, ROLE_SUPPLIER, EfacturaApiError
    from app.efactura.remote import INVOICE_STATUS, describe, fetch

    if body.date_to < body.date_from or (body.date_to - body.date_from).days > 400:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți o perioadă de cel mult un an")
    role = ROLE_BUYER if body.role == "buyer" else ROLE_SUPPLIER
    client = _remote_client(db, ctx)
    try:
        items, truncated = fetch(client, role, body.date_from, body.date_to)
    except EfacturaApiError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    org = db.get(Organization, ctx.organization_id)
    rows = describe(db, ctx.organization_id, org.idno, role, items)
    if role == ROLE_BUYER:  # felul rândurilor ca la scanare: lista arată ce trebuie verificat
        from app.ai.intake import plan_view, rows_to_fields

        for r in rows:
            if r["rows"] and not r["imported"] and not r["error"]:
                try:
                    pv = plan_view(db, ctx.organization_id, rows_to_fields(r["rows"]), None,
                                   date.fromisoformat(r["date"]) if r["date"] else None)  # fmt: skip
                    r["plan"], r["unsure"] = pv["lines"], sum(1 for x in pv["lines"] if x["confidence"] != "high")
                except (ValueError, ArithmeticError):
                    pass
    ids = sorted({r["other_company"] for r in rows if r["other_company"]})
    warning = None
    if ids:
        warning = (f"Facturile sunt ale firmei cu IDNO {', '.join(ids)}, iar baza deschisă („{org.name}”) are IDNO "
                   f"{org.idno or '—'}. Ele nu se pot prelua aici: deschideți baza acelei firme (sau creați-o) și conectați "
                   "e-Factura acolo.")  # fmt: skip
    # lista goală: răspunsul brut al căutării (fără parolă), ca să se vadă ce a întors e-Factura
    attempts = [{**a, "status_label": INVOICE_STATUS.get(a["status"], str(a["status"])) + ("" if a["dated"] else " (fără dată)")}
                for a in getattr(client, "attempts", [])]  # fmt: skip
    diag = getattr(client, "search_diag", None) if not rows else None
    if rows and all(r.get("error") for r in rows):  # găsite, dar fără conținut: răspunsul cererii XML
        diag = getattr(client, "last", None)
    if diag is not None:
        diag = {**diag, "attempts": attempts}
    incomplete = None
    if getattr(client, "incomplete", False):
        bad = ", ".join(a["status_label"] for a in attempts if a["error"])
        incomplete = f"Lista poate fi incompletă: e-Factura a dat eroare la căutarea facturilor cu statutul {bad}. Încercați din nou peste câteva minute."
    return {"rows": rows, "warning": warning, "org_idno": org.idno, "org_name": org.name, "truncated": truncated,
            "other_idno": ids[0] if ids else None, "diagnostic": diag, "incomplete": incomplete}  # fmt: skip


@router.post("/remote/import")
def remote_import(body: RemoteImportIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Preia facturile alese: primite → facturi primite (conturile după regula furnizorului); emise → facturi de vânzare."""
    from app.efactura.api import ROLE_BUYER, EfacturaApiError
    from app.efactura import sfs
    from app.efactura.remote import Fetched, describe, other_company

    ctx.require(POSTING_ROLES)
    pairs = [tuple(x.split("|", 1)) for x in body.items if "|" in x]
    client = _remote_client(db, ctx)
    out = {"imported": 0, "skipped": 0, "errors": []}
    org = db.get(Organization, ctx.organization_id)
    role = ROLE_BUYER if body.role == "buyer" else 1
    try:
        got = []
        for i in range(0, len(pairs), 20):
            got += client.xml_by_seria_number(pairs[i:i + 20])
    except EfacturaApiError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    for rem in got:
        full = f"{rem.seria}{rem.number}"
        if not rem.xml:
            out["errors"].append(f"{full}: {rem.message or 'fără XML'}")
            continue
        try:
            parsed = sfs.parse(rem.xml, rem.seria, rem.number)[0]
        except sfs.SfsFormatError as exc:
            out["errors"].append(f"{full}: {exc}")
            continue
        f = Fetched(rem, parsed)
        if rem.status in (2, 5):
            out["errors"].append(f"{full}: factura e {'refuzată de cumpărător' if rem.status == 2 else 'anulată de furnizor'}")
            continue
        if other_company(org.idno, role, parsed):
            out["errors"].append(f"{full}: e a firmei cu IDNO {other_company(org.idno, role, parsed)}, nu a celei deschise")
            continue
        if describe(db, ctx.organization_id, org.idno, role, [f])[0]["imported"]:
            out["skipped"] += 1
            continue
        sp = db.begin_nested()
        try:
            if body.role == "buyer":
                ch = body.choices.get(f"{rem.seria}|{rem.number}")
                import_invoice(db, organization_id=ctx.organization_id, user_id=ctx.user.id, text=rem.xml, seria=rem.seria,
                               number=rem.number, group=(ch.group if ch and ch.group else body.group),
                               kinds=ch.kinds if ch else None)  # fmt: skip
            else:
                from app.efactura.remote import import_issued

                import_issued(db, ctx, f)
            sp.commit()
            out["imported"] += 1
        except (EfacturaError, HTTPException, ValueError) as exc:
            sp.rollback()
            msg = getattr(exc, "detail", None) or str(exc)
            if "deja" in str(msg):
                out["skipped"] += 1
            else:
                out["errors"].append(f"{full}: {msg}")
    db.commit()
    return out


@router.post("/remote/action")
def remote_action(body: RemoteActionIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Acceptă / refuză (cumpărător) sau anulează (furnizor) facturi în e-Factura. Doar la cererea explicită a
    utilizatorului; refuzul și anularea cer motivul. Semnarea se face în portal."""
    from app.audit.service import write_audit
    from app.efactura.api import EfacturaApiError

    ctx.require(POSTING_ROLES)
    comment = (body.comment or "").strip()
    if body.action != "accept" and not comment:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Scrieți motivul (se trimite în e-Factura)")
    pairs = [tuple(x.split("|", 1)) for x in body.items if "|" in x]
    client = _remote_client(db, ctx)
    try:
        if body.action == "accept":
            results = client.accept(pairs)
        elif body.action == "reject":
            results = client.reject(pairs, comment)
        else:
            results = client.cancel(pairs, comment)
    except EfacturaApiError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    write_audit(db, action=f"efactura_{body.action}", entity="efactura", entity_id=None, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"items": body.items, "comment": comment or None})  # fmt: skip
    db.commit()
    return {"results": results, "ok": sum(1 for r in results if r["ok"]) if results else len(pairs),
            "errors": [f"{r['seria']}{r['number']}: {r['message'] or 'eroare'}" for r in results if not r["ok"]]}
