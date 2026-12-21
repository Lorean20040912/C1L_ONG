"""Sarcinile contabilului: calendarul obligațiilor fiscale (rapoarte și plăți) cu stare și marcaj „făcut”.

Termenele sunt calculate din catalogul de mai jos (perioadă încheiată → ziua termenului); starea „făcut”
vine din marcajul contabilului (`obligation_marks`) sau, pentru formulare, din raportul depus (`tax_reports`).
Sarcinile proprii (`tasks`) cu termen în fereastră se afișează alături.
"""

import calendar
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core.db import get_db
from app.documents.models import Document
from app.l7.models import ObligationMark
from app.features.service import active_features
from app.localtax.models import LocalTaxObject
from app.payroll.models import Contract, IndividualPayment, Person
from app.regulated.models import ReportForm, ReportStatus, TaxReport
from app.tasks.models import Task
from app.workspaces.models import Organization

router = APIRouter(prefix="/organizations/{organization_id}/accountant", tags=["sarcinile contabilului"])


@dataclass(frozen=True)
class Obligation:
    code: str
    title: str
    kind: str  # report | payment
    periodicity: str  # month | quarter | year
    due: str  # day:25 = ziua 25 a lunii următoare; year:MM-DD
    link: str | None = None
    vat_only: bool = False
    ngo_only: bool = False
    local_tax_only: bool = False  # doar organizațiile cu obiecte impozabile în registrul taxelor locale
    payroll_only: bool = False  # doar cu salariați / plăți către persoane fizice
    entities: tuple[str, ...] = ()  # doar aceste forme juridice (gol = toate)
    double_entry_only: bool = False  # situațiile financiare nu se întocmesc în partidă simplă


CATALOG = [
    Obligation("IPC21", "Declarația IPC21 (impozit pe venit, CNAS, CNAM)", "report", "month", "day:25", "IPC21", payroll_only=True),
    Obligation("IRM19", "IRM19 — angajările lunii", "report", "month", "day:25", "IRM19", payroll_only=True),
    Obligation("PAY-SAL", "Plata impozitului pe venit și a contribuțiilor (CNAS, CNAM)", "payment", "month", "day:25", "Stat de plată", payroll_only=True),
    Obligation("TVA12", "Decont TVA (TVA12) și plata TVA", "report", "month", "day:25", "TVA12", vat_only=True),
    Obligation("5-CON", "5-CON — consumurile și cheltuielile ONG", "report", "quarter", "day:25", "5-CON", ngo_only=True),
    Obligation("ONG17", "ONG17 — declarația organizației necomerciale", "report", "year", "year:03-25", "ONG17", ngo_only=True),
    Obligation("TAXE-LOC-1", "Impozit pe bunuri imobiliare — rata 1 (termen de confirmat)", "payment", "year", "same:07-15", "Impozit pe bunuri imobiliare", local_tax_only=True),
    Obligation("TAXE-LOC-2", "Impozit pe bunuri imobiliare — rata 2 (termen de confirmat)", "payment", "year", "same:10-15", "Impozit pe bunuri imobiliare", local_tax_only=True),
    Obligation("RSF2", "RSF2 — situațiile financiare anuale", "report", "year", "year:03-31", "RSF2", double_entry_only=True),
    Obligation("UNIF25", "UNIF25 — declarația unificată (ÎI, GȚ)", "report", "year", "year:03-25", "UNIF25", entities=("ii", "gt")),
]
FORM_CODES = {"IPC21", "5-CON", "ONG17"}  # cu raport salvat în `tax_reports`


class ObligationOut(BaseModel):
    key: str
    code: str
    title: str
    kind: str
    period_from: date
    period_to: date
    due_date: date
    status: str
    status_label: str
    days_left: int
    link: str | None
    note: str | None = None
    task_id: uuid.UUID | None = None


class MarkIn(BaseModel):
    code: str
    period_from: date
    done: bool = True
    note: str | None = None


LABELS = {"done": "îndeplinit", "overdue": "restant", "due_soon": "în curând", "upcoming": "viitor"}


def _periods(o: Obligation, lo: date, hi: date):
    """Perioadele al căror termen cade în [lo, hi]."""
    span = {"month": 1, "quarter": 3, "year": 12}[o.periodicity]
    y, m = lo.year - 2, 1
    while date(y, m, 1) <= hi:
        start = date(y, m, 1)
        if (m - 1) % span == 0:
            em, ey = m + span - 1, y
            end = date(ey, em, calendar.monthrange(ey, em)[1])
            kind, _, val = o.due.partition(":")
            if kind == "same":
                mm, dd = (int(x) for x in val.split("-"))
                due = date(end.year, mm, dd)
            elif kind == "year":
                mm, dd = (int(x) for x in val.split("-"))
                due = date(end.year + 1, mm, dd)
            else:
                due = (end + timedelta(days=1)).replace(day=int(val))
            if lo <= due <= hi:
                yield start, end, due
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


