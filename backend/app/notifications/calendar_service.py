"""Calendarul termenelor: evenimente periodice (depunere, plată, verificare, salariu) și zile nelucrătoare.

Regula termenului: dacă ultima zi cade într-o zi nelucrătoare (sâmbătă, duminică, sărbătoare), termenul expiră în
prima zi lucrătoare următoare — Codul fiscal al RM, art. 129 pct. 8 („termenul de stingere a obligației fiscale”).
"""

import calendar as cal
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.holidays import is_holiday
from app.notifications.models import CalendarEvent, CalendarEventType, Holiday
from app.posting.models import EntryLine
from app.regulated.models import ReportForm, ReportingCalendar, TaxReport
from app.regulated.service import _periods, period_bounds, sync_calendar
from app.workspaces.models import Organization

WINDOW_PAST = 60
WINDOW_FUTURE = 90


def holiday_map(db: Session, organization_id: uuid.UUID) -> dict[date, bool]:
    """ziua → lucrătoare? Rândurile organizației le înlocuiesc pe cele standard."""
    rows = db.execute(
        select(Holiday.day, Holiday.is_working, Holiday.organization_id).where(
            or_(Holiday.organization_id.is_(None), Holiday.organization_id == organization_id)
        )
    ).all()
    out: dict[date, bool] = {}
    for day, working, org in sorted(rows, key=lambda r: r[2] is not None):  # standard întâi, organizația deasupra
        out[day] = working
    return out


def is_working_day(d: date, hmap: dict[date, bool]) -> bool:
    return hmap[d] if d in hmap else (d.weekday() < 5 and not is_holiday(d))


def effective_due(d: date, hmap: dict[date, bool], back: bool = False) -> date:
    """Prima zi lucrătoare de la `d` încoace (sau, cu `back`, ultima zi lucrătoare de dinainte)."""
    for _ in range(31):  # o limită de siguranță față de un calendar stricat
        if is_working_day(d, hmap):
            break
        d += timedelta(days=-1 if back else 1)
    return d


def org_regimes(db: Session, organization_id: uuid.UUID, today: date) -> set[str]:
    """Regimul fiscal din Politica contabilă: rezident IT Park, IMM 4% (`tax_regime = imm4`) sau general."""
    from app.posting.rules import policy_in_force

    policy = policy_in_force(db, organization_id, today)
    s = (policy.settings or {}) if policy else {}
    if s.get("it_park_resident"):
        return {"it_park"}
    return {"imm4"} if s.get("tax_regime") == "imm4" else {"general"}


def resolve_types(db: Session, organization_id: uuid.UUID) -> list[CalendarEventType]:
    """Tipurile active ale organizației: cele proprii înlocuiesc tipurile standard cu același cod."""
    rows = db.scalars(
        select(CalendarEventType).where(
            or_(CalendarEventType.organization_id.is_(None), CalendarEventType.organization_id == organization_id)
        )
    ).all()
    by_code: dict[str, CalendarEventType] = {}
    for t in sorted(rows, key=lambda t: t.organization_id is not None):
        by_code[t.code] = t
    return sorted((t for t in by_code.values() if t.is_active), key=lambda t: t.code)


def rule_due_date(t: CalendarEventType, period_to: date) -> date:
    month0 = period_to.month - 1 + t.due_month_offset
    year, month = period_to.year + month0 // 12, month0 % 12 + 1
    return date(year, month, min(max(t.due_day, 1), cal.monthrange(year, month)[1]))


_PAYROLL_TYPES = {"IPC21", "PLATA_IMPOZIT_VENIT", "PLATA_CNAS", "PLATA_CNAM", "IALS21", "NOTA_VENIT"}
_DOUBLE_ENTRY_TYPES = {"RSF2", "SITUATII_FIN"}
_LOCAL_TAX_TYPES = {"BIJ17", "TL13"}
_ENTITY_TYPES = {"UNIF25": ("ii", "gt")}


