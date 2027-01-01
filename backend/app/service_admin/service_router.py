"""SERVICE / administrare (1C 12.2, 12.5): ștergerea obiectelor marcate, duplicate, data interzicerii modificării,
copie de rezervă, verificarea integrității, sarcini de fundal, utilizatori activi, blocări, convoluția bazei."""

import hashlib
import secrets
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, USER_ADMIN_ROLES, OrgContext, get_org_context
from app.auth.models import OrganizationMember, User
from app.catalogs.models import Account, Counterparty, Department
from app.core.db import Base, get_db
from app.core.security import hash_password
from app.documents.models import Document
from app.grants.models import CostItem, Donor
from app.ffx.models import Funder
from app.payroll.models import Person
from app.posting.models import AccountingPeriod, AccountTurnover, EntryLine, EntryLineAnalytics
from app.service_admin import backup as bk
from app.service_admin.models import (
    ActiveSession,
    BackgroundJob,
    BaseBackup,
    DeletionMark,
    DirectoryItem,
    MemberBlock,
    ModificationBan,
    OrgLock,
    RoutineJob,
    YearClosing,
)
from app.stocks.models import StockItem
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/service", tags=["service"])

MARKABLE = {  # tabela → (model, câmp-etichetă)
    "counterparties": (Counterparty, "name"), "departments": (Department, "name"), "cost_items": (CostItem, "name"),
    "donors": (Donor, "name"), "funders": (Funder, "name"), "stock_items": (StockItem, "name"), "persons": (Person, "full_name"),
    "directory_items": (DirectoryItem, "name"),
}  # fmt: skip


def _refs_to(table_name: str):
    """Coloanele care pointează (FK simplu) spre tabela dată: [(tabel, coloană)]."""
    out = []
    for t in Base.metadata.tables.values():
        for fk in t.foreign_keys:
            if fk.column.table.name == table_name and fk.column.name == "id":
                out.append((t, fk.parent))
    return out


def _count_refs(db: Session, table_name: str, entity_id: uuid.UUID, skip: set[str] | None = None) -> list[tuple[str, int]]:
    found = []
    for t, col in _refs_to(table_name):
        if skip and t.name in skip:
            continue
        n = db.scalar(select(func.count()).select_from(t).where(col == entity_id))
        if n:
            found.append((t.name, n))
    # analitica înregistrărilor (ref_id nu e FK)
    subtypes = {"counterparties": "counterparty", "persons": "person", "stock_items": "item", "grants": "grant"}
    if table_name in subtypes:
        n = db.scalar(select(func.count()).select_from(EntryLineAnalytics).where(EntryLineAnalytics.ref_id == entity_id, EntryLineAnalytics.subconto_type == subtypes[table_name]))
        if n:
            found.append(("entry_line_analytics", n))
    return found


# ───────────── 12.2.1 ștergerea obiectelor marcate ─────────────


class MarkIn(BaseModel):
    entity_table: str
    entity_id: uuid.UUID


def _doc_label(d: Document) -> str:
    from app.l7.builders import DOC_TYPE_LABELS

    kind = DOC_TYPE_LABELS.get(d.type.value, "Document") if d.type and d.type.value != "other" else "Document"
    when = f" din {d.doc_date:%d.%m.%Y}" if d.doc_date else ""
    num = f"{d.total_amount:,.2f}".replace(",", " ").replace(".", ",") if d.total_amount else ""
    amount = f", {num} {d.currency or 'MDL'}" if num else ""
    return f"{kind} nr. {d.doc_number or '—'}{when}{amount}"


def _keeps_number(db: Session, doc_id) -> bool:
    """Factura de vânzare anulată rămâne în registru (numărul nu se refolosește): nu se șterge din lista marcatelor."""
    from app.sales.models import SalesInvoice

    return db.scalar(select(SalesInvoice.id).where(SalesInvoice.document_id == doc_id, SalesInvoice.status == "cancelled")) is not None


