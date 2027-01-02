"""Drepturi pe roluri, machete de tipar, variante de rapoarte, sincronizare, jurnal (audit) extins (1C 12.2.8, 12.3, 12.6, 12.7)."""

import csv
import html
import io
import re
import uuid
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import cast, delete, or_, select, String
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.router import AUDIT_ROLES, PRIVATE_ENTITIES
from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, USER_ADMIN_ROLES, OrgContext, get_org_context
from app.auth.models import OrganizationMember, User
from app.catalogs.models import Counterparty
from app.core.db import get_db
from app.core.enums import UserRole
from app.documents.models import Document, Invoice
from app.service_admin import backup as bk
from app.service_admin.models import AccessRight, PrintTemplate, ReportVariant, SyncLog, SyncNode
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}", tags=["L8 extras"])

# ───────────── 12.3.1 drepturi ─────────────

ALL = {r.value for r in UserRole}
PERMISSIONS = {  # cod → (grup, etichetă, roluri implicite)
    "documents.view": ("Documente", "Vizualizare documente și rapoarte", ALL),
    "documents.post": ("Documente", "Înregistrare / anulare documente", {"admin", "chief_accountant", "accountant"}),
    "documents.delete": ("Documente", "Marcare pentru ștergere", {"admin", "chief_accountant", "accountant"}),
    "reports.view": ("Rapoarte", "Rapoarte contabile", ALL),
    "reports.regulated": ("Rapoarte", "Declarații reglementate (IPC21, ONG17, …)", {"admin", "chief_accountant", "accountant"}),
    "settings.accounting": ("Setări", "Politică contabilă, plan de conturi, parametri", {"admin", "chief_accountant"}),
    "settings.organization": ("Setări", "Rechizitele organizației", {"admin", "chief_accountant"}),
    "service.cleanup": ("Service", "Ștergerea marcatelor, duplicate, verificare integritate", {"admin", "chief_accountant"}),
    "service.ban_date": ("Service", "Data interzicerii modificării", {"admin", "chief_accountant"}),
    "service.backup": ("Service", "Copie de rezervă și restabilire", {"admin"}),
    "service.convolution": ("Service", "Convoluția bazei", {"admin"}),
    "users.manage": ("Utilizatori", "Utilizatori, roluri, blocări", {"admin"}),
    "audit.view": ("Utilizatori", "Jurnalul de înregistrare", {"admin", "chief_accountant", "auditor"}),
    "payroll.view": ("Salarii", "Date de salarii și persoane fizice", {"admin", "chief_accountant", "accountant"}),
}


def effective_permissions(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, role: UserRole) -> dict[str, bool]:
    perms = {p: role.value in roles for p, (_, _, roles) in PERMISSIONS.items()}
    rows = list(db.scalars(select(AccessRight).where(AccessRight.organization_id == org_id,
                or_((AccessRight.subject_kind == "role") & (AccessRight.subject == role.value),
                    (AccessRight.subject_kind == "user") & (AccessRight.subject == str(user_id))))))  # fmt: skip
    for r in sorted(rows, key=lambda r: r.subject_kind == "user"):  # drepturile pe utilizator au prioritate
        if r.permission in perms:
            perms[r.permission] = r.allowed
    if role == UserRole.admin:  # administratorul nu-și poate retrage drepturile de administrare
        perms["users.manage"] = True
        perms["service.backup"] = True
    return perms


def has_permission(db: Session, ctx: OrgContext, permission: str) -> bool:
    return effective_permissions(db, ctx.organization_id, ctx.user.id, ctx.role).get(permission, False)


def require_permission(db: Session, ctx: OrgContext, permission: str) -> None:
    if not has_permission(db, ctx, permission):
        raise HTTPException(403, "Nu aveți dreptul necesar pentru această acțiune")


@router.get("/rights/catalog")
def rights_catalog(ctx: OrgContext = Depends(get_org_context)) -> dict:
    return {"permissions": [{"code": c, "group": g, "label": l, "default_roles": sorted(r)} for c, (g, l, r) in PERMISSIONS.items()], "roles": [r.value for r in UserRole]}