def not_applicable(db: Session, org: Organization, today: date) -> set[str]:
    """Tipurile care nu privesc organizația: fără salariați — fără IPC21 și plăți salariale; neplătitor — fără TVA12;
    partidă simplă — fără situații financiare; fără bunuri impozabile — fără BIJ17 / TL13; UNIF25 doar ÎI / GȚ."""
    from app.features.service import active_features, has_payroll
    from app.localtax.models import LocalTaxObject

    codes = {f.code for f in active_features(db, org.id, today)}
    skip: set[str] = set()
    if not has_payroll(db, org.id, today):
        skip |= _PAYROLL_TYPES
    if not ("vat" in codes or (org.vat_payer_from and org.vat_payer_from <= today)):
        skip.add("TVA12")
    if "single_entry" in codes:
        skip |= _DOUBLE_ENTRY_TYPES
    has_local_tax = db.scalar(
        select(LocalTaxObject.id).where(LocalTaxObject.organization_id == org.id, LocalTaxObject.is_active.is_(True)).limit(1)
    )
    if has_local_tax is None:
        skip |= _LOCAL_TAX_TYPES
    skip |= {c for c, ents in _ENTITY_TYPES.items() if org.entity_type.value not in ents}
    return skip


def sync_events(db: Session, org: Organization, today: date) -> None:
    """Materializează evenimentele din fereastra apropiată (o dată pe tip și perioadă)."""
    sync_calendar(db, org, today)
    skip = not_applicable(db, org, today)
    # cele rămase dintr-o stare veche (ex. salariile oprite) și nefăcute dispar
    db.execute(
        delete(CalendarEvent).where(
            CalendarEvent.organization_id == org.id, CalendarEvent.type_code.in_(skip), CalendarEvent.done_at.is_(None)
        )
    )
    lo, hi = today - timedelta(days=WINDOW_PAST), today + timedelta(days=WINDOW_FUTURE)
    form_codes = set(db.scalars(select(ReportForm.code).distinct()).all())
    # ca în calendarul raportărilor: de la crearea organizației sau de la prima înregistrare (istoricul importat)
    first_entry = db.scalar(select(func.min(EntryLine.entry_date)).where(EntryLine.organization_id == org.id))
    created = org.created_at.date() if org.created_at else today
    since = min(d for d in (created, first_entry, today) if d is not None)
    rows_by_form: dict[str, list[tuple[ReportingCalendar, ReportForm]]] = {}
    for row, form in db.execute(
        select(ReportingCalendar, ReportForm)
        .join(ReportForm, ReportForm.id == ReportingCalendar.form_id)
        .where(ReportingCalendar.organization_id == org.id, ReportingCalendar.due_date.between(lo, hi))
    ):
        rows_by_form.setdefault(form.code, []).append((row, form))

    def upsert(t: CalendarEventType, period_from: date, period_to: date, due: date, calendar_id=None) -> None:
        values = dict(
            organization_id=org.id, type_code=t.code, kind=t.kind, title=t.name, periodicity=t.periodicity,
            period_from=period_from, period_to=period_to, due_date=due, cumulative=t.cumulative, form_code=t.form_code,
            link_title=t.link_title, calendar_id=calendar_id, shift_back=bool(t.shift_back),
        )  # fmt: skip
        stmt = insert(CalendarEvent).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["organization_id", "type_code", "period_from"],
            set_={k: values[k] for k in ("kind", "title", "period_to", "due_date", "cumulative", "link_title", "calendar_id", "shift_back")},
        )
        db.execute(stmt)

    regimes = org_regimes(db, org.id, today)
    for t in resolve_types(db, org.id):
        if t.code in skip:
            continue
        if t.regimes and not (set(t.regimes.split(",")) & regimes):
            continue
        if t.form_code and t.form_code in form_codes:
            # termenele formularelor reglementate vin din calendarul raportărilor
            for row, _form in rows_by_form.get(t.form_code, []):
                if row.period_to < since:
                    continue  # perioada s-a încheiat înainte de începutul activității în program
                upsert(t, row.period_from, row.period_to, row.due_date, row.id)
            continue
        if t.periodicity not in ("month", "quarter", "half", "year"):
            continue
        for start in _periods(t.periodicity, today, since):
            end = period_bounds(t.periodicity, start)
            due = rule_due_date(t, end)
            if lo <= due <= hi:
                upsert(t, start, end, due)
    db.flush()