@router.get("/marked")
def list_marked(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    out = []
    for m in db.scalars(select(DeletionMark).where(DeletionMark.organization_id == ctx.organization_id).order_by(DeletionMark.marked_at)):
        refs = _count_refs(db, m.entity_table, m.entity_id, skip={"deletion_marks"})
        out.append({"id": str(m.id), "entity_table": m.entity_table, "entity_id": str(m.entity_id), "label": m.label, "marked_at": m.marked_at,
                    "references": [{"table": t, "count": n} for t, n in refs], "deletable": not refs})  # fmt: skip
    for d in db.scalars(select(Document).where(Document.organization_id == ctx.organization_id, Document.deletion_mark.is_(True))):
        if _keeps_number(db, d.id):
            continue
        refs = _foreign_refs(db, d.id)
        out.append({"id": f"doc:{d.id}", "entity_table": "documents", "entity_id": str(d.id), "label": _doc_label(d),
                    "marked_at": None, "references": [{"table": r, "count": 1} for r in refs],
                    "deletable": not d.is_posted and not refs})  # fmt: skip
    return out


@router.post("/marked", status_code=201)
def mark_object(body: MarkIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    if body.entity_table not in MARKABLE:
        raise HTTPException(422, "Obiectul nu poate fi marcat pentru ștergere")
    model, label_attr = MARKABLE[body.entity_table]
    obj = db.scalar(select(model).where(model.id == body.entity_id, model.organization_id == ctx.organization_id))
    if obj is None:
        raise HTTPException(404, "Obiectul nu a fost găsit")
    if db.scalar(select(DeletionMark.id).where(DeletionMark.organization_id == ctx.organization_id, DeletionMark.entity_table == body.entity_table, DeletionMark.entity_id == body.entity_id)):
        raise HTTPException(409, "Obiectul este deja marcat")
    m = DeletionMark(organization_id=ctx.organization_id, entity_table=body.entity_table, entity_id=body.entity_id, label=str(getattr(obj, label_attr)), marked_by=ctx.user.id)
    db.add(m)
    db.flush()
    write_audit(db, action="mark_deletion", entity=body.entity_table, entity_id=body.entity_id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"label": m.label})
    db.commit()
    return {"id": str(m.id)}


@router.delete("/marked/{mark_id}", status_code=204)
def unmark_object(mark_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    m = db.scalar(select(DeletionMark).where(DeletionMark.id == mark_id, DeletionMark.organization_id == ctx.organization_id))
    if m is None:
        raise HTTPException(404, "Marcajul nu a fost găsit")
    write_audit(db, action="unmark_deletion", entity=m.entity_table, entity_id=m.entity_id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.delete(m)
    db.commit()


# documentele neînregistrate se șterg împreună cu anexele lor (rânduri, antet specializat)
def _delete_document_tree(db: Session, doc_id: uuid.UUID) -> None:
    def rec(table_name: str, row_id):
        for t, col in _refs_to(table_name):
            if t.name in ("entry_lines", "audit_log"):
                continue
            ids = [r[0] for r in db.execute(select(t.c.id).where(col == row_id))] if "id" in t.c else []
            if ids:
                for i in ids:
                    rec(t.name, i)
            db.execute(delete(t).where(col == row_id))

    rec("documents", doc_id)
    db.execute(delete(Document).where(Document.id == doc_id))


# rânduri care, deși ating documentul, sunt lucruri de sine stătătoare: nu se șterg odată cu el
INDEPENDENT = {"fixed_assets": "un mijloc fix", "fixed_asset_events": "o operație cu mijloace fixe", "bank_transactions": "extrasul bancar"}
REF_NAMES = {
    "payment_orders": "o plată", "treasury_docs": "un document bănesc", "stock_docs": "un act de stoc", "dep_docs": "un act de depozit",
    "invoice_settlements": "achitarea facturii", "sales_settlements": "încasarea facturii", "sales_invoices": "o altă factură (stornare)",
    "l2_documents": "un document legat", "tasks": "o sarcină", "vat_invoices": "registrul TVA", "grant_tranches": "o tranșă de grant",
    "budget_versions": "un buget aprobat", "l5_pay_sheet_lines": "o borderou de plată", "period_adjustments": "o ajustare de perioadă",
    "ap_posting_rules": "o regulă de înregistrare",
}  # fmt: skip


def _foreign_refs(db: Session, doc_id: uuid.UUID) -> list[str]:
    """Ce alte documente sau fișe folosesc documentul (ori părțile lui): dacă există, ștergerea l-ar rupe de ele."""
    found: list[str] = []

    def rec(table_name: str, row_id) -> None:
        for t, col in _refs_to(table_name):
            if t.name in ("entry_lines", "audit_log", "deletion_marks"):
                continue
            cols = [c for c in ("id", "document_id") if c in t.c]
            rows = db.execute(select(*[t.c[c] for c in cols]).where(col == row_id)).all() if cols else []
            for r in rows:
                vals = dict(zip(cols, r, strict=True))
                own = "document_id" in vals and vals["document_id"] == doc_id
                direct_doc = col.references(Document.__table__.c.id)
                if t.name in INDEPENDENT or ("document_id" in vals and not own) or (direct_doc and not own):
                    found.append(INDEPENDENT.get(t.name) or REF_NAMES.get(t.name, "alt document"))
                elif "id" in vals:
                    rec(t.name, vals["id"])

    rec("documents", doc_id)
    return sorted(set(found))


def delete_marked(db: Session, ctx: OrgContext, only: set[str] | None = None) -> dict:
    deleted, blocked = 0, []
    for m in list(db.scalars(select(DeletionMark).where(DeletionMark.organization_id == ctx.organization_id))):
        if only is not None and str(m.id) not in only:
            continue
        refs = _count_refs(db, m.entity_table, m.entity_id, skip={"deletion_marks"})
        if refs:
            blocked.append({"label": m.label, "entity_table": m.entity_table, "references": [{"table": t, "count": n} for t, n in refs]})
            continue
        model = MARKABLE[m.entity_table][0]
        db.execute(delete(model).where(model.id == m.entity_id, model.organization_id == ctx.organization_id))
        write_audit(db, action="delete", entity=m.entity_table, entity_id=m.entity_id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values={"label": m.label})
        db.delete(m)
        deleted += 1
    for d in list(db.scalars(select(Document).where(Document.organization_id == ctx.organization_id, Document.deletion_mark.is_(True)))):
        if only is not None and f"doc:{d.id}" not in only:
            continue
        if _keeps_number(db, d.id):
            continue
        if d.is_posted:
            blocked.append({"label": _doc_label(d), "entity_table": "documents", "references": [{"table": "entry_lines", "count": 1}]})
            continue
        refs = _foreign_refs(db, d.id)
        if refs:
            blocked.append({"label": f"{_doc_label(d)} — e legat de: {', '.join(refs)}", "entity_table": "documents",
                            "references": [{"table": r, "count": 1} for r in refs]})  # fmt: skip
            continue
        _delete_document_tree(db, d.id)
        write_audit(db, action="delete", entity="documents", entity_id=d.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values={"doc_number": d.doc_number})
        deleted += 1
    return {"deleted": deleted, "blocked": blocked}


class DeleteMarkedIn(BaseModel):
    ids: list[str] | None = None  # None = toate


@router.post("/marked/delete")
def delete_marked_route(body: DeleteMarkedIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    res = delete_marked(db, ctx, set(body.ids) if body.ids is not None else None)
    db.commit()
    return res


# ───────────── 12.2.2 căutarea și ștergerea (comasarea) duplicatelor ─────────────

DUP_DIRS = {"counterparties": Counterparty, "stock_items": StockItem, "persons": Person, "departments": Department}


def _norm(s: str | None) -> str:
    import re

    return re.sub(r"[^0-9a-zăâîșşțţ]+", "", (s or "").lower().replace("srl", "").replace("sa", "") if False else (s or "").lower())


def find_duplicates(db: Session, org_id: uuid.UUID, directory: str) -> list[dict]:
    model = DUP_DIRS[directory]
    rows = list(db.scalars(select(model).where(model.organization_id == org_id)))
    groups: dict[str, list] = {}
    for r in rows:
        name = getattr(r, "full_name", None) or getattr(r, "name", "")
        keys = {"nume:" + _norm(name)}
        if directory == "counterparties" and r.idno:
            keys.add("idno:" + r.idno)
        if directory == "stock_items":
            keys = {"cod:" + _norm(r.code), "nume:" + _norm(name)}
        for k in keys:
            if k.split(":", 1)[1]:
                groups.setdefault(k, []).append(r)
    seen: set[frozenset] = set()
    out = []
    for key, items in groups.items():
        if len(items) < 2:
            continue
        ids = frozenset(i.id for i in items)
        if ids in seen:
            continue
        seen.add(ids)
        out.append({"key": key, "items": [{"id": str(i.id), "label": getattr(i, "full_name", None) or i.name, "idno": getattr(i, "idno", None),
                                            "references": sum(n for _, n in _count_refs(db, directory, i.id))} for i in items]})  # fmt: skip
    return out


@router.get("/duplicates")
def duplicates(directory: str, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(ADMIN_ROLES)
    if directory not in DUP_DIRS:
        raise HTTPException(422, "Director necunoscut")
    return find_duplicates(db, ctx.organization_id, directory)


class MergeIn(BaseModel):
    directory: str
    keep_id: uuid.UUID
    remove_ids: list[uuid.UUID] = Field(min_length=1)


@router.post("/duplicates/merge")
def merge_duplicates(body: MergeIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Înlocuiește referințele duplicatelor cu elementul păstrat și șterge duplicatele."""
    ctx.require(ADMIN_ROLES)
    if body.directory not in DUP_DIRS:
        raise HTTPException(422, "Director necunoscut")
    model = DUP_DIRS[body.directory]
    ids = {body.keep_id, *body.remove_ids}
    if body.keep_id in body.remove_ids:
        raise HTTPException(422, "Elementul păstrat nu poate fi și șters")
    found = {r.id for r in db.scalars(select(model).where(model.id.in_(ids), model.organization_id == ctx.organization_id))}
    if found != ids:
        raise HTTPException(404, "Elemente inexistente sau din altă organizație")
    subtypes = {"counterparties": "counterparty", "persons": "person", "stock_items": "item"}
    moved = 0
    try:
        with db.begin_nested():
            for rid in body.remove_ids:
                for t, col in _refs_to(body.directory):
                    if t.name in ("deletion_marks",):
                        continue
                    res = db.execute(update(t).where(col == rid).values({col.name: body.keep_id}))
                    moved += res.rowcount
                st = subtypes.get(body.directory)
                if st:
                    res = db.execute(update(EntryLineAnalytics).where(EntryLineAnalytics.ref_id == rid, EntryLineAnalytics.subconto_type == st).values(ref_id=body.keep_id))
                    moved += res.rowcount
                db.execute(delete(DeletionMark).where(DeletionMark.entity_id == rid))
                db.execute(delete(model).where(model.id == rid))
    except IntegrityError:
        raise HTTPException(409, "Comasarea ar crea conflicte de unicitate (ex. aceeași legătură de două ori): rezolvați manual") from None
    write_audit(db, action="merge", entity=body.directory, entity_id=body.keep_id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"removed": [str(i) for i in body.remove_ids], "references_moved": moved})  # fmt: skip
    db.commit()
    return {"removed": len(body.remove_ids), "references_moved": moved}


# ───────────── 12.2.4 data interzicerii modificării datelor ─────────────


def effective_ban(db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None) -> date | None:
    if user_id is not None:
        row = db.scalar(select(ModificationBan).where(ModificationBan.organization_id == org_id, ModificationBan.user_id == user_id))
        if row is not None:
            return row.ban_date
    row = db.scalar(select(ModificationBan).where(ModificationBan.organization_id == org_id, ModificationBan.user_id.is_(None)))
    return row.ban_date if row else None


class BanIn(BaseModel):
    ban_date: date | None = None
    note: str | None = None
    user_id: uuid.UUID | None = None


@router.get("/modification-ban")
def get_ban(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    rows = db.execute(select(ModificationBan, User.full_name).outerjoin(User, User.id == ModificationBan.user_id).where(ModificationBan.organization_id == ctx.organization_id)).all()
    return {
        "organization": next(({"ban_date": b.ban_date, "note": b.note} for b, _ in rows if b.user_id is None), {"ban_date": None, "note": None}),
        "users": [{"user_id": str(b.user_id), "user_name": n, "ban_date": b.ban_date, "note": b.note} for b, n in rows if b.user_id is not None],
        "effective_for_me": effective_ban(db, ctx.organization_id, ctx.user.id),
        "minimum_allowed": _convolution_floor(db, ctx.organization_id),
    }


def _convolution_floor(db: Session, org_id: uuid.UUID) -> date | None:
    return db.scalar(select(func.max(YearClosing.closed_up_to)).where(YearClosing.organization_id == org_id))


@router.put("/modification-ban")
def set_ban(body: BanIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    floor = _convolution_floor(db, ctx.organization_id)
    if body.user_id is None and floor and (body.ban_date is None or body.ban_date < floor):
        raise HTTPException(422, f"Datele până la {floor.strftime('%d.%m.%Y')} sunt convolute: data interzicerii nu poate fi mai mică")
    if body.user_id is not None and not db.scalar(select(OrganizationMember.id).where(OrganizationMember.organization_id == ctx.organization_id, OrganizationMember.user_id == body.user_id)):
        raise HTTPException(404, "Utilizatorul nu face parte din organizație")
    row = db.scalar(select(ModificationBan).where(ModificationBan.organization_id == ctx.organization_id,
                    ModificationBan.user_id.is_(None) if body.user_id is None else ModificationBan.user_id == body.user_id))  # fmt: skip
    old = {"ban_date": row.ban_date.isoformat() if row and row.ban_date else None}
    if row is None:
        row = ModificationBan(organization_id=ctx.organization_id, user_id=body.user_id)
        db.add(row)
    row.ban_date, row.note, row.set_by, row.set_at = body.ban_date, body.note, ctx.user.id, datetime.utcnow()
    db.flush()
    write_audit(db, action="set_modification_ban", entity="modification_bans", entity_id=row.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values=old, new_values={"ban_date": body.ban_date.isoformat() if body.ban_date else None, "user_id": str(body.user_id) if body.user_id else None})  # fmt: skip
    db.commit()
    return get_ban(ctx, db)


# ───────────── 12.2.5 copie de rezervă și restabilire ─────────────


def _create_backup(db: Session, ctx: OrgContext, kind: str) -> BaseBackup:
    org = db.get(Organization, ctx.organization_id)
    raw, meta = bk.export_org(db, org.id, {"id": str(org.id), "name": org.name, "idno": org.idno})
    row = BaseBackup(organization_id=org.id, kind=kind, filename=f"contahub-{org.idno}-{datetime.utcnow():%Y%m%d-%H%M%S}.chb.gz", content=raw, created_by=ctx.user.id, **{k: v for k, v in meta.items() if k != "unreadable"})
    db.add(row)
    db.flush()
    write_audit(db, action="backup", entity="base_backups", entity_id=row.id, organization_id=org.id, user_id=ctx.user.id,
                new_values={"kind": kind, "rows": meta["rows_count"], "sha256": meta["sha256"]})  # fmt: skip
    return row


def _backup_out(b: BaseBackup) -> dict:
    return {"id": str(b.id), "kind": b.kind, "filename": b.filename, "size_bytes": b.size_bytes, "sha256": b.sha256, "tables_count": b.tables_count, "rows_count": b.rows_count, "created_at": b.created_at}


@router.get("/backups")
def list_backups(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(USER_ADMIN_ROLES)
    q = select(BaseBackup).where(BaseBackup.organization_id == ctx.organization_id).order_by(BaseBackup.created_at.desc())
    return [_backup_out(b) for b in db.scalars(q)]


@router.post("/backups", status_code=201)
def create_backup(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(USER_ADMIN_ROLES)
    row = _create_backup(db, ctx, "manual")
    db.commit()
    return _backup_out(row)


def _own_backup(db: Session, ctx: OrgContext, backup_id: uuid.UUID) -> BaseBackup:
    b = db.scalar(select(BaseBackup).where(BaseBackup.id == backup_id, BaseBackup.organization_id == ctx.organization_id))
    if b is None:
        raise HTTPException(404, "Copia de rezervă nu a fost găsită")
    return b


@router.get("/backups/portable")
def download_portable(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Pachetul pentru altă instalare ContaHub: se deschide acolo în organizația cu același IDNO (Restabilire din fișier)."""
    ctx.require(USER_ADMIN_ROLES)
    org = db.get(Organization, ctx.organization_id)
    try:
        raw, meta = bk.export_org(db, org.id, {"id": str(org.id), "name": org.name, "idno": org.idno}, portable=True)
    except bk.BackupError as e:
        raise HTTPException(422, str(e)) from None
    write_audit(db, action="download_backup", entity="organizations", entity_id=org.id, organization_id=org.id, user_id=ctx.user.id,
                new_values={"portable": True, "rows": meta["rows_count"]})  # fmt: skip
    db.commit()
    name = f"contahub-{org.idno}-{datetime.utcnow():%Y%m%d-%H%M%S}-portabil.chb.gz"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if meta.get("unreadable"):  # câmpuri criptate cu o cheie veche: goale în pachet, de completat din nou
        headers["X-Unreadable"] = ",".join(f"{k}={v}" for k, v in meta["unreadable"].items())
    return Response(raw, media_type="application/gzip", headers=headers)


@router.get("/backups/{backup_id}/download")
def download_backup(backup_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    ctx.require(USER_ADMIN_ROLES)
    b = _own_backup(db, ctx, backup_id)
    write_audit(db, action="download_backup", entity="base_backups", entity_id=b.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return Response(b.content, media_type="application/gzip", headers={"Content-Disposition": f'attachment; filename="{b.filename}"'})


@router.delete("/backups/{backup_id}", status_code=204)
def delete_backup(backup_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(USER_ADMIN_ROLES)
    b = _own_backup(db, ctx, backup_id)
    write_audit(db, action="delete", entity="base_backups", entity_id=b.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values={"filename": b.filename})
    db.delete(b)
    db.commit()


def _do_restore(db: Session, ctx: OrgContext, raw: bytes, confirm: str, mode: str) -> dict:
    org = db.get(Organization, ctx.organization_id)
    if confirm.strip() != org.idno:
        raise HTTPException(422, "Pentru confirmare introduceți IDNO-ul organizației")
    try:
        doc = bk.read_package(raw)
        meta = doc.get("organization", {})
        if str(meta.get("id")) != str(org.id) and not (doc.get("portable") and meta.get("idno") == org.idno):
            raise bk.BackupError("Copia aparține altei organizații")
        safety = _create_backup(db, ctx, "pre_restore") if mode == "replace" else None
        with db.begin_nested():
            stats = bk.restore_org(db, org.id, doc, mode, fallback_user=ctx.user.id)
    except bk.BackupError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(422, f"Restabilirea a eșuat (integritate): {str(e.orig)[:200]}") from None
    write_audit(db, action="restore" if mode == "replace" else "import_merge", entity="organizations", entity_id=org.id, organization_id=org.id, user_id=ctx.user.id, new_values=stats)
    db.commit()
    return {**stats, "safety_backup_id": str(safety.id) if safety else None}


@router.post("/backups/{backup_id}/restore")
def restore_backup(backup_id: uuid.UUID, confirm: str = Form(...), ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(USER_ADMIN_ROLES)
    b = _own_backup(db, ctx, backup_id)
    return _do_restore(db, ctx, b.content, confirm, "replace")


@router.post("/backups/restore-upload")
async def restore_upload(file: UploadFile = File(...), confirm: str = Form(...), mode: str = Form("replace"),
                         ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Import bază din fișier: `replace` înlocuiește datele organizației, `merge` adaugă doar ce lipsește."""
    ctx.require(USER_ADMIN_ROLES)
    if mode not in ("replace", "merge"):
        raise HTTPException(422, "Mod necunoscut")
    raw = await file.read()
    if len(raw) > 200 * 1024 * 1024:
        raise HTTPException(413, "Fișier prea mare")
    return _do_restore(db, ctx, raw, confirm, mode)


# ───────────── 12.2.6 verificarea integrității (și 12.2.12 totaluri) ─────────────


def recompute_totals(db: Session, org_id: uuid.UUID) -> int:
    """Reconstruiește tabelul de totaluri (rulajele lunare) din înregistrări."""
    db.execute(delete(AccountTurnover).where(AccountTurnover.organization_id == org_id))
    db.execute(text("""
        INSERT INTO account_turnovers (organization_id, account_id, period, grant_id, currency, debit, credit, debit_currency, credit_currency)
        SELECT organization_id, account_id, period, grant_id, currency, sum(d), sum(k), sum(dc), sum(kc) FROM (
          SELECT organization_id, debit_account_id AS account_id, date_trunc('month', entry_date)::date AS period, grant_id,
                 coalesce(currency,'MDL') AS currency, amount AS d, 0::numeric AS k, coalesce(currency_amount,0) AS dc, 0::numeric AS kc
          FROM entry_lines WHERE organization_id = :o
          UNION ALL
          SELECT organization_id, credit_account_id, date_trunc('month', entry_date)::date, grant_id,
                 coalesce(currency,'MDL'), 0, amount, 0, coalesce(currency_amount,0)
          FROM entry_lines WHERE organization_id = :o
        ) x GROUP BY organization_id, account_id, period, grant_id, currency
    """), {"o": org_id})
    return db.scalar(select(func.count()).select_from(AccountTurnover).where(AccountTurnover.organization_id == org_id))


def integrity_checks(db: Session, org_id: uuid.UUID) -> list[dict]:
    q = lambda sql, **p: db.execute(text(sql), {"o": org_id, **p}).all()  # noqa: E731
    checks = []

    def add(code, title, rows, fixable=False):
        checks.append({"code": code, "title": title, "ok": not rows, "count": len(rows), "samples": [str(r[0]) for r in rows[:5]], "fixable": fixable})

    drift = q("""
        WITH l AS (
          SELECT account_id, period, grant_id, currency, sum(d) d, sum(k) k FROM (
            SELECT debit_account_id account_id, date_trunc('month', entry_date)::date period, grant_id, coalesce(currency,'MDL') currency, amount d, 0 k FROM entry_lines WHERE organization_id=:o
            UNION ALL SELECT credit_account_id, date_trunc('month', entry_date)::date, grant_id, coalesce(currency,'MDL'), 0, amount FROM entry_lines WHERE organization_id=:o) z
          GROUP BY 1,2,3,4),
        t AS (SELECT account_id, period, grant_id, currency, debit d, credit k FROM account_turnovers WHERE organization_id=:o)
        SELECT coalesce(l.account_id, t.account_id)::text || ' ' || coalesce(l.period, t.period)::text FROM l FULL JOIN t
          ON l.account_id=t.account_id AND l.period=t.period AND l.grant_id IS NOT DISTINCT FROM t.grant_id AND l.currency=t.currency
        WHERE coalesce(l.d,0)<>coalesce(t.d,0) OR coalesce(l.k,0)<>coalesce(t.k,0)""")
    add("turnover_drift", "Totalurile (rulajele lunare) coincid cu înregistrările", drift, True)
    add("foreign_account", "Înregistrările folosesc doar conturi ale organizației", q("""
        SELECT e.id FROM entry_lines e WHERE e.organization_id=:o AND (
          NOT EXISTS (SELECT 1 FROM accounts a WHERE a.id=e.debit_account_id AND a.organization_id=:o) OR
          NOT EXISTS (SELECT 1 FROM accounts a WHERE a.id=e.credit_account_id AND a.organization_id=:o))"""))
    add("group_account", "Nicio înregistrare pe conturi sintetice (grupă)", q("""
        SELECT e.id FROM entry_lines e JOIN accounts a ON a.id IN (e.debit_account_id, e.credit_account_id) WHERE e.organization_id=:o AND a.is_group"""))
    add("posted_without_lines", "Documentele înregistrate au înregistrări", q("""
        SELECT d.id FROM documents d WHERE d.organization_id=:o AND d.is_posted AND (d.doc_date IS NULL OR d.doc_date > coalesce((SELECT max(closed_up_to) FROM year_closings y WHERE y.organization_id=:o), date '0001-01-01')) AND NOT EXISTS (SELECT 1 FROM entry_lines e WHERE e.document_id=d.id AND e.organization_id=:o)"""))
    add("lines_unposted", "Înregistrările aparțin doar documentelor înregistrate", q("""
        SELECT e.id FROM entry_lines e JOIN documents d ON d.id=e.document_id WHERE e.organization_id=:o AND NOT coalesce(d.is_posted,false)"""))
    add("nonpositive_amount", "Sume pozitive în înregistrări", q("SELECT id FROM entry_lines WHERE organization_id=:o AND amount <= 0"))
    add("same_account", "Debit ≠ credit în fiecare înregistrare", q("SELECT id FROM entry_lines WHERE organization_id=:o AND debit_account_id=credit_account_id"))
    add("orphan_analytics", "Analitica înregistrărilor are obiecte existente (contrapartide)", q("""
        SELECT a.ref_id FROM entry_line_analytics a JOIN entry_lines e ON e.id=a.entry_line_id AND e.entry_date=a.entry_date
        WHERE e.organization_id=:o AND a.subconto_type='counterparty' AND NOT EXISTS (SELECT 1 FROM counterparties c WHERE c.id=a.ref_id AND c.organization_id=:o)"""))
    tot = db.execute(text("SELECT coalesce(sum(debit),0), coalesce(sum(credit),0) FROM account_turnovers WHERE organization_id=:o"), {"o": org_id}).one()
    add("trial_balance", "Totalul debit = totalul credit în balanță", [] if tot[0] == tot[1] else [(f"{tot[0]} ≠ {tot[1]}",)])
    add("duplicate_idno", "Contrapartide fără IDNO duplicat", q("SELECT idno FROM counterparties WHERE organization_id=:o AND idno IS NOT NULL GROUP BY idno HAVING count(*)>1"))
    return checks


@router.get("/integrity")
def integrity(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    checks = integrity_checks(db, ctx.organization_id)
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "checked_at": datetime.utcnow()}


@router.post("/integrity/fix")
def integrity_fix(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Corectează ce se poate corecta automat: reconstruiește totalurile din înregistrări."""
    ctx.require(ADMIN_ROLES)
    n = recompute_totals(db, ctx.organization_id)
    write_audit(db, action="rebuild_totals", entity="account_turnovers", organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"rows": n})
    db.commit()
    return {"turnover_rows": n, "checks": integrity_checks(db, ctx.organization_id)}


# ───────────── 12.2.7 sarcini de fundal și de reglementare ─────────────

JOB_KINDS = {
    "integrity_check": "Verificarea integrității",
    "rebuild_totals": "Reconstruirea totalurilor",
    "backup": "Copie de rezervă",
    "delete_marked": "Ștergerea obiectelor marcate",
    "find_duplicates": "Căutarea duplicatelor",
    "cleanup_sessions": "Curățarea sesiunilor vechi",
}
ROUTINE = {  # sarcini de reglementare (programate): cod → (denumire, interval implicit în minute)
    "integrity_check": ("Verificarea periodică a integrității", 10080),
    "cleanup_sessions": ("Curățarea sesiunilor vechi", 1440),
    "backup": ("Copie de rezervă automată", 10080),
}


def _run_job_body(db: Session, ctx: OrgContext, kind: str, params: dict) -> dict:
    if kind == "integrity_check":
        checks = integrity_checks(db, ctx.organization_id)
        return {"ok": all(c["ok"] for c in checks), "failed": [c["code"] for c in checks if not c["ok"]]}
    if kind == "rebuild_totals":
        return {"turnover_rows": recompute_totals(db, ctx.organization_id)}
    if kind == "backup":
        b = _create_backup(db, ctx, "manual")
        return {"backup_id": str(b.id), "rows": b.rows_count}
    if kind == "delete_marked":
        return delete_marked(db, ctx)
    if kind == "find_duplicates":
        return {d: len(find_duplicates(db, ctx.organization_id, d)) for d in DUP_DIRS}
    if kind == "cleanup_sessions":
        res = db.execute(delete(ActiveSession).where(ActiveSession.organization_id == ctx.organization_id, ActiveSession.last_seen_at < datetime.utcnow() - timedelta(days=30)))
        return {"removed": res.rowcount}
    raise HTTPException(422, "Sarcină necunoscută")


def run_job(db: Session, ctx: OrgContext, kind: str, params: dict | None = None) -> BackgroundJob:
    if kind not in JOB_KINDS:
        raise HTTPException(422, "Sarcină necunoscută")
    job = BackgroundJob(organization_id=ctx.organization_id, kind=kind, title=JOB_KINDS[kind], params=params or {}, status="running", started_by=ctx.user.id, started_at=datetime.utcnow())
    db.add(job)
    db.flush()
    try:
        with db.begin_nested():
            job.result = _run_job_body(db, ctx, kind, params or {})
        job.status = "done"
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 — sarcina eșuată rămâne în jurnal
        job.status, job.error = "failed", str(e)[:500]
    job.finished_at = datetime.utcnow()
    return job


def _job_out(j: BackgroundJob) -> dict:
    return {"id": str(j.id), "kind": j.kind, "title": j.title, "status": j.status, "result": j.result, "error": j.error, "created_at": j.created_at, "finished_at": j.finished_at}


class JobIn(BaseModel):
    kind: str
    params: dict | None = None


@router.get("/jobs")
def list_jobs(limit: int = 50, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(ADMIN_ROLES)
    q = select(BackgroundJob).where(BackgroundJob.organization_id == ctx.organization_id).order_by(BackgroundJob.created_at.desc()).limit(min(limit, 200))
    return [_job_out(j) for j in db.scalars(q)]


@router.post("/jobs", status_code=201)
def start_job(body: JobIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES if body.kind != "backup" else USER_ADMIN_ROLES)
    job = run_job(db, ctx, body.kind, body.params)
    write_audit(db, action="run_job", entity="background_jobs", entity_id=job.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"kind": body.kind, "status": job.status})
    db.commit()
    return _job_out(job)


class RoutineIn(BaseModel):
    enabled: bool
    interval_minutes: int = Field(ge=5, le=525600)


@router.get("/routine-jobs")
def routine_jobs(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(ADMIN_ROLES)
    rows = {r.code: r for r in db.scalars(select(RoutineJob).where(RoutineJob.organization_id == ctx.organization_id))}
    return [{"code": c, "title": t, "enabled": bool(rows[c].enabled) if c in rows else False, "interval_minutes": rows[c].interval_minutes if c in rows else i,
             "last_run_at": rows[c].last_run_at if c in rows else None, "last_status": rows[c].last_status if c in rows else None} for c, (t, i) in ROUTINE.items()]  # fmt: skip


@router.put("/routine-jobs/{code}")
def set_routine(code: str, body: RoutineIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    if code not in ROUTINE:
        raise HTTPException(404, "Sarcină necunoscută")
    row = db.scalar(select(RoutineJob).where(RoutineJob.organization_id == ctx.organization_id, RoutineJob.code == code))
    if row is None:
        row = RoutineJob(organization_id=ctx.organization_id, code=code)
        db.add(row)
    row.enabled, row.interval_minutes = body.enabled, body.interval_minutes
    write_audit(db, action="update", entity="routine_jobs", organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"code": code, **body.model_dump()})
    db.commit()
    return {"code": code, **body.model_dump()}


def run_due_routines(db: Session, ctx: OrgContext, now: datetime | None = None) -> list[str]:
    """Apelat periodic (worker / cron): rulează sarcinile de reglementare scadente ale organizației."""
    now = now or datetime.utcnow()
    ran = []
    for r in db.scalars(select(RoutineJob).where(RoutineJob.organization_id == ctx.organization_id, RoutineJob.enabled.is_(True))):
        if r.last_run_at and r.last_run_at + timedelta(minutes=r.interval_minutes) > now:
            continue
        job = run_job(db, ctx, r.code, {"routine": True})
        r.last_run_at, r.last_status, r.last_message = now, job.status, (job.error or None)
        ran.append(r.code)
    return ran


# ───────────── 12.2.9 / 12.2.10 utilizatori activi, blocări ─────────────

ACTIVE_WINDOW = timedelta(minutes=5)


class HeartbeatIn(BaseModel):
    session_key: str = Field(min_length=8, max_length=64)
    screen: str | None = Field(default=None, max_length=120)


@router.post("/heartbeat")
def heartbeat(body: HeartbeatIn, request: Request, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    from sqlalchemy.exc import IntegrityError

    def find():
        return db.scalar(select(ActiveSession).where(ActiveSession.organization_id == ctx.organization_id, ActiveSession.user_id == ctx.user.id, ActiveSession.session_key == body.session_key))

    s = find()
    now = datetime.utcnow()
    if s is None:
        s = ActiveSession(organization_id=ctx.organization_id, user_id=ctx.user.id, session_key=body.session_key, started_at=now,
                          ip_address=request.client.host if request.client else None, user_agent=(request.headers.get("user-agent") or "")[:200])  # fmt: skip
        try:  # două semnale simultane din aceeași filă: al doilea găsește sesiunea creată de primul
            with db.begin_nested():
                db.add(s)
                db.flush()
            write_audit(db, action="session_start", entity="sessions", organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"ip": s.ip_address})
        except IntegrityError:
            s = find()
    if s.ended_at is not None:
        db.commit()
        return {"terminated": True}
    s.last_seen_at, s.current_screen = now, body.screen
    db.commit()
    return {"terminated": False}


@router.get("/active-users")
def active_users(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(ADMIN_ROLES)
    since = datetime.utcnow() - ACTIVE_WINDOW
    rows = db.execute(select(ActiveSession, User.full_name, User.email).join(User, User.id == ActiveSession.user_id).where(
        ActiveSession.organization_id == ctx.organization_id, ActiveSession.ended_at.is_(None), ActiveSession.last_seen_at >= since).order_by(ActiveSession.started_at)).all()  # fmt: skip
    return [{"id": str(s.id), "user_id": str(s.user_id), "user_name": n, "email": e, "started_at": s.started_at, "last_seen_at": s.last_seen_at, "ip_address": s.ip_address,
             "screen": s.current_screen, "is_me": s.user_id == ctx.user.id} for s, n, e in rows]  # fmt: skip


@router.post("/active-users/{session_id}/terminate", status_code=204)
def terminate_session(session_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(USER_ADMIN_ROLES)
    s = db.scalar(select(ActiveSession).where(ActiveSession.id == session_id, ActiveSession.organization_id == ctx.organization_id))
    if s is None:
        raise HTTPException(404, "Sesiunea nu a fost găsită")
    s.ended_at = datetime.utcnow()
    write_audit(db, action="session_terminate", entity="sessions", entity_id=s.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"target_user": str(s.user_id)})
    db.commit()


class LockIn(BaseModel):
    is_locked: bool
    message: str | None = None
    unlock_at: datetime | None = None


@router.get("/lock")
def get_lock(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    row = db.get(OrgLock, ctx.organization_id)
    return {"is_locked": bool(row and row.is_locked), "message": row.message if row else None, "unlock_at": row.unlock_at if row else None}


@router.put("/lock")
def set_lock(body: LockIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Blocarea activității utilizatorilor (mentenanță): rămân activi doar administratorii."""
    ctx.require(USER_ADMIN_ROLES)
    row = db.get(OrgLock, ctx.organization_id) or OrgLock(organization_id=ctx.organization_id)
    db.add(row)
    row.is_locked, row.message, row.unlock_at, row.locked_by, row.locked_at = body.is_locked, body.message, body.unlock_at, ctx.user.id, datetime.utcnow()
    write_audit(db, action="lock" if body.is_locked else "unlock", entity="org_locks", organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump(mode="json"))
    db.commit()
    return get_lock(ctx, db)


# ───────────── 12.3.1 utilizatori: blocare, parolă, stare ─────────────


@router.get("/users")
def service_users(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(USER_ADMIN_ROLES)
    blocks = {b.user_id: b for b in db.scalars(select(MemberBlock).where(MemberBlock.organization_id == ctx.organization_id))}
    since = datetime.utcnow() - ACTIVE_WINDOW
    online = {r[0] for r in db.execute(select(ActiveSession.user_id).where(ActiveSession.organization_id == ctx.organization_id, ActiveSession.ended_at.is_(None), ActiveSession.last_seen_at >= since))}
    rows = db.execute(select(OrganizationMember, User).join(User, User.id == OrganizationMember.user_id).where(OrganizationMember.organization_id == ctx.organization_id).order_by(User.full_name)).all()
    return [{"user_id": str(u.id), "full_name": u.full_name, "email": u.email, "role": m.role.value, "is_active": bool(u.is_active), "totp_enabled": u.totp_enabled,
             "last_login_at": u.last_login_at, "must_change_password": u.must_change_password, "blocked": u.id in blocks, "block_reason": blocks[u.id].reason if u.id in blocks else None,
             "online": u.id in online} for m, u in rows]  # fmt: skip


class BlockIn(BaseModel):
    reason: str | None = None


def _member_user(db: Session, ctx: OrgContext, user_id: uuid.UUID) -> User:
    u = db.scalar(select(User).join(OrganizationMember, OrganizationMember.user_id == User.id).where(User.id == user_id, OrganizationMember.organization_id == ctx.organization_id))
    if u is None:
        raise HTTPException(404, "Utilizatorul nu face parte din organizație")
    return u


@router.post("/users/{user_id}/block", status_code=204)
def block_user(user_id: uuid.UUID, body: BlockIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(USER_ADMIN_ROLES)
    u = _member_user(db, ctx, user_id)
    if u.id == ctx.user.id:
        raise HTTPException(422, "Nu vă puteți bloca propriul cont")
    if not db.scalar(select(MemberBlock.id).where(MemberBlock.organization_id == ctx.organization_id, MemberBlock.user_id == user_id)):
        db.add(MemberBlock(organization_id=ctx.organization_id, user_id=user_id, reason=body.reason, blocked_by=ctx.user.id))
    db.execute(update(ActiveSession).where(ActiveSession.organization_id == ctx.organization_id, ActiveSession.user_id == user_id, ActiveSession.ended_at.is_(None)).values(ended_at=datetime.utcnow()))
    write_audit(db, action="block_user", entity="member_blocks", entity_id=user_id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"reason": body.reason})
    db.commit()


@router.post("/users/{user_id}/unblock", status_code=204)
def unblock_user(user_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(USER_ADMIN_ROLES)
    _member_user(db, ctx, user_id)
    db.execute(delete(MemberBlock).where(MemberBlock.organization_id == ctx.organization_id, MemberBlock.user_id == user_id))
    write_audit(db, action="unblock_user", entity="member_blocks", entity_id=user_id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Parolă temporară (afișată o singură dată); la prima intrare se schimbă obligatoriu."""
    ctx.require(USER_ADMIN_ROLES)
    u = _member_user(db, ctx, user_id)
    if u.id == ctx.user.id:
        raise HTTPException(422, "Parola proprie se schimbă din Securitatea contului")
    temp = secrets.token_urlsafe(9)
    u.password_hash = hash_password(temp)
    u.must_change_password, u.password_failures, u.password_locked_until = True, 0, None
    write_audit(db, action="reset_password", entity="users", entity_id=u.id, organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return {"temporary_password": temp}


# ───────────── 12.5 convoluția bazei (închiderea definitivă a anilor) ─────────────


def _convolution_plan(db: Session, org_id: uuid.UUID, up_to: date) -> dict:
    blockers: list[str] = []
    if up_to >= date.today().replace(month=1, day=1):
        blockers.append("Se pot convolui doar ani încheiați (până la 31.12 al unui an anterior celui curent)")
    if (up_to.month, up_to.day) != (12, 31):
        blockers.append("Data limită trebuie să fie 31 decembrie")
    first = db.scalar(select(func.min(EntryLine.entry_date)).where(EntryLine.organization_id == org_id))
    if first is None or first > up_to:
        blockers.append("Nu există înregistrări până la data aleasă")
    else:
        closed = {(p.year, p.month) for p in db.scalars(select(AccountingPeriod).where(AccountingPeriod.organization_id == org_id, AccountingPeriod.is_closed.is_(True)))}
        d = date(first.year, first.month, 1)
        missing = []
        while d <= up_to:
            if (d.year, d.month) not in closed:
                missing.append(f"{d.month:02d}.{d.year}")
            d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        if missing:
            blockers.append("Perioade neînchise: " + ", ".join(missing[:12]) + ("…" if len(missing) > 12 else ""))
    pl = db.execute(text("""
        SELECT a.code, sum(CASE WHEN e.debit_account_id=a.id THEN e.amount ELSE -e.amount END) FROM entry_lines e
        JOIN accounts a ON a.id IN (e.debit_account_id, e.credit_account_id) WHERE e.organization_id=:o AND e.entry_date <= :d AND (a.code LIKE '6%' OR a.code LIKE '7%')
        GROUP BY a.code HAVING sum(CASE WHEN e.debit_account_id=a.id THEN e.amount ELSE -e.amount END) <> 0"""), {"o": org_id, "d": up_to}).all()
    if pl:
        blockers.append("Conturile de venituri / cheltuieli nu sunt închise (sold ≠ 0): " + ", ".join(r[0] for r in pl[:10]))
    unposted = db.scalar(select(func.count()).select_from(Document).where(Document.organization_id == org_id, Document.doc_date <= up_to, Document.is_posted.is_not(True), Document.deletion_mark.is_not(True), Document.type.is_not(None)))
    lines = db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == org_id, EntryLine.entry_date <= up_to)) or 0
    bad = db.scalar(select(func.count()).select_from(Document).where(Document.organization_id == org_id, Document.doc_date <= up_to, Document.is_posted.is_not(True)))
    return {"closed_up_to": up_to, "entry_lines": lines, "unposted_documents": unposted or 0, "blockers": blockers, "unposted_all": bad or 0}


def _balances(db: Session, org_id: uuid.UUID, up_to: date) -> dict[tuple, Decimal]:
    """Solduri nete (Dt − Kt) pe (cont, proiect, linie buget, monedă, analitica părții contului)."""
    res: dict[tuple, list] = {}
    rows = db.execute(
        select(EntryLine.id, EntryLine.entry_date, EntryLine.debit_account_id, EntryLine.credit_account_id, EntryLine.amount, EntryLine.grant_id, EntryLine.budget_line_id,
               EntryLine.currency, EntryLine.currency_amount).where(EntryLine.organization_id == org_id, EntryLine.entry_date <= up_to)
    ).all()  # fmt: skip
    an: dict[tuple, dict[str, list]] = {}
    for a in db.execute(select(EntryLineAnalytics.entry_line_id, EntryLineAnalytics.entry_date, EntryLineAnalytics.side, EntryLineAnalytics.subconto_type, EntryLineAnalytics.ref_id)
                        .join(EntryLine, (EntryLine.id == EntryLineAnalytics.entry_line_id) & (EntryLine.entry_date == EntryLineAnalytics.entry_date))
                        .where(EntryLine.organization_id == org_id, EntryLine.entry_date <= up_to)):  # fmt: skip
        an.setdefault((a[0], a[1]), {}).setdefault(a[2], []).append((a[3].value, str(a[4])))
    for lid, d, dt, kt, amount, grant, bl, cur, cur_amt in rows:
        for acc, side, sign in ((dt, "D", 1), (kt, "K", -1)):
            key = (acc, grant, bl, cur or "MDL", tuple(sorted(an.get((lid, d), {}).get(side, []))))
            slot = res.setdefault(key, [Decimal(0), Decimal(0)])
            slot[0] += sign * amount
            slot[1] += sign * (cur_amt or Decimal(0))
    return {k: v for k, v in res.items() if v[0] != 0 or v[1] != 0}


@router.get("/convolution/preview")
def convolution_preview(closed_up_to: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(USER_ADMIN_ROLES)
    plan = _convolution_plan(db, ctx.organization_id, closed_up_to)
    plan["balances"] = len(_balances(db, ctx.organization_id, closed_up_to)) if not plan["blockers"] else None
    plan["history"] = [{"closed_up_to": y.closed_up_to, "performed_at": y.performed_at} for y in db.scalars(select(YearClosing).where(YearClosing.organization_id == ctx.organization_id).order_by(YearClosing.closed_up_to))]
    return plan


class ConvolutionIn(BaseModel):
    closed_up_to: date
    confirm: str


@router.post("/convolution")
def convolution_run(body: ConvolutionIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Închide definitiv anii până la data dată: copie de siguranță, solduri reportate (document „CONVOLUȚIE”),
    ștergerea înregistrărilor și a rulajelor vechi, interzicerea modificării datelor până la acea dată."""
    from app.onec_import.service import _offset_account
    from app.posting.engine import AnalyticsInput, LineInput, post_document
    from app.core.enums import DocumentType, SubcontoType

    ctx.require(USER_ADMIN_ROLES)
    org = db.get(Organization, ctx.organization_id)
    if body.confirm.strip() != org.idno:
        raise HTTPException(422, "Pentru confirmare introduceți IDNO-ul organizației")
    plan = _convolution_plan(db, org.id, body.closed_up_to)
    if plan["blockers"]:
        raise HTTPException(422, "; ".join(plan["blockers"]))
    backup = _create_backup(db, ctx, "pre_convolution")
    balances = _balances(db, org.id, body.closed_up_to)
    accounts = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org.id))}
    offset = _offset_account(db, org.id, accounts)
    start = body.closed_up_to + timedelta(days=1)
    # eliminarea istoricului
    db.execute(delete(EntryLine).where(EntryLine.organization_id == org.id, EntryLine.entry_date <= body.closed_up_to).execution_options(synchronize_session=False))
    db.execute(delete(AccountTurnover).where(AccountTurnover.organization_id == org.id, AccountTurnover.period <= body.closed_up_to))
    lines: list[LineInput] = []
    for (acc, grant, bl, cur, analytics), (net, cur_net) in balances.items():
        if acc == offset.id and not analytics:
            pass
        an = [AnalyticsInput("D" if net > 0 else "K", SubcontoType(t), uuid.UUID(r)) for t, r in analytics]
        lines.append(LineInput(
            debit_account_id=acc if net > 0 else offset.id, credit_account_id=offset.id if net > 0 else acc, amount=abs(net), entry_date=start, grant_id=grant, budget_line_id=bl,
            currency=cur if cur != "MDL" else None, currency_amount=abs(cur_net) if cur != "MDL" and cur_net else None, description="Sold reportat (convoluție)", analytics=an))  # fmt: skip
    doc_no = f"CONVOLUTIE-{body.closed_up_to.year}"
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number=doc_no, doc_date=start, file_name="convolution", uploaded_by=ctx.user.id,
                   total_amount=sum((x.amount for x in lines), Decimal(0)))  # fmt: skip
    db.add(doc)
    db.flush()
    # soldurile contului tehnic 000 (contrapartida tuturor) se reportează fără a depăși data
    if lines:
        try:
            post_document(db, organization_id=org.id, document_id=doc.id, lines=lines, user_id=ctx.user.id, rule_refs=["convoluția bazei: solduri reportate"])
        except Exception as e:  # noqa: BLE001
            db.rollback()
            raise HTTPException(422, f"Convoluția nu a putut fi finalizată: {e}") from None
    row = YearClosing(organization_id=org.id, closed_up_to=body.closed_up_to, backup_id=backup.id, performed_by=ctx.user.id,
                      stats={"deleted_lines": plan["entry_lines"], "balance_lines": len(lines)})  # fmt: skip
    db.add(row)
    ban = db.scalar(select(ModificationBan).where(ModificationBan.organization_id == org.id, ModificationBan.user_id.is_(None)))
    if ban is None:
        ban = ModificationBan(organization_id=org.id, user_id=None)
        db.add(ban)
    if ban.ban_date is None or ban.ban_date < body.closed_up_to:
        ban.ban_date, ban.set_by, ban.set_at, ban.note = body.closed_up_to, ctx.user.id, datetime.utcnow(), "Convoluția bazei"
    write_audit(db, action="convolution", entity="year_closings", entity_id=row.id, organization_id=org.id, user_id=ctx.user.id, new_values={**row.stats, "up_to": body.closed_up_to.isoformat(), "backup_id": str(backup.id)})
    db.commit()
    return {"closed_up_to": body.closed_up_to, "backup_id": str(backup.id), **row.stats}


_ = (AuditLog, hashlib)