@router.get("/rights/me")
def rights_me(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return effective_permissions(db, ctx.organization_id, ctx.user.id, ctx.role)


@router.get("/rights/matrix")
def rights_matrix(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(USER_ADMIN_ROLES)
    out = {r.value: {p: r.value in roles for p, (_, _, roles) in PERMISSIONS.items()} for r in UserRole}
    for a in db.scalars(select(AccessRight).where(AccessRight.organization_id == ctx.organization_id, AccessRight.subject_kind == "role")):
        if a.subject in out and a.permission in out[a.subject]:
            out[a.subject][a.permission] = a.allowed
    users = [{"subject": a.subject, "permission": a.permission, "allowed": a.allowed} for a in db.scalars(select(AccessRight).where(
        AccessRight.organization_id == ctx.organization_id, AccessRight.subject_kind == "user"))]  # fmt: skip
    return {"roles": out, "user_overrides": users}


class RightIn(BaseModel):
    subject_kind: str = Field(pattern="^(role|user)$")
    subject: str
    permission: str
    allowed: bool | None = None  # nul = revine la implicit


@router.put("/rights")
def set_right(body: RightIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(USER_ADMIN_ROLES)
    if body.permission not in PERMISSIONS:
        raise HTTPException(422, "Drept necunoscut")
    if body.subject_kind == "role":
        if body.subject not in ALL:
            raise HTTPException(422, "Rol necunoscut")
        if body.subject == "admin" and body.permission in ("users.manage", "service.backup"):
            raise HTTPException(422, "Administratorul păstrează acest drept")
    else:
        try:
            uid = uuid.UUID(body.subject)
        except ValueError:
            raise HTTPException(422, "Utilizator invalid") from None
        if not db.scalar(select(OrganizationMember.id).where(OrganizationMember.organization_id == ctx.organization_id, OrganizationMember.user_id == uid)):
            raise HTTPException(404, "Utilizatorul nu face parte din organizație")
    row = db.scalar(select(AccessRight).where(AccessRight.organization_id == ctx.organization_id, AccessRight.subject_kind == body.subject_kind,
                    AccessRight.subject == body.subject, AccessRight.permission == body.permission))  # fmt: skip
    if body.allowed is None:
        if row:
            db.delete(row)
    elif row is None:
        db.add(AccessRight(organization_id=ctx.organization_id, subject_kind=body.subject_kind, subject=body.subject, permission=body.permission, allowed=body.allowed))
    else:
        row.allowed = body.allowed
    write_audit(db, action="set_right", entity="access_rights", organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump())
    db.commit()
    return body.model_dump()


# ───────────── 12.6.1 machete de tipar ─────────────

DOC_TYPES = {"invoice": "Factură primită", "payment_order": "Ordin de plată", "act": "Act", "other": "Document general"}
DEFAULT_TEMPLATES = {
    "invoice": """<h2>Factură nr. {{doc_number}} din {{doc_date}}</h2>
<p><b>Furnizor:</b> {{counterparty.name}} (IDNO {{counterparty.idno}})<br><b>Cumpărător:</b> {{org.name}} (IDNO {{org.idno}})</p>
<table border="1" cellspacing="0" cellpadding="4"><tr><th>Denumire</th><th>Cantitate</th><th>Preț</th><th>Suma</th></tr>
{{#lines}}<tr><td>{{description}}</td><td>{{quantity}}</td><td>{{unit_price}}</td><td>{{amount}}</td></tr>{{/lines}}</table>
<p><b>Total:</b> {{total_amount}} {{currency}}</p><p>Director: {{org.director_name}} &nbsp; Contabil-șef: {{org.chief_accountant_name}}</p>""",
    "other": """<h2>Document nr. {{doc_number}} din {{doc_date}}</h2><p>{{org.name}}, IDNO {{org.idno}}</p><p>Suma: {{total_amount}} {{currency}}</p>""",
}
_VAR = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")
_LOOP = re.compile(r"\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}", re.S)


def render_template(body: str, ctx: dict) -> str:
    """Șabloane simple: {{câmp}}, {{obiect.câmp}}, {{#lista}}…{{/lista}}; totul e escapat HTML (fără cod executabil)."""

    def lookup(path: str, data: dict):
        cur = data
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return ""
        return "" if cur is None else cur

    def loops(text: str, data: dict) -> str:
        def repl(m):
            items = data.get(m.group(1)) or []
            return "".join(sub(m.group(2), {**data, **(it if isinstance(it, dict) else {})}) for it in items)

        return _LOOP.sub(repl, text)

    def sub(text: str, data: dict) -> str:
        return _VAR.sub(lambda m: html.escape(str(lookup(m.group(1), data))), text)

    return sub(loops(body, ctx), ctx)


def _validate_body(body: str) -> None:
    low = body.lower()
    if "<script" in low or "javascript:" in low or re.search(r"\son\w+\s*=", low):
        raise HTTPException(422, "Macheta nu poate conține scripturi")


class TemplateIn(BaseModel):
    code: str = Field(min_length=1, max_length=40, pattern=r"^[\w.-]+$")
    name: str = Field(min_length=1)
    doc_type: str
    body: str = Field(min_length=1, max_length=100_000)
    is_active: bool = True


def _tpl_out(t: PrintTemplate, full: bool = True) -> dict:
    d = {"id": str(t.id), "code": t.code, "name": t.name, "doc_type": t.doc_type, "is_active": t.is_active, "version": t.version, "updated_at": t.updated_at}
    if full:
        d["body"] = t.body
    return d


@router.get("/print-templates")
def list_templates(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    q = select(PrintTemplate).where(PrintTemplate.organization_id == ctx.organization_id).order_by(PrintTemplate.doc_type, PrintTemplate.code)
    rows = list(db.scalars(q))
    if not rows:
        for dt, body in DEFAULT_TEMPLATES.items():
            db.add(PrintTemplate(organization_id=ctx.organization_id, code=f"{dt}-standard", name=f"{DOC_TYPES[dt]} (standard)", doc_type=dt, body=body))
        db.commit()
        rows = list(db.scalars(q))
    return [_tpl_out(t) for t in rows]


@router.post("/print-templates", status_code=201)
def add_template(body: TemplateIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    if body.doc_type not in DOC_TYPES:
        raise HTTPException(422, "Tip de document necunoscut")
    _validate_body(body.body)
    if db.scalar(select(PrintTemplate.id).where(PrintTemplate.organization_id == ctx.organization_id, PrintTemplate.code == body.code)):
        raise HTTPException(409, "Codul există deja")
    t = PrintTemplate(organization_id=ctx.organization_id, updated_by=ctx.user.id, **body.model_dump())
    db.add(t)
    db.flush()
    write_audit(db, action="create", entity="print_templates", entity_id=t.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"code": body.code})
    db.commit()
    return _tpl_out(t)


def _own_template(db: Session, ctx: OrgContext, tid: uuid.UUID) -> PrintTemplate:
    t = db.scalar(select(PrintTemplate).where(PrintTemplate.id == tid, PrintTemplate.organization_id == ctx.organization_id))
    if t is None:
        raise HTTPException(404, "Macheta nu a fost găsită")
    return t


@router.put("/print-templates/{template_id}")
def edit_template(template_id: uuid.UUID, body: TemplateIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    t = _own_template(db, ctx, template_id)
    if body.doc_type not in DOC_TYPES:
        raise HTTPException(422, "Tip de document necunoscut")
    _validate_body(body.body)
    if body.code != t.code and db.scalar(select(PrintTemplate.id).where(PrintTemplate.organization_id == ctx.organization_id, PrintTemplate.code == body.code)):
        raise HTTPException(409, "Codul există deja")
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    t.version, t.updated_by, t.updated_at = (t.version or 1) + 1, ctx.user.id, datetime.utcnow()
    write_audit(db, action="update", entity="print_templates", entity_id=t.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"code": body.code, "version": t.version})
    db.commit()
    return _tpl_out(t)


@router.delete("/print-templates/{template_id}", status_code=204)
def delete_template(template_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    t = _own_template(db, ctx, template_id)
    write_audit(db, action="delete", entity="print_templates", entity_id=t.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values={"code": t.code})
    db.delete(t)
    db.commit()


def _doc_context(db: Session, ctx: OrgContext, document_id: uuid.UUID) -> dict:
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.organization_id == ctx.organization_id))
    if doc is None:
        raise HTTPException(404, "Documentul nu a fost găsit")
    org = db.get(Organization, ctx.organization_id)
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    lines = []
    inv = db.scalar(select(Invoice).where(Invoice.document_id == doc.id))
    if inv:
        lines = [{"description": l.description, "quantity": l.quantity, "unit": l.unit, "unit_price": l.unit_price, "amount": getattr(l, "amount", None)} for l in inv.lines]
    return {"doc_number": doc.doc_number, "doc_date": doc.doc_date.strftime("%d.%m.%Y") if doc.doc_date else "", "total_amount": doc.total_amount, "currency": doc.currency or "MDL",
            "counterparty": {"name": cp.name, "idno": cp.idno, "address": cp.address} if cp else {}, "lines": lines,
            "org": {"name": org.name, "idno": org.idno, "director_name": org.director_name, "chief_accountant_name": org.chief_accountant_name}}  # fmt: skip


class RenderIn(BaseModel):
    document_id: uuid.UUID | None = None
    context: dict | None = None


@router.post("/print-templates/{template_id}/render")
def render(template_id: uuid.UUID, body: RenderIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    t = _own_template(db, ctx, template_id)
    if body.document_id:
        data = _doc_context(db, ctx, body.document_id)
    else:
        org = db.get(Organization, ctx.organization_id)
        data = {"doc_number": "123", "doc_date": date.today().strftime("%d.%m.%Y"), "total_amount": "1000.00", "currency": "MDL", "org": {"name": org.name, "idno": org.idno},
                "counterparty": {"name": "Furnizor SRL", "idno": "1000000000000"}, "lines": [{"description": "Exemplu", "quantity": 1, "unit_price": "1000.00", "amount": "1000.00"}], **(body.context or {})}  # fmt: skip
    return Response(render_template(t.body, data), media_type="text/html; charset=utf-8")


# ───────────── 12.6.3 variante de rapoarte ─────────────


class VariantIn(BaseModel):
    report_code: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1)
    settings: dict = {}
    shared: bool = False
    is_default: bool = False


def _variant_out(v: ReportVariant, me: uuid.UUID) -> dict:
    return {"id": str(v.id), "report_code": v.report_code, "name": v.name, "settings": v.settings, "shared": v.user_id is None, "mine": v.user_id == me, "is_default": v.is_default}


@router.get("/report-variants")
def list_variants(report_code: str | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    q = select(ReportVariant).where(ReportVariant.organization_id == ctx.organization_id, or_(ReportVariant.user_id.is_(None), ReportVariant.user_id == ctx.user.id)).order_by(ReportVariant.name)
    if report_code:
        q = q.where(ReportVariant.report_code == report_code)
    return [_variant_out(v, ctx.user.id) for v in db.scalars(q)]


@router.post("/report-variants", status_code=201)
def add_variant(body: VariantIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    if body.shared:
        ctx.require(ADMIN_ROLES)
    owner = None if body.shared else ctx.user.id
    if db.scalar(select(ReportVariant.id).where(ReportVariant.organization_id == ctx.organization_id, ReportVariant.report_code == body.report_code,
                 ReportVariant.name == body.name, ReportVariant.user_id.is_(None) if owner is None else ReportVariant.user_id == owner)):  # fmt: skip
        raise HTTPException(409, "Există deja o variantă cu acest nume")
    if body.is_default:
        for v in db.scalars(select(ReportVariant).where(ReportVariant.organization_id == ctx.organization_id, ReportVariant.report_code == body.report_code,
                            ReportVariant.user_id.is_(None) if owner is None else ReportVariant.user_id == owner)):  # fmt: skip
            v.is_default = False
    v = ReportVariant(organization_id=ctx.organization_id, user_id=owner, report_code=body.report_code, name=body.name, settings=body.settings, is_default=body.is_default)
    db.add(v)
    db.flush()
    write_audit(db, action="create", entity="report_variants", entity_id=v.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"report": body.report_code, "name": body.name})
    db.commit()
    return _variant_out(v, ctx.user.id)


@router.delete("/report-variants/{variant_id}", status_code=204)
def delete_variant(variant_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    v = db.scalar(select(ReportVariant).where(ReportVariant.id == variant_id, ReportVariant.organization_id == ctx.organization_id))
    if v is None or (v.user_id is not None and v.user_id != ctx.user.id):
        raise HTTPException(404, "Varianta nu a fost găsită")
    if v.user_id is None:
        ctx.require(ADMIN_ROLES)
    db.delete(v)
    db.commit()


# ───────────── 12.7 setări de sincronizare ─────────────

SYNC_KINDS = {"file_exchange": "Schimb prin fișier", "onec": "1C (import/export)", "api": "API extern"}


class SyncIn(BaseModel):
    name: str = Field(min_length=1)
    kind: str
    direction: str = Field(default="both", pattern="^(send|receive|both)$")
    endpoint: str | None = None
    object_filter: dict | None = None
    interval_minutes: int | None = Field(default=None, ge=5)
    enabled: bool = True


def _sync_out(n: SyncNode) -> dict:
    return {"id": str(n.id), "name": n.name, "kind": n.kind, "direction": n.direction, "endpoint": n.endpoint, "object_filter": n.object_filter, "interval_minutes": n.interval_minutes,
            "enabled": n.enabled, "last_sync_at": n.last_sync_at, "last_status": n.last_status}  # fmt: skip


def _own_node(db: Session, ctx: OrgContext, nid: uuid.UUID) -> SyncNode:
    n = db.scalar(select(SyncNode).where(SyncNode.id == nid, SyncNode.organization_id == ctx.organization_id))
    if n is None:
        raise HTTPException(404, "Nodul nu a fost găsit")
    return n


@router.get("/sync-nodes")
def list_nodes(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(ADMIN_ROLES)
    return [_sync_out(n) for n in db.scalars(select(SyncNode).where(SyncNode.organization_id == ctx.organization_id).order_by(SyncNode.name))]


@router.post("/sync-nodes", status_code=201)
def add_node(body: SyncIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    if body.kind not in SYNC_KINDS:
        raise HTTPException(422, "Tip de sincronizare necunoscut")
    if body.endpoint and not re.match(r"^(https://|file:|/)", body.endpoint):
        raise HTTPException(422, "Adresa trebuie să fie https://, o cale locală sau file:")
    if db.scalar(select(SyncNode.id).where(SyncNode.organization_id == ctx.organization_id, SyncNode.name == body.name)):
        raise HTTPException(409, "Există deja un nod cu acest nume")
    n = SyncNode(organization_id=ctx.organization_id, **body.model_dump())
    db.add(n)
    db.flush()
    write_audit(db, action="create", entity="sync_nodes", entity_id=n.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"name": body.name, "kind": body.kind})
    db.commit()
    return _sync_out(n)


@router.put("/sync-nodes/{node_id}")
def edit_node(node_id: uuid.UUID, body: SyncIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    n = _own_node(db, ctx, node_id)
    if body.kind not in SYNC_KINDS:
        raise HTTPException(422, "Tip de sincronizare necunoscut")
    for k, v in body.model_dump().items():
        setattr(n, k, v)
    write_audit(db, action="update", entity="sync_nodes", entity_id=n.id, organization_id=ctx.organization_id, user_id=ctx.user.id, new_values=body.model_dump())
    db.commit()
    return _sync_out(n)


@router.delete("/sync-nodes/{node_id}", status_code=204)
def delete_node(node_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(ADMIN_ROLES)
    n = _own_node(db, ctx, node_id)
    write_audit(db, action="delete", entity="sync_nodes", entity_id=n.id, organization_id=ctx.organization_id, user_id=ctx.user.id, old_values={"name": n.name})
    db.delete(n)
    db.commit()


@router.get("/sync-nodes/{node_id}/log")
def node_log(node_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(ADMIN_ROLES)
    _own_node(db, ctx, node_id)
    q = select(SyncLog).where(SyncLog.node_id == node_id, SyncLog.organization_id == ctx.organization_id).order_by(SyncLog.id.desc()).limit(50)
    return [{"id": l.id, "direction": l.direction, "status": l.status, "stats": l.stats, "message": l.message, "created_at": l.created_at} for l in db.scalars(q)]


@router.post("/sync-nodes/{node_id}/export")
def node_export(node_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Pachet de schimb (același format ca la copia de rezervă, limitat la obiectele alese în filtru)."""
    ctx.require(USER_ADMIN_ROLES)
    n = _own_node(db, ctx, node_id)
    if n.direction == "receive":
        raise HTTPException(422, "Nodul este setat doar pentru primire")
    org = db.get(Organization, ctx.organization_id)
    only = set((n.object_filter or {}).get("tables") or []) or None
    raw, meta = bk.export_org(db, org.id, {"id": str(org.id), "name": org.name, "idno": org.idno}, only)
    n.last_sync_at, n.last_status = datetime.utcnow(), "export"
    db.add(SyncLog(organization_id=org.id, node_id=n.id, direction="send", status="ok", stats=meta))
    write_audit(db, action="sync_export", entity="sync_nodes", entity_id=n.id, organization_id=org.id, user_id=ctx.user.id, new_values=meta)
    db.commit()
    return Response(raw, media_type="application/gzip", headers={"Content-Disposition": f'attachment; filename="schimb-{n.name}.chb.gz"'})


# ───────────── 12.2.8 jurnal de înregistrare: extinderi ─────────────


def _audit_filtered(ctx: OrgContext, entity, action, user_id, date_from, date_to, q):
    stmt = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.user_id).where(AuditLog.organization_id == ctx.organization_id, AuditLog.entity.not_in(PRIVATE_ENTITIES))
    if entity:
        stmt = stmt.where(AuditLog.entity == entity)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if user_id:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if date_from:
        stmt = stmt.where(AuditLog.created_at >= datetime.combine(date_from, time.min))
    if date_to:
        stmt = stmt.where(AuditLog.created_at < datetime.combine(date_to + timedelta(days=1), time.min))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(AuditLog.action.ilike(like), AuditLog.entity.ilike(like), cast(AuditLog.new_values, String).ilike(like), cast(AuditLog.old_values, String).ilike(like), User.email.ilike(like)))
    return stmt


@router.get("/audit/object/{entity}/{entity_id}")
def audit_object(entity: str, entity_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    """Istoricul unui obiect: cine și când l-a creat / modificat."""
    ctx.require(AUDIT_ROLES)
    stmt = _audit_filtered(ctx, entity, None, None, None, None, None).where(AuditLog.entity_id == entity_id).order_by(AuditLog.id)
    return [{"id": a.id, "created_at": a.created_at, "user_email": e, "action": a.action, "old_values": a.old_values, "new_values": a.new_values} for a, e in db.execute(stmt)]


@router.get("/audit/export")
def audit_export(entity: str | None = None, action: str | None = None, user_id: uuid.UUID | None = None, date_from: date | None = None, date_to: date | None = None,
                 q: str | None = Query(None, max_length=80), ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    ctx.require(AUDIT_ROLES)
    stmt = _audit_filtered(ctx, entity, action, user_id, date_from, date_to, q).order_by(AuditLog.id.desc()).limit(50_000)
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["Data", "Utilizator", "Acțiune", "Obiect", "Id obiect", "Valori vechi", "Valori noi"])
    for a, email in db.execute(stmt):
        w.writerow([a.created_at, email or "", a.action, a.entity, a.entity_id or "", a.old_values or "", a.new_values or ""])
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="jurnal-audit.csv"'})


@router.get("/audit/search")
def audit_search(q: str = Query(min_length=2, max_length=80), limit: int = Query(50, ge=1, le=200), ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    ctx.require(AUDIT_ROLES)
    stmt = _audit_filtered(ctx, None, None, None, None, None, q).order_by(AuditLog.id.desc()).limit(limit)
    return [{"id": a.id, "created_at": a.created_at, "user_email": e, "action": a.action, "entity": a.entity, "entity_id": str(a.entity_id) if a.entity_id else None} for a, e in db.execute(stmt)]


_ = (POSTING_ROLES, delete)