@dataclass
class EventView:
    event: CalendarEvent
    effective: date
    shifted: bool
    state: str  # done | overdue | due_soon | upcoming


def event_views(db: Session, org_id: uuid.UUID, today: date, date_from: date | None = None, date_to: date | None = None) -> list[EventView]:
    hmap = holiday_map(db, org_id)
    stmt = (
        select(CalendarEvent, TaxReport.status)
        .outerjoin(ReportingCalendar, ReportingCalendar.id == CalendarEvent.calendar_id)
        .outerjoin(TaxReport, TaxReport.id == ReportingCalendar.tax_report_id)
        .where(CalendarEvent.organization_id == org_id)
        .order_by(CalendarEvent.due_date, CalendarEvent.type_code)
    )
    out = []
    for ev, report_status in db.execute(stmt):
        eff = effective_due(ev.due_date, hmap, back=bool(ev.shift_back))
        if (date_from and eff < date_from) or (date_to and eff > date_to):
            continue
        done = ev.done_at is not None or (ev.calendar_id is not None and getattr(report_status, "value", report_status) == "submitted")
        state = "done" if done else "overdue" if today > eff else "due_soon" if (eff - today).days <= 7 else "upcoming"
        out.append(EventView(ev, eff, eff != ev.due_date, state))
    return out


_PAYROLL_CODES = {"IPC21", "PLATA_IMPOZIT_VENIT", "PLATA_CNAS", "PLATA_CNAM", "IU17", "SALARIU", "IALS21", "NOTA_VENIT"}


def missing_for(db: Session, org_id: uuid.UUID, type_code: str, period_from: date, period_to: date, cache: dict) -> list[str]:
    """Ce lipsește ca termenul să poată fi închis: documente neînregistrate, extrase nerepartizate,
    salarii necalculate, decizii de verificat (ca „ce lipsește” din Saldo)."""
    from sqlalchemy import func

    from app.autopost.models import PostingDecision
    from app.bank.models import BankImport, BankTransaction
    from app.documents.models import Document
    from app.payroll.models import PayrollEntry, PayrollPeriod

    key = (period_from, period_to)
    if key not in cache:
        base = (Document.organization_id == org_id, Document.doc_date.between(period_from, period_to),
                Document.deletion_mark.isnot(True))  # fmt: skip
        unposted = db.scalar(select(func.count()).select_from(Document).where(*base, Document.is_posted.isnot(True))) or 0
        bank = db.scalar(
            select(func.count()).select_from(BankTransaction).join(BankImport, BankImport.id == BankTransaction.import_id)
            .where(BankImport.organization_id == org_id, BankTransaction.tx_date.between(period_from, period_to),
                   BankTransaction.document_id.is_(None))
        ) or 0  # fmt: skip
        review = db.scalar(
            select(func.count()).select_from(PostingDecision).join(Document, Document.id == PostingDecision.document_id)
            .where(PostingDecision.organization_id == org_id, PostingDecision.needs_review.is_(True),
                   PostingDecision.reviewed_at.is_(None), *base)
        ) or 0  # fmt: skip
        months, d = [], period_from.replace(day=1)
        while d <= period_to:
            has = db.scalar(
                select(func.count()).select_from(PayrollEntry).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                .where(PayrollPeriod.organization_id == org_id, PayrollPeriod.year == d.year, PayrollPeriod.month == d.month)
            )  # fmt: skip
            if not has:
                months.append(f"{d.month:02d}.{d.year}")
            d = (d + timedelta(days=32)).replace(day=1)
        cache[key] = (unposted, bank, review, months)
    unposted, bank, review, months = cache[key]
    out = []
    if unposted:
        out.append(f"{unposted} documente neînregistrate în perioadă")
    if bank:
        out.append(f"{bank} rânduri din extras fără document")
    if review:
        out.append(f"{review} decizii de înregistrare de verificat")
    if type_code in _PAYROLL_CODES and months and len(months) <= 3:
        out.append("salariile necalculate: " + ", ".join(months))
    return out
