"""ONG → Rapoarte către finanțator: bugetul din Excel (calculator / Google Drive) cu verificare, rapoartele
pe perioade (plăți pe linii de buget, editabile), exportul în formularul finanțatorului și mapele confirmative."""

import base64
import binascii
import io
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.donor_reports import export, folders, prior, service, sheet
from app.donor_reports.budget_parse import norm, parse_budget
from app.donor_reports.models import DonorReport, DonorReportFile, DonorReportRow
from app.grants.models import BudgetLine, Grant, GrantTranche

router = APIRouter(prefix="/organizations/{organization_id}/donor", tags=["rapoarte către finanțator"])
MAX = 15 * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class FileIn(BaseModel):
    file_name: str | None = Field(default=None, max_length=250)
    content_base64: str | None = None
    drive_file_id: str | None = Field(default=None, max_length=200)


def _bytes(db: Session, ctx: OrgContext, body: FileIn) -> tuple[bytes, str]:
    if body.drive_file_id:
        from app.storage.base import StorageError
        from app.storage.drive_router import _drive, _fail

        _, backend = _drive(db, ctx)
        try:
            meta = backend.meta(body.drive_file_id)
            if int(meta.get("size") or 0) > MAX:
                raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Fișierul depășește 15 MB")
            return backend.download(body.drive_file_id), meta.get("name") or body.file_name or "fisier.xlsx"
        except StorageError as exc:
            raise _fail(exc) from None
    if not body.content_base64:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți fișierul")
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierul nu este codificat corect") from None
    if len(data) > MAX:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Fișierul depășește 15 MB")
    return data, body.file_name or "fisier.xlsx"


def _grant(db: Session, ctx: OrgContext, grant_id: uuid.UUID) -> Grant:
    g = db.scalar(select(Grant).where(Grant.id == grant_id, Grant.organization_id == ctx.organization_id))
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proiectul (grantul) nu a fost găsit")
    return g


def _report(db: Session, ctx: OrgContext, report_id: uuid.UUID) -> DonorReport:
    r = db.scalar(select(DonorReport).where(DonorReport.id == report_id, DonorReport.organization_id == ctx.organization_id))
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Raportul nu a fost găsit")
    return r