@router.get("/obligations", response_model=list[ObligationOut])
def obligations(
    date_from: date | None = None, date_to: date | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db),
) -> list[ObligationOut]:
    today = date.today()
    lo = date_from or today.replace(day=1) - timedelta(days=30)
    hi = date_to or today + timedelta(days=60)
    if hi < lo or (hi - lo).days > 800:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fereastra de timp nu este validă (cel mult ~2 ani)")
    org = db.get(Organization, ctx.organization_id)
    is_ngo = org.entity_type.value.startswith("ngo")
    marks = {(m.code, m.period_from): m for m in db.scalars(select(ObligationMark).where(ObligationMark.organization_id == ctx.organization_id))}
    submitted = set(
        db.execute(
            select(ReportForm.code, TaxReport.period_from)
            .join(TaxReport, TaxReport.form_id == ReportForm.id)
            .where(TaxReport.organization_id == ctx.organization_id, TaxReport.status == ReportStatus.submitted)
        ).all()
    )
    has_local_tax = db.scalar(select(LocalTaxObject.id).where(LocalTaxObject.organization_id == ctx.organization_id, LocalTaxObject.is_active.is_(True)).limit(1)) is not None
    # fără salariați și fără plăți către persoane fizice nu sunt IPC21 / IRM19 / plata contribuțiilor
    active_codes = {f.code for f in active_features(db, ctx.organization_id, today)}
    single_entry = "single_entry" in active_codes
    has_payroll = (
        "payroll" in active_codes
        or db.scalar(select(Contract.id).join(Person, Person.id == Contract.person_id).where(Person.organization_id == ctx.organization_id).limit(1)) is not None
        or db.scalar(select(IndividualPayment.id).join(Person, Person.id == IndividualPayment.person_id).where(Person.organization_id == ctx.organization_id).limit(1)) is not None
    )
    # activitatea începe cu primul document înregistrat: lunile dinainte nu au obligații (fără documente — fără filtru)
    first = db.scalar(select(func.min(Document.doc_date)).where(Document.organization_id == ctx.organization_id, Document.is_posted.is_(True)))
    out: list[ObligationOut] = []
    for o in CATALOG:
        if o.vat_only and not (org and org.vat_payer_from):
            continue
        if o.ngo_only and not is_ngo:
            continue
        if o.local_tax_only and not has_local_tax:
            continue
        if o.payroll_only and not has_payroll:
            continue
        if o.entities and org.entity_type.value not in o.entities:
            continue
        if o.double_entry_only and single_entry:
            continue
        for p_from, p_to, due in _periods(o, lo, hi):
            if first is not None and p_to < first:
                continue
            mark = marks.get((o.code, p_from))
            done = mark is not None or (o.code in FORM_CODES and (o.code, p_from) in submitted)
            state = "done" if done else "overdue" if today > due else "due_soon" if (due - today).days <= 7 else "upcoming"
            out.append(ObligationOut(
                key=f"{o.code}:{p_from.isoformat()}", code=o.code, title=o.title, kind=o.kind, period_from=p_from, period_to=p_to, due_date=due,
                status=state, status_label=LABELS[state], days_left=(due - today).days, link=o.link, note=mark.note if mark else None,
            ))  # fmt: skip
    tasks = db.scalars(
        select(Task).where(Task.organization_id == ctx.organization_id, Task.due_date.between(lo, hi), Task.status == "open",
                           or_(Task.is_private.is_not(True), Task.owner_user_id == ctx.user.id))
    )  # fmt: skip
    for t in tasks:
        if t.calendar_id is not None:
            continue  # termenul din calendarul de raportare e deja în catalog
        state = "overdue" if today > t.due_date else "due_soon" if (t.due_date - today).days <= 7 else "upcoming"
        out.append(ObligationOut(
            key=f"task:{t.id}", code="SARCINĂ", title=t.title, kind="task", period_from=t.period or t.due_date, period_to=t.period or t.due_date, due_date=t.due_date,
            status=state, status_label=LABELS[state], days_left=(t.due_date - today).days, link="Sarcini și termene", task_id=t.id,
        ))  # fmt: skip
    return sorted(out, key=lambda x: (x.due_date, x.code))


@router.post("/obligations/mark", response_model=dict)
def mark_obligation(body: MarkIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    if body.code not in {o.code for o in CATALOG}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Obligație necunoscută")
    mark = db.scalar(select(ObligationMark).where(ObligationMark.organization_id == ctx.organization_id, ObligationMark.code == body.code, ObligationMark.period_from == body.period_from))
    if body.done:
        if mark is None:
            mark = ObligationMark(organization_id=ctx.organization_id, code=body.code, period_from=body.period_from, done_by=ctx.user.id)
            db.add(mark)
        mark.note = body.note
    elif mark is not None:
        db.delete(mark)
    write_audit(db, action="done" if body.done else "reopen", entity="obligation_marks", organization_id=ctx.organization_id, user_id=ctx.user.id,
                new_values={"code": body.code, "period_from": str(body.period_from)})  # fmt: skip
    db.commit()
    return {"code": body.code, "period_from": body.period_from.isoformat(), "done": body.done}