def _row(db: Session, ctx: OrgContext, row_id: uuid.UUID) -> tuple[DonorReportRow, DonorReport]:
    row = db.get(DonorReportRow, row_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rândul nu a fost găsit")
    return row, _report(db, ctx, row.report_id)


# ───────────── proiectele (granturile) cu cifrele principale ─────────────

@router.get("/grants")
def grants_overview(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[dict]:
    out = []
    for g in db.scalars(select(Grant).where(Grant.organization_id == ctx.organization_id).order_by(Grant.is_closed.nulls_first(), Grant.start_date.desc())):
        reps = list(db.scalars(select(DonorReport).where(DonorReport.grant_id == g.id).order_by(DonorReport.number)))
        parents = select(BudgetLine.parent_id).where(BudgetLine.grant_id == g.id, BudgetLine.parent_id.is_not(None))
        planned = db.scalar(select(func.coalesce(func.sum(BudgetLine.planned_amount), 0))
                            .where(BudgetLine.grant_id == g.id, BudgetLine.id.not_in(parents)))  # liniile de jos (fără sublinii)
        n_lines = db.scalar(select(func.count()).select_from(BudgetLine).where(BudgetLine.grant_id == g.id)) or 0
        rows = list(db.scalars(select(DonorReportRow).where(DonorReportRow.report_id.in_([r.id for r in reps]), DonorReportRow.excluded.is_(False)))) if reps else []
        mdl = (g.currency or "MDL").upper() == "MDL"
        spent = sum(((Decimal(r.amount_mdl) if mdl else service.eur(r)) or Decimal(0) for r in rows), Decimal(0))
        tr = service.tranches(db, g)
        out.append({
            "id": str(g.id), "code": g.code, "title": g.title, "currency": g.currency, "total": str(g.total_amount),
            "start": g.start_date.isoformat() if g.start_date else None, "end": g.end_date.isoformat() if g.end_date else None,
            "closed": bool(g.is_closed), "lines": n_lines, "planned": str(planned), "spent": str(service.q2(spent)),
            "periods": g.periods or [], "tranches": tr,
            "reports": [{"id": str(r.id), "number": r.number, "period_start": r.period_start.isoformat(), "period_end": r.period_end.isoformat(),
                         "status": r.status} for r in reps],
        })  # fmt: skip
    return out


# ───────────── bugetul din Excel ─────────────

@router.post("/budget/parse")
def budget_parse(body: FileIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Citește bugetul (fără să salveze nimic): liniile cu ce e nesigur, verificările subtotalurilor, perioadele."""
    data, name = _bytes(db, ctx, body)
    try:
        out = parse_budget(data, name)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    out["file_name"] = name
    out["original"] = export.original_sheet(data, out["meta"].get("sheet"))
    title = norm(out["meta"].get("title"))
    out["match_grant_id"] = None
    if title:
        for g in db.scalars(select(Grant).where(Grant.organization_id == ctx.organization_id)):
            if norm(g.title)[:40] and (norm(g.title)[:40] in title or title[:40] in norm(g.title)):
                out["match_grant_id"] = str(g.id)
    return out


class BudgetLineIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(default="", max_length=500)
    kind: str = "line"
    unit: str | None = None
    qty: Decimal | None = None
    unit_cost: Decimal | None = None
    donor: Decimal = Decimal(0)
    own: Decimal = Decimal(0)
    other: Decimal = Decimal(0)
    periods: list[Decimal] = []
    spec: str | None = None


class NewGrantIn(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=500)
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    start: date
    end: date


class BudgetApplyIn(BaseModel):
    grant_id: uuid.UUID | None = None
    new_grant: NewGrantIn | None = None
    periods: list[dict] = []
    lines: list[BudgetLineIn] = Field(min_length=1)
    make_tranches: bool = True
    # „donor” = doar liniile și sumele finanțatorului; „all” = tot bugetul, cu contribuția proprie și alte surse
    scope: str = Field(default="donor", pattern="^(donor|all)$")


def _parent_code(code: str, codes: set[str]) -> str | None:
    parts = code.split(".")
    while len(parts) > 1:
        parts = parts[:-1]
        c = ".".join(parts)
        if c in codes:
            return c
    return None


@router.post("/budget/apply")
def budget_apply(body: BudgetApplyIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Bugetul verificat devine liniile proiectului. Liniile cu același cod se actualizează; cele folosite deja
    în contabilitate nu se șterg niciodată; perioadele devin tranșele planificate."""
    from app.grants.admin_router import current_version_id

    ctx.require(POSTING_ROLES)
    if body.grant_id:
        grant = _grant(db, ctx, body.grant_id)
    elif body.new_grant:
        ng = body.new_grant
        if db.scalar(select(Grant.id).where(Grant.organization_id == ctx.organization_id, Grant.code == ng.code)):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Există deja un proiect cu codul {ng.code}")
        grant = Grant(organization_id=ctx.organization_id, code=ng.code, title=ng.title, currency=ng.currency.upper(),
                      total_amount=Decimal(0), start_date=ng.start, end_date=ng.end)  # fmt: skip
        db.add(grant)
        db.flush()
    else:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți proiectul sau completați datele proiectului nou")
    codes = [ln.code.strip().strip(".") for ln in body.lines]
    dup = {c for c in codes if codes.count(c) > 1}
    if dup:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Coduri repetate: {', '.join(sorted(dup))}")
    if body.scope == "donor":  # liniile plătite numai din alte surse nu intră; grupele lor goale, la fel
        leaf_all = {c for c in codes if not any(o.startswith(c + ".") for o in codes)}
        paid = {c for ln, c in zip(body.lines, codes, strict=True) if c in leaf_all and ln.donor}
        keep = [i for i, c in enumerate(codes) if c in paid or (c not in leaf_all and any(p.startswith(c + ".") for p in paid))]
        if not keep:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nicio linie nu are sumă de la finanțator")
        body.lines, codes = [body.lines[i] for i in keep], [codes[i] for i in keep]
    full = body.scope == "all"
    version = current_version_id(db, grant.id)
    existing = {ln.code.strip("."): ln for ln in db.scalars(select(BudgetLine).where(BudgetLine.grant_id == grant.id,
                                                                                    BudgetLine.budget_version_id.is_not_distinct_from(version)))}  # fmt: skip
    snapshot = {c: {"name": ln.name, "planned": str(ln.planned_amount or 0)} for c, ln in existing.items()}  # bugetul de dinainte
    code_set = set(codes)
    leaves = {c for c in codes if not any(o.startswith(c + ".") for o in codes)}
    by_code: dict[str, BudgetLine] = {}
    created = updated = 0
    for ln, code in sorted(zip(body.lines, codes, strict=True), key=lambda x: (x[1].count("."), x[1])):
        kids = [b for b, c in zip(body.lines, codes, strict=True) if c.startswith(code + ".") and c in leaves]
        is_leaf = code in leaves
        donor = ln.donor if is_leaf else sum((k.donor for k in kids), Decimal(0))
        cof = (ln.own + ln.other) if is_leaf else sum((k.own + k.other for k in kids), Decimal(0))
        row = existing.get(code)
        if row is None:
            row = BudgetLine(grant_id=grant.id, budget_version_id=version, code=code, name=ln.name or code, planned_amount=donor)
            db.add(row)
            created += 1
        else:
            updated += 1
        pc = _parent_code(code, code_set)
        row.name = (ln.name or row.name or code)[:500]
        row.parent_id = by_code[pc].id if pc in by_code else None
        row.planned_amount, row.donor_amount, row.cofinancing_amount = (donor + cof) if full else donor, donor, cof
        row.unit, row.quantity, row.unit_cost = (ln.unit, ln.qty, ln.unit_cost) if is_leaf else (None, None, None)
        row.period_plan = [str(x) for x in ln.periods] if is_leaf and ln.periods else None
        row.note = ln.spec
        db.flush()
        by_code[code] = row
    kept = [c for c in existing if c not in code_set]
    total = sum((ln.donor + ((ln.own + ln.other) if full else 0) for ln, c in zip(body.lines, codes, strict=True) if c in leaves), Decimal(0))
    grant.total_amount = total
    if body.periods:
        grant.periods = [{"no": int(p.get("no") or i + 1), "start": p.get("start"), "end": p.get("end"), "label": p.get("label")}
                         for i, p in enumerate(body.periods)]  # fmt: skip
        if body.make_tranches and not db.scalar(select(GrantTranche.id).where(GrantTranche.grant_id == grant.id).limit(1)):
            for i, p in enumerate(grant.periods):
                amt = sum((Decimal(ln.periods[i]) for ln, c in zip(body.lines, codes, strict=True) if c in leaves and len(ln.periods) > i), Decimal(0))
                if amt > 0:
                    db.add(GrantTranche(grant_id=grant.id, number=i + 1, amount=amt, currency=grant.currency,
                                        planned_date=date.fromisoformat(p["start"]) if p.get("start") else None, status="planned"))  # fmt: skip
    write_audit(db, action="import", entity="budget_lines", entity_id=grant.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                old_values={"lines": snapshot} if snapshot else None,
                new_values={"created": created, "updated": updated, "lines": len(body.lines), "scope": body.scope})  # fmt: skip
    db.commit()
    return {"grant_id": str(grant.id), "created": created, "updated": updated, "kept_old": kept, "total": str(total)}


# ───────────── tranșele: cursul ─────────────

class TrancheIn(BaseModel):
    exchange_rate: Decimal | None = Field(default=None, gt=0)
    amount_mdl: Decimal | None = Field(default=None, ge=0)
    amount: Decimal | None = Field(default=None, gt=0)
    planned_date: date | None = None
    received: bool | None = None


def _apply_tranche(t: GrantTranche, body: TrancheIn) -> None:
    """Ultimul câmp scris câștigă, ca suma în lei și cursul să nu se contrazică: cursul → suma în lei = suma × curs;
    suma în lei (din extras) → cursul = lei / sumă; suma tranșei → lei din curs (sau cursul din lei, dacă nu e curs)."""
    f = body.model_fields_set
    if "planned_date" in f:
        t.planned_date = body.planned_date
    if "amount" in f and body.amount:
        t.amount = body.amount
        if t.exchange_rate:
            t.amount_mdl = service.q2(t.amount * t.exchange_rate)
        elif t.amount_mdl:
            t.exchange_rate = (Decimal(t.amount_mdl) / t.amount).quantize(Decimal("0.0001"))
    if "exchange_rate" in f:
        t.exchange_rate = body.exchange_rate
        t.amount_mdl = service.q2(t.amount * body.exchange_rate) if body.exchange_rate and t.amount else None
    if "amount_mdl" in f:
        t.amount_mdl = body.amount_mdl
        t.exchange_rate = (body.amount_mdl / t.amount).quantize(Decimal("0.0001")) if body.amount_mdl and t.amount else None
    if body.received is not None and t.status in ("planned", "received", None):
        t.status = "received" if body.received else "planned"


@router.put("/tranches/{tranche_id}")
def tranche_update(tranche_id: uuid.UUID, body: TrancheIn, dry_run: bool = False, ctx: OrgContext = Depends(get_org_context),
                   db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Schimbă tranșa și recalculează rapoartele în lucru. `dry_run`: doar spune ce s-ar schimba (nimic nu se salvează)."""
    ctx.require(POSTING_ROLES)
    t = db.get(GrantTranche, tranche_id)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tranșa nu a fost găsită")
    g = _grant(db, ctx, t.grant_id)
    old = (t.exchange_rate, t.amount_mdl, t.amount, t.status)
    _apply_tranche(t, body)
    db.flush()
    changed = old != (t.exchange_rate, t.amount_mdl, t.amount, t.status)
    effect = service.rerate_grant(db, g, {t.number}) if changed else []
    out = {"tranches": service.tranches(db, g), "effect": effect}
    if dry_run:
        db.rollback()
        return out
    if changed:
        write_audit(db, action="update", entity="grant_tranches", entity_id=t.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                    old_values={"rate": str(old[0]), "amount_mdl": str(old[1]), "amount": str(old[2])},
                    new_values={"rate": str(t.exchange_rate), "amount_mdl": str(t.amount_mdl), "amount": str(t.amount)})  # fmt: skip
    db.commit()
    return out


@router.get("/grants/{grant_id}/tranches")
def tranche_list(grant_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    g = _grant(db, ctx, grant_id)
    return {"grant": {"id": str(g.id), "code": g.code, "currency": g.currency}, "tranches": service.tranches(db, g)}


@router.get("/grants/{grant_id}/tranches/bnm")
def tranche_bnm(grant_id: uuid.UUID, on: date, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Cursul oficial BNM din program la data dată — doar ca sugestie (cursul tranșei e cel la care a convertit banca)."""
    from app.bank.rates import rate_on

    g = _grant(db, ctx, grant_id)
    r = rate_on(db, ctx.organization_id, g.currency or "MDL", on) if (g.currency or "MDL").upper() != "MDL" else None
    return {"rate": str(r.rate) if r else None, "date": r.rate_date.isoformat() if r else None, "currency": g.currency}


@router.post("/grants/{grant_id}/tranches")
def tranche_add(grant_id: uuid.UUID, body: TrancheIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    g = _grant(db, ctx, grant_id)
    n = (db.scalar(select(func.max(GrantTranche.number)).where(GrantTranche.grant_id == g.id)) or 0) + 1
    if not body.amount:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Scrieți suma tranșei")
    t = GrantTranche(grant_id=g.id, number=n, amount=body.amount, currency=g.currency, status="planned")
    db.add(t)
    _apply_tranche(t, body)
    db.flush()
    effect = service.rerate_grant(db, g, {n}) if t.status == "received" else []
    db.commit()
    return {"tranches": service.tranches(db, g), "effect": effect}


# ───────────── rapoartele ─────────────

class ReportIn(BaseModel):
    number: int | None = Field(default=None, ge=1, le=99)
    period_start: date
    period_end: date
    report_date: date | None = None


@router.post("/grants/{grant_id}/reports")
def report_create(grant_id: uuid.UUID, body: ReportIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    g = _grant(db, ctx, grant_id)
    if body.period_end < body.period_start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Perioada se termină înainte să înceapă")
    n = body.number or (db.scalar(select(func.max(DonorReport.number)).where(DonorReport.grant_id == g.id)) or 0) + 1
    if db.scalar(select(DonorReport.id).where(DonorReport.grant_id == g.id, DonorReport.number == n)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Raportul nr. {n} există deja")
    rep = DonorReport(organization_id=ctx.organization_id, grant_id=g.id, number=n, period_start=body.period_start,
                      period_end=body.period_end, report_date=body.report_date or date.today())  # fmt: skip
    prev = db.scalar(select(DonorReport).where(DonorReport.grant_id == g.id, DonorReport.template_name.is_not(None)).order_by(DonorReport.number.desc()).limit(1))
    if prev is not None:  # formularul finanțatorului: fișierul raportului anterior, cu foile lui completate (cumulativ)
        rep.template, rep.template_name = prev.template, prev.template_name
        prev_map: dict = {}
        if not (prev.settings or {}).get("imported"):  # raportul depus (preluat din fișier) rămâne exact cum a fost trimis
            try:
                rep.template, _ = export.fill_template(prev.template, service.report_view(db, prev), prev_map)
            except Exception:  # noqa: BLE001 — formular care nu se poate completa: rămâne cel încărcat
                pass
        if (prev.settings or {}).get("cells"):  # corecturile de mână din raportul anterior rămân în fișier
            rep.template, _ = sheet.apply_overrides(rep.template, prev.settings["cells"], prev_map)
    db.add(rep)
    db.flush()
    service.regenerate(db, rep)
    db.commit()
    return service.report_view(db, rep)


# ───────────── rapoartele deja depuse (din formularul completat) ─────────────

@router.post("/grants/{grant_id}/reports/import/parse")
def import_parse(grant_id: uuid.UUID, body: FileIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Citește rapoartele din formularul deja completat (fără să salveze): plățile, cursul, perioada, avansurile."""
    g = _grant(db, ctx, grant_id)
    data, name = _bytes(db, ctx, body)
    lines = list(db.scalars(select(BudgetLine).where(BudgetLine.grant_id == g.id)))
    by_code = {ln.code.strip("."): ln for ln in lines}
    try:
        reps = prior.read_reports(data, {ln.code.strip("."): ln.name for ln in lines})
    except Exception as exc:  # noqa: BLE001 — fișier care nu e Excel
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Fișierul nu se poate citi: {exc.__class__.__name__}") from None
    if not reps:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "În fișier nu am găsit foi „#N Raport” cu plăți")
    existing = {r.number: str(r.id) for r in db.scalars(select(DonorReport).where(DonorReport.grant_id == g.id))}
    for rep in reps:
        rep["exists_id"] = existing.get(rep["number"])
        for r in rep["rows"]:
            ln = prior.line_for(r["code"], by_code)
            r["budget_line_id"] = str(ln.id) if ln else None
            if ln is None:
                r["flags"].append({"field": "budget_line_id", "msg": f"Linia „{r['code'] or r['block']}” nu e în bugetul din program — alegeți-o"})
        for a in rep["advances"]:
            a["id"] = str(uuid.uuid4())
    return {"file_name": name, "reports": reps, "originals": export.original_sheets(data, {r["sheet"] for rep in reps for r in rep["rows"]})}


class ImportRow(BaseModel):
    budget_line_id: uuid.UUID | None = None
    pay_date: date | None = None
    pay_doc: str | None = Field(default=None, max_length=100)
    docs_text: str | None = Field(default=None, max_length=2000)
    payee: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=2000)
    amount_mdl: Decimal
    rate: Decimal | None = Field(default=None, gt=0)
    tranche_no: int | None = None


class ImportReport(BaseModel):
    number: int = Field(ge=1)
    period_start: date
    period_end: date
    report_date: date | None = None
    rows: list[ImportRow] = []
    advances: list[dict] = []
    replace: bool = False


class ImportIn(BaseModel):
    reports: list[ImportReport]
    file: FileIn | None = None  # formularul se păstrează pentru rapoartele următoare


@router.post("/grants/{grant_id}/reports/import/apply")
def import_apply(grant_id: uuid.UUID, body: ImportIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    g = _grant(db, ctx, grant_id)
    lines = set(db.scalars(select(BudgetLine.id).where(BudgetLine.grant_id == g.id)))
    data = name = None
    if body.file is not None:
        data, name = _bytes(db, ctx, body.file)
    made = []
    for ir in sorted(body.reports, key=lambda x: x.number):
        if ir.period_end < ir.period_start:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Raportul nr. {ir.number}: perioada se termină înainte să înceapă")
        old = db.scalar(select(DonorReport).where(DonorReport.grant_id == g.id, DonorReport.number == ir.number))
        if old is not None:
            if not ir.replace:
                raise HTTPException(status.HTTP_409_CONFLICT, f"Raportul nr. {ir.number} există deja — bifați „înlocuiește”")
            db.delete(old)
            db.flush()
        rep = DonorReport(organization_id=ctx.organization_id, grant_id=g.id, number=ir.number, period_start=ir.period_start,
                          period_end=ir.period_end, report_date=ir.report_date, status="sent")  # fmt: skip
        adv = []
        for a in ir.advances:
            e = {k: a.get(k) for k in service.ADV_FIELDS}
            e["id"] = str(uuid.uuid4())
            for k in ("opening", "paid", "recognized"):
                e[k] = str(Decimal(str(e.get(k) or 0)))
            e["flags"] = a.get("flags") or []
            adv.append(e)
        rep.settings = {"imported": True, "source_file": name, "advances": adv}
        if data is not None:
            rep.template, rep.template_name = data, name
        db.add(rep)
        db.flush()
        for i, r in enumerate(ir.rows):
            db.add(DonorReportRow(report_id=rep.id, budget_line_id=r.budget_line_id if r.budget_line_id in lines else None, position=i,
                                  pay_date=r.pay_date, pay_doc=r.pay_doc, docs_text=r.docs_text, payee=r.payee, description=r.description,
                                  amount_mdl=service.q2(r.amount_mdl), rate=r.rate if (g.currency or "MDL").upper() != "MDL" else Decimal(1),
                                  tranche_no=r.tranche_no, kind="imported", edited=True, excluded=False, flags=[]))  # fmt: skip
        made.append(rep)
    db.flush()
    from app.donor_reports.staff_link import link_staff

    rows = list(db.scalars(select(DonorReportRow).where(DonorReportRow.report_id.in_([r.id for r in made]))))
    staff = link_staff(db, ctx.organization_id, g, rows)
    from app.grants.tranche_link import rates_from_report

    rated = rates_from_report(db, g, rows)
    write_audit(db, action="import", entity="donor_reports", entity_id=g.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"reports": [r.number for r in made], "file": name})  # fmt: skip
    db.commit()
    return {"reports": [{"id": str(r.id), "number": r.number} for r in made], "staff": staff, "tranche_rates": rated}


# ───────────── avansuri acordate și angajamente ─────────────

@router.get("/reports/{report_id}/advances")
def advances_get(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    rep = _report(db, ctx, report_id)
    return {"advances": service.advances(db, rep), "carry": service.carry_advances(db, rep), "suggest": service.suggest_commitments(db, rep)}


class AdvancesIn(BaseModel):
    advances: list[dict]


@router.put("/reports/{report_id}/advances")
def advances_put(report_id: uuid.UUID, body: AdvancesIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    clean = []
    for a in body.advances:
        if a.get("section") not in ("unrecognized", "advance", "commitment"):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Secțiune necunoscută")
        e = {k: a.get(k) for k in service.ADV_FIELDS}
        try:
            for k in ("opening", "paid", "recognized"):
                e[k] = str(Decimal(str(e.get(k) or 0).replace(" ", "").replace(",", ".")))
        except ArithmeticError:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Sumă greșită în tabelul de avansuri") from None
        if e.get("pay_date"):
            try:
                date.fromisoformat(str(e["pay_date"]))
            except ValueError:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Dată greșită în tabelul de avansuri") from None
        e["id"] = str(a.get("id") or uuid.uuid4())
        e["flags"] = []
        clean.append(e)
    rep.settings = {**(rep.settings or {}), "advances": clean}
    db.commit()
    return {"advances": service.advances(db, rep)}


@router.get("/reports/{report_id}")
def report_get(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    return service.report_view(db, _report(db, ctx, report_id))


class ReportPatch(BaseModel):
    period_start: date | None = None
    period_end: date | None = None
    report_date: date | None = None
    status: str | None = Field(default=None, pattern="^(draft|sent|approved)$")
    settings: dict | None = None


@router.patch("/reports/{report_id}")
def report_patch(report_id: uuid.UUID, body: ReportPatch, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    for k in body.model_fields_set:
        setattr(rep, k, getattr(body, k))
    if rep.period_end < rep.period_start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Perioada se termină înainte să înceapă")
    if {"period_start", "period_end"} & body.model_fields_set:
        service.regenerate(db, rep)
    db.commit()
    return service.report_view(db, rep)


@router.delete("/reports/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
def report_delete(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> None:
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    db.delete(rep)
    db.commit()


@router.post("/reports/{report_id}/regenerate")
def report_regenerate(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Preia din nou plățile din contabilitate; ce ați schimbat de mână rămâne."""
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    stats = service.regenerate(db, rep)
    db.commit()
    return {**service.report_view(db, rep), "stats": stats}


class RowIn(BaseModel):
    budget_line_id: uuid.UUID | None = None
    pay_date: date | None = None
    pay_doc: str | None = Field(default=None, max_length=100)
    docs_text: str | None = Field(default=None, max_length=2000)
    payee: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=2000)
    amount_mdl: Decimal | None = None
    rate: Decimal | None = Field(default=None, gt=0)
    tranche_no: int | None = Field(default=None, ge=1, le=99)  # tranșa aleasă de mână; gol = automat (în ordinea tranșelor)
    excluded: bool | None = None
    reset: bool = False


@router.post("/reports/{report_id}/rows")
def row_add(report_id: uuid.UUID, body: RowIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    _check_line(db, rep, body.budget_line_id)
    n = db.scalar(select(func.max(DonorReportRow.position)).where(DonorReportRow.report_id == rep.id)) or 0
    db.add(DonorReportRow(report_id=rep.id, position=n + 1, kind="manual", edited=True, excluded=False,
                          **{k: getattr(body, k) for k in service.EDITABLE if k != "amount_mdl"}, amount_mdl=body.amount_mdl or Decimal(0),
                          tranche_no=body.tranche_no, rate_mode="rate" if body.rate else "tranche" if body.tranche_no else None))  # fmt: skip
    db.flush()
    if not body.rate:
        service.rerate(db, rep)
    db.commit()
    return service.report_view(db, rep)


def _check_line(db: Session, rep: DonorReport, line_id: uuid.UUID | None) -> None:
    if line_id and db.scalar(select(BudgetLine.id).where(BudgetLine.id == line_id, BudgetLine.grant_id == rep.grant_id)) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Linia nu aparține proiectului")


class RowsPatch(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=2000)
    changes: RowIn


@router.patch("/rows")
def rows_patch(body: RowsPatch, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Schimbă unul sau mai multe rânduri (de ex. linia de buget pentru toate cele bifate). `reset` = ca programul."""
    ctx.require(POSTING_ROLES)
    rep = None
    rate_touched = False
    for rid in body.ids:
        row, r = _row(db, ctx, rid)
        if rep is not None and r.id != rep.id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Rândurile sunt din rapoarte diferite")
        rep = r
        ch = body.changes
        if ch.reset:
            row.edited, row.rate_mode = False, None
            continue
        if "tranche_no" in ch.model_fields_set:  # tranșa aleasă: cursul o urmează; gol = înapoi la automat
            row.tranche_no, row.rate_mode = ch.tranche_no, "tranche" if ch.tranche_no else None
            rate_touched = True
        if "rate" in ch.model_fields_set:  # cursul scris de mână; gol = cursul tranșei
            row.rate_mode = "rate" if ch.rate else ("tranche" if row.tranche_no and row.rate_mode == "tranche" else None)
            rate_touched = True
        if "budget_line_id" in ch.model_fields_set:
            _check_line(db, rep, ch.budget_line_id)
        touched = False
        for k in service.EDITABLE:
            if k in ch.model_fields_set:
                setattr(row, k, getattr(ch, k) if k != "amount_mdl" else (ch.amount_mdl or Decimal(0)))
                touched = True
        if "excluded" in ch.model_fields_set:
            row.excluded = bool(ch.excluded)
        if touched:
            row.edited = True
            row.flags = [f for f in (row.flags or []) if f.get("field") not in ch.model_fields_set]
    if body.changes.reset:
        service.regenerate(db, rep)
    elif rate_touched or "amount_mdl" in body.changes.model_fields_set:
        db.flush()
        service.rerate(db, rep)
    db.commit()
    return service.report_view(db, rep)


@router.delete("/rows/{row_id}")
def row_delete(row_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Rândul adăugat de mână se șterge; cel venit din contabilitate se scoate din raport (se poate readuce)."""
    ctx.require(POSTING_ROLES)
    row, rep = _row(db, ctx, row_id)
    if row.source_key:
        row.excluded = True
    else:
        db.delete(row)
    db.commit()
    return service.report_view(db, rep)


# ───────────── formularul finanțatorului și exportul ─────────────

@router.put("/reports/{report_id}/template")
def template_upload(report_id: uuid.UUID, body: FileIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    data, name = _bytes(db, ctx, body)
    view = service.report_view(db, rep)
    try:
        info = export.analyze_template(data, view)
    except Exception as exc:  # noqa: BLE001 — fișier care nu e Excel
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Formularul nu se poate citi: {exc.__class__.__name__}") from None
    rep.template, rep.template_name = data, name
    db.commit()
    return {**info, "template_name": name}


@router.get("/reports/{report_id}/template")
def template_info(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    rep = _report(db, ctx, report_id)
    if not rep.template:
        return {"template_name": None}
    return {**export.analyze_template(rep.template, service.report_view(db, rep)), "template_name": rep.template_name}


@router.delete("/reports/{report_id}/template")
def template_remove(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    rep.template, rep.template_name = None, None
    db.commit()
    return {"template_name": None}


def _filled(db: Session, rep: DonorReport, cellmap: dict | None = None) -> tuple[bytes, list[str], str, dict]:
    """Fișierul completat din plăți și avansuri, fără corecturile de mână."""
    view = service.report_view(db, rep)
    g = view["grant"]
    name = folders.safe(f"Raport {rep.number} {g['code']}", 60) + ".xlsx"
    if rep.template:
        try:
            data, notes = export.fill_template(rep.template, view, cellmap)
            return data, notes, name, view
        except ValueError as exc:
            if cellmap is not None:
                cellmap.clear()
            return export.own_workbook(view, cellmap), [f"{exc} — am făcut raportul în forma programului."], name, view
    return export.own_workbook(view, cellmap), [], name, view


def _xlsx(db: Session, rep: DonorReport, cellmap: dict | None = None, touched: set | None = None) -> tuple[bytes, list[str], str]:
    """Fișierul raportului cum pleacă: completat + corecturile de mână. Același pentru previzualizare, descărcare, mape, arhivă."""
    cellmap = {} if cellmap is None else cellmap
    data, notes, name, _ = _filled(db, rep, cellmap)
    cells = (rep.settings or {}).get("cells") or []
    if cells:
        data, done = sheet.apply_overrides(data, cells, cellmap)
        if touched is not None:
            touched |= done
        if len(done) < len(cells):
            notes.append(f"{len(cells) - len(done)} corecturi de mână nu și-au mai găsit locul în foaie (s-a schimbat formularul sau plata).")
    return data, notes, name


@router.get("/reports/{report_id}/export")
def report_export(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    rep = _report(db, ctx, report_id)
    data, notes, name = _xlsx(db, rep)
    from urllib.parse import quote

    return Response(data, media_type=XLSX, headers={
        "Content-Disposition": f"attachment; filename=\"raport.xlsx\"; filename*=UTF-8''{quote(name)}",
        "X-Notes": quote(" | ".join(notes))[:4000]})  # fmt: skip


@router.get("/reports/{report_id}/export-notes")
def report_export_notes(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    rep = _report(db, ctx, report_id)
    _, notes, name = _xlsx(db, rep)
    return {"notes": notes, "file_name": name}


@router.get("/reports/{report_id}/preview")
def report_preview(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Cum arată fișierul Excel completat (foile acestui raport), înainte de descărcare."""
    rep = _report(db, ctx, report_id)
    cellmap: dict = {}
    touched: set = set()
    data, notes, name = _xlsx(db, rep, cellmap, touched)
    return {"file_name": name, "notes": notes, "locked": service.locked(rep),
            "sheets": export.preview(data, service.report_view(db, rep), cellmap=cellmap, touched=touched)}


class CellEdit(BaseModel):
    sheet: str
    r: int = Field(ge=1, le=5000)
    c: int = Field(ge=1, le=200)
    v: str | None = None
    s: str | None = None  # „row:<id>:<câmp>” / „adv:<id>:<câmp>”: celula plății, oriunde s-ar afla acum rândul ei
    anchor: dict | None = None  # locul corecturii din foaia Google (din momentul trimiterii), nu rândul de acum
    revert: bool = False  # celula corectată de mână → înapoi cum o completează programul (formula)


class CellsIn(BaseModel):
    edits: list[CellEdit] = Field(default_factory=list, max_length=2000)
    restore: list[dict] = Field(default_factory=list, max_length=2000)  # „Anulează”: ce a întors salvarea precedentă
    unlock: bool = False  # raport trimis / preluat: se schimbă doar dacă omul o cere anume


_ROW_STATE = ("pay_date", "pay_doc", "docs_text", "payee", "description", "amount_mdl", "rate", "rate_mode", "tranche_no", "edited", "flags")


def _row_state(row: DonorReportRow) -> dict:
    out = {}
    for k in _ROW_STATE:
        v = getattr(row, k)
        out[k] = v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v
    return out


def _set_row_state(row: DonorReportRow, st: dict) -> None:
    for k in _ROW_STATE:
        if k not in st:
            continue
        v = st[k]
        if k == "pay_date":
            v = date.fromisoformat(v) if v else None
        elif k in ("amount_mdl", "rate"):
            v = Decimal(v) if v not in (None, "") else (Decimal(0) if k == "amount_mdl" else None)
        setattr(row, k, v)


def _apply_cells(db: Session, rep: DonorReport, body: CellsIn) -> list[dict]:
    """Scrie celulele; întoarce ce trebuie trimis înapoi la „Anulează” (starea dinainte a plăților, avansurilor, corecturilor)."""
    import openpyxl

    cellmap: dict = {}
    wb = None
    need = any(not (e.s and e.s.count(":") == 2) or e.revert for e in body.edits)
    if need:  # doar corecturile au nevoie de fișierul completat (locul lor); celula plății se știe după id
        data, _, _, _ = _filled(db, rep, cellmap)
        wb = openpyxl.load_workbook(io.BytesIO(data))
    st = rep.settings or {}
    cells = list(st.get("cells") or [])
    adv = [dict(a) for a in st.get("advances") or []]
    undo: list[dict] = []
    seen_rows: set = set()
    seen_adv: set = set()
    rate_changed = False
    tables: dict = {}

    def keep_row(row: DonorReportRow) -> None:
        if row.id not in seen_rows:
            seen_rows.add(row.id)
            undo.append({"kind": "row", "id": str(row.id), "state": _row_state(row)})

    def keep_adv(a: dict) -> None:
        if a["id"] not in seen_adv:
            seen_adv.add(a["id"])
            undo.append({"kind": "adv", "id": a["id"], "entry": dict(a)})

    for x in body.restore:  # „Anulează”: starea întoarsă de salvarea precedentă, după id
        if x.get("kind") == "row":
            row = db.get(DonorReportRow, uuid.UUID(x["id"]))
            if row is None or row.report_id != rep.id:
                continue
            keep_row(row)
            rate_changed = rate_changed or row.rate != (Decimal(x["state"]["rate"]) if x["state"].get("rate") else None) \
                or row.amount_mdl != Decimal(x["state"].get("amount_mdl") or 0) or row.tranche_no != x["state"].get("tranche_no")
            _set_row_state(row, x["state"])
        elif x.get("kind") == "adv":
            hit = next((a for a in adv if str(a.get("id")) == x["id"]), None)
            if hit is not None:
                keep_adv(hit)
                hit.clear()
                hit.update(x["entry"])
        elif x.get("kind") == "cell":
            key = x["key"]
            old = [o for o in cells if o.get("sheet") == key["sheet"] and o.get("c") == key["c"] and sheet.same_anchor(o, key)]
            undo.append({"kind": "cell", "key": key, "entry": old[0] if old else None})
            cells = [o for o in cells if o not in old]
            if x.get("entry"):
                cells.append(x["entry"])

    for e in body.edits:
        if wb is not None and e.sheet not in wb.sheetnames:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Foaia „{e.sheet}” nu e în raport")
        src = cellmap.get((e.sheet, e.r))
        field = src["cols"].get(e.c) if src else None
        target = ("row" if "row" in src else "adv", src.get("row") or src.get("adv")) if field else None
        if e.s and e.s.count(":") == 2:  # celula plății trimisă după id: rândul ei de acum, nu numărul vechi de rând
            kind, ident, fld = e.s.split(":")
            if kind in ("row", "adv") and fld in (sheet.ROW_FIELDS if kind == "row" else sheet.ADV_FIELDS):
                target, field = (kind, ident), fld
        if field and target and not e.revert:
            try:
                val = sheet.field_value(field, e.v)
            except ValueError as exc:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{e.sheet}!{_a1(e.r, e.c)}: {exc}") from None
            if target[0] == "row":
                try:
                    row = db.get(DonorReportRow, uuid.UUID(target[1]))
                except ValueError:
                    row = None
                if row is None or row.report_id != rep.id:
                    raise HTTPException(status.HTTP_409_CONFLICT, "Plata nu mai e în raport — reîncărcați foaia")
                keep_row(row)
                if field == "rate":
                    row.rate = val
                    row.rate_mode = "rate" if val else None
                    rate_changed = True
                else:
                    setattr(row, field, val if field != "amount_mdl" else (val or Decimal(0)))
                    rate_changed = rate_changed or field == "amount_mdl"
                row.edited = True
                row.flags = [f for f in (row.flags or []) if f.get("field") != field]
                continue
            hit = next((a for a in adv if str(a.get("id")) == target[1]), None)
            if hit is not None:
                keep_adv(hit)
                hit[field] = val.isoformat() if hasattr(val, "isoformat") else (str(val) if isinstance(val, Decimal) else val)
                continue
        if wb is None:  # câmp necunoscut în „s”: se tratează ca o corectură
            data, _, _, _ = _filled(db, rep, cellmap)
            wb = openpyxl.load_workbook(io.BytesIO(data))
            if e.sheet not in wb.sheetnames:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Foaia „{e.sheet}” nu e în raport")
        ws = wb[e.sheet]
        if e.sheet not in tables:
            tables[e.sheet] = sheet.anchors(ws)
        r, c = e.r, e.c
        if r <= ws.max_row:
            r, c = sheet._top_left(ws, r, c)
        if e.anchor and ({"k", "occ", "off"} <= set(e.anchor) or "row" in e.anchor or "adv" in e.anchor):
            key = {"sheet": e.sheet, "c": c, **{k: e.anchor[k] for k in ("k", "occ", "off", "row", "adv") if k in e.anchor}}
        else:
            key = {"sheet": e.sheet, "c": c, **sheet.anchor_at(ws, r, cellmap, tables[e.sheet])}
        old = [o for o in cells if o.get("sheet") == e.sheet and o.get("c") == c and sheet.same_anchor(o, key)]
        undo.append({"kind": "cell", "key": key, "entry": old[0] if old else None})
        cells = [o for o in cells if o not in old]
        if not e.revert:
            cells.append({**key, "v": e.v, "was": sheet.as_text(ws.cell(r, c).value) if r <= ws.max_row else ""})
    rep.settings = {**st, "cells": cells, **({"advances": adv} if seen_adv else {})}
    if rate_changed and not service.locked(rep):  # raportul trimis: se schimbă doar plata atinsă, nu se recalculează tot
        db.flush()
        service.rerate(db, rep)
    return undo


@router.put("/reports/{report_id}/cells")
def report_cells(report_id: uuid.UUID, body: CellsIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Celulele schimbate în foaia raportului. Celula unei plăți sau a unui rând de avans schimbă plata / rândul (totalurile
    se refac peste tot); orice altă celulă rămâne corectură de mână în raport, pusă peste fișier la fiecare completare.
    Răspunsul are și `undo`: trimis înapoi ca `restore`, întoarce totul cum era (după id, nu după rând)."""
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    if service.locked(rep) and not body.unlock:
        raise HTTPException(status.HTTP_409_CONFLICT, "Raportul e trimis sau preluat din formularul depus — deblocați-l ca să-l schimbați")
    if not body.edits and not body.restore:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nicio celulă de schimbat")
    undo = _apply_cells(db, rep, body)
    write_audit(db, action="update", entity="donor_report_cells", entity_id=rep.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"edits": [e.model_dump() for e in body.edits][:50], "restore": len(body.restore), "unlock": body.unlock})  # fmt: skip
    db.commit()
    return {**report_preview(report_id, ctx, db), "undo": undo}


def _drive(db: Session, ctx: OrgContext):
    from app.storage.service import build_backend, get_connection

    conn = get_connection(db, ctx.organization_id, provider="google_drive")
    if conn is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Legați întâi Google Drive (Administrare → Arhivă și Google Drive)")
    be = build_backend(conn)
    if not hasattr(be, "to_sheet"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Arhiva legată nu e Google Drive")
    return be


class GSheetIn(BaseModel):
    fresh: bool = False  # foaia Google primește din nou fișierul din program (ce nu s-a preluat de acolo se pierde)


@router.post("/reports/{report_id}/gsheet")
def report_gsheet(report_id: uuid.UUID, body: GSheetIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Raportul ca foaie Google în Drive-ul organizației: se lucrează în ea din program (sau în fila Google), apoi se preiau
    modificările. Fără `fresh`, foaia deja făcută rămâne cum e."""
    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    gs = (rep.settings or {}).get("gsheet") or {}
    if gs.get("id") and not body.fresh:
        return {k: gs[k] for k in ("id", "url", "at")}
    return _push_gsheet(db, ctx, rep)


def _push_gsheet(db: Session, ctx: OrgContext, rep: DonorReport) -> dict:
    from app.storage.base import StorageError

    gs = (rep.settings or {}).get("gsheet") or {}
    cellmap: dict = {}
    data, _, name = _xlsx(db, rep, cellmap)
    g = db.get(Grant, rep.grant_id)
    try:
        be = _drive(db, ctx)
        res = None
        if gs.get("id"):
            try:
                res = be.replace_sheet(gs["id"], data)
            except StorageError:  # foaia a fost ștearsă din Drive: se face alta
                res = None
        if res is None:
            res = be.to_sheet(["Rapoarte finanțator", folders.safe(g.code, 40)], name[:-5], data)
        try:  # ce e acum în Google (Google poate rescrie formulele): de aici se văd apoi modificările
            sent = be.export_xlsx(res["id"])
        except StorageError:
            sent = data
    except StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    gs = {"id": res["id"], "url": res.get("webViewLink") or f"https://docs.google.com/spreadsheets/d/{res['id']}/edit",
          "at": date.today().isoformat()}  # fmt: skip
    names = [s_["name"] for s_ in export.preview(data, service.report_view(db, rep), max_rows=1, max_cols=1)]
    smap: dict = {}
    for (sh, r), src in cellmap.items():  # de unde venea fiecare celulă când s-a trimis
        kind, ident = ("row", src["row"]) if "row" in src else ("adv", src["adv"])
        for c, fld in src["cols"].items():
            smap.setdefault(sh, {})[f"{r}:{c}"] = f"{kind}:{ident}:{fld}"
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data))
    anch: dict = {}
    for nm in names:
        if nm in wb.sheetnames:
            ws = wb[nm]
            t = sheet.anchors(ws)
            anch[nm] = {str(r): sheet.anchor_at(ws, r, cellmap, t) for r in range(1, min(ws.max_row, 600) + 1)}
    rep.settings = {**(rep.settings or {}), "gsheet": {**gs, "base": sheet.snapshot(sent, names), "map": smap, "anch": anch}}
    write_audit(db, action="export", entity="donor_reports", entity_id=rep.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"gsheet": gs["id"]})  # fmt: skip
    db.commit()
    return gs


@router.get("/reports/{report_id}/gsheet/changes")
def report_gsheet_changes(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Ce s-a schimbat în foaia Google față de ce i s-a trimis; se preiau cu /gsheet/apply (după ce omul le vede)."""
    from app.storage.base import StorageError

    rep = _report(db, ctx, report_id)
    gs = (rep.settings or {}).get("gsheet") or {}
    if not gs.get("id"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Raportul nu are încă foaie Google")
    try:
        theirs = _drive(db, ctx).export_xlsx(gs["id"])
    except StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    out, shifted = sheet.diff(gs.get("base") or {}, theirs)
    smap = gs.get("map") or {}
    for x in out:
        src = smap.get(x["sheet"], {}).get(f"{x['r']}:{x['c']}")
        x["s"] = src
        x["anchor"] = (gs.get("anch") or {}).get(x["sheet"], {}).get(str(x["r"]))
        x["kind"] = ("plata" if src.startswith("row:") else "avans") if src else "corectura"
        x["a1"] = _a1(x["r"], x["c"])
    return {"changes": out[:2000], "more": max(len(out) - 2000, 0), "shifted": shifted}


@router.post("/reports/{report_id}/gsheet/apply")
def report_gsheet_apply(report_id: uuid.UUID, body: CellsIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Preia în program modificările alese din foaia Google, apoi foaia Google primește raportul refăcut (totaluri, plăți)."""
    res = report_cells(report_id, body, ctx, db)
    rep = _report(db, ctx, report_id)
    gs = _push_gsheet(db, ctx, rep)
    return {**res, "gsheet": gs}


def _a1(r: int, c: int) -> str:
    from openpyxl.utils import get_column_letter

    return f"{get_column_letter(c)}{r}"


# ───────────── documentele confirmative ─────────────

@router.get("/reports/{report_id}/folders")
def report_folders(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    rep = _report(db, ctx, report_id)
    items = folders.tree(db, rep)
    return {"root": folders.root_name(rep), "items": items, "missing": sum(1 for i in items if i.get("missing"))}


@router.get("/reports/{report_id}/archive.zip")
def report_zip(report_id: uuid.UUID, with_excel: bool = True, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    rep = _report(db, ctx, report_id)
    extra = {}
    if with_excel:
        data, _, name = _xlsx(db, rep)
        extra[name] = data
    blob, _ = folders.to_zip(db, rep, extra)
    from urllib.parse import quote

    return Response(blob, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename=\"raport.zip\"; filename*=UTF-8''{quote(folders.root_name(rep))}.zip"})  # fmt: skip


@router.post("/reports/{report_id}/archive")
def report_archive(report_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Mapele raportului în stocarea organizației (Google Drive sau mapa de pe calculator), sub „Rapoarte finanțator”."""
    from app.storage.base import StorageError
    from app.storage.service import build_backend, get_connection

    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    conn = get_connection(db, ctx.organization_id)
    if conn is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Alegeți întâi unde se păstrează documentele (Setări → Arhiva documentelor)")
    try:
        backend = build_backend(conn)
    except StorageError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    g = db.get(Grant, rep.grant_id)
    data, _, name = _xlsx(db, rep)
    base = ["Rapoarte finanțator", folders.safe(f"{g.code} {g.title}", 70)]
    return folders.to_storage(db, rep, backend, {name: data}, base)


class ReportFileIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=250)
    content_base64: str | None = None
    drive_file_id: str | None = None
    row_id: uuid.UUID | None = None
    budget_line_id: uuid.UUID | None = None


@router.post("/reports/{report_id}/files")
def report_file_add(report_id: uuid.UUID, body: ReportFileIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    """Un fișier în plus: la un rând (de ex. aprobarea machetei), la o linie sau în „0. Documente adiționale”."""
    import mimetypes

    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    data, name = _bytes(db, ctx, FileIn(file_name=body.file_name, content_base64=body.content_base64, drive_file_id=body.drive_file_id))
    if body.row_id:
        row, r = _row(db, ctx, body.row_id)
        if r.id != rep.id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Rândul e din alt raport")
    _check_line(db, rep, body.budget_line_id)
    db.add(DonorReportFile(report_id=rep.id, row_id=body.row_id, budget_line_id=body.budget_line_id, file_name=name,
                           mime_type=mimetypes.guess_type(name)[0], content=data))  # fmt: skip
    db.commit()
    return service.report_view(db, rep)


@router.delete("/files/{file_id}")
def report_file_delete(file_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    f = db.get(DonorReportFile, file_id)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fișierul nu a fost găsit")
    rep = _report(db, ctx, f.report_id)
    db.delete(f)
    db.commit()
    return service.report_view(db, rep)


@router.get("/files/{file_id}")
def report_file_get(file_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    f = db.get(DonorReportFile, file_id)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Fișierul nu a fost găsit")
    _report(db, ctx, f.report_id)
    return Response(f.content, media_type=f.mime_type or "application/octet-stream")


@router.get("/documents/{document_id}/original")
def doc_original(document_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> Response:
    """Originalul unui document confirmativ, pentru previzualizare în raport."""
    from app.documents.models import Document

    doc = db.get(Document, document_id)
    if doc is None or doc.organization_id != ctx.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu a fost găsit")
    data, mime, _ = folders.original(db, document_id)
    if data is None:
        copy = folders.payment_order_pdf(db, document_id)  # ordinul fără original: copia din datele programului (scrie pe ea)
        if copy is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Documentul nu are original în program")
        return Response(copy, media_type="application/pdf", headers={"X-Generated": "1"})
    return Response(data, media_type=mime or "application/octet-stream")



# ───────────── repartizarea cheltuielilor după raport ─────────────

@router.get("/reports/{report_id}/ledger")
def ledger_plan(report_id: uuid.UUID, since: date | None = None, ctx: OrgContext = Depends(get_org_context),
                db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Ce se mută în contabilitate după raport (propunere; nu scrie nimic)."""
    from app.donor_reports.ledger_apply import plan

    res = plan(db, ctx.organization_id, _report(db, ctx, report_id), since)
    res.pop("_moves", None), res.pop("_found", None)
    res["document_id"] = str(res["document_id"]) if res["document_id"] else None
    return res


@router.post("/reports/{report_id}/ledger")
def ledger_apply_post(report_id: uuid.UUID, since: date | None = None, ctx: OrgContext = Depends(get_org_context),
                      db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Înregistrează repartizarea (documentul „Repartizare după raportul finanțatorului”, refăcut la fiecare aplicare)."""
    from app.donor_reports.ledger_apply import apply
    from app.posting.engine import PostingError

    ctx.require(POSTING_ROLES)
    rep = _report(db, ctx, report_id)
    try:
        res = apply(db, ctx.organization_id, rep, ctx.user.id, since)
    except PostingError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    write_audit(db, action="post", entity="donor_reports", entity_id=rep.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"ledger_moves": len(res["moves"]), "exceptions": len(res["exceptions"])})  # fmt: skip
    db.commit()
    res["document_id"] = str(res["document_id"]) if res["document_id"] else None
    return res


@router.get("/grants/{grant_id}/after-end")
def after_end_plan(grant_id: uuid.UUID, since: date | None = None, ctx: OrgContext = Depends(get_org_context),
                   db: Session = Depends(get_db)) -> dict:  # fmt: skip
    """Cheltuielile ținute pe proiect după sfârșitul lui → proiectul contului din care s-au plătit (propunere)."""
    from app.donor_reports.ledger_apply import plan_after_end

    res = plan_after_end(db, ctx.organization_id, _grant(db, ctx, grant_id), since)
    res.pop("_moves", None), res.pop("_number", None)
    res["document_id"] = str(res["document_id"]) if res.get("document_id") else None
    return res


@router.post("/grants/{grant_id}/after-end")
def after_end_apply(grant_id: uuid.UUID, since: date | None = None, ctx: OrgContext = Depends(get_org_context),
                    db: Session = Depends(get_db)) -> dict:  # fmt: skip
    from app.donor_reports.ledger_apply import apply_after_end
    from app.posting.engine import PostingError

    ctx.require(POSTING_ROLES)
    g = _grant(db, ctx, grant_id)
    try:
        res = apply_after_end(db, ctx.organization_id, g, ctx.user.id, since)
    except PostingError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    write_audit(db, action="post", entity="grants", entity_id=g.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"after_end_moves": len(res["moves"])})  # fmt: skip
    db.commit()
    res["document_id"] = str(res["document_id"]) if res.get("document_id") else None
    return res
