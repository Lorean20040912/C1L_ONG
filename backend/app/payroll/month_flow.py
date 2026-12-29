"""Salariile lunii pas cu pas: angajații, pontajul, calculul, plățile (salariul net, impozitul, CNAS, CNAM) și
declarația IPC21 — starea fiecărui pas și „fă plățile” dintr-o dată (ordinele cumulate existente)."""

import re
import uuid
from calendar import monthrange
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.catalogs.models import Counterparty
from app.core.db import get_db
from app.documents.models import Document, PaymentOrder, PaymentOrderLine
from app.payroll.models import Contract, Person, Timesheet
from app.payroll.service import TAX_KINDS, GroupedPaymentInput, create_grouped_payment, period_entries
from app.posting.engine import PostingError

router = APIRouter(prefix="/organizations/{organization_id}/payroll-month", tags=["salarii"])
KIND_LABEL = {"net_salary": "Salariul net (pe carduri)", "income_tax": "Impozitul pe venit", "cnas": "Contribuții CNAS",
              "cnam": "Prima CNAM"}  # fmt: skip
TREASURY = re.compile(r"trezor|ministerul finan", re.I)


class PayKind(BaseModel):
    tax_kind: str
    label: str
    due: Decimal
    ordered: Decimal
    left: Decimal


class Step(BaseModel):
    key: str
    title: str
    done: bool
    detail: str
    link: str | None = None  # denumirea ecranului din meniu
    late: bool = False  # termenul a trecut


class MonthFlow(BaseModel):
    year: int
    month: int
    employees: int
    calculated: bool
    totals: dict[str, Decimal]
    payments: list[PayKind]
    ipc21_deadline: date
    steps: list[Step]


def _due_and_ordered(db: Session, org: uuid.UUID, year: int, month: int) -> list[PayKind]:
    rows = period_entries(db, org, year, month)
    ids = [r.entry.id for r in rows]
    ordered: dict[str, Decimal] = {}
    if ids:
        for kind, amount in db.execute(
            select(PaymentOrder.tax_kind, func.sum(PaymentOrderLine.amount))
            .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
            .join(Document, Document.id == PaymentOrder.document_id)
            .where(Document.organization_id == org, Document.deletion_mark.is_not(True), PaymentOrder.kind == "grouped_tax",
                   PaymentOrderLine.payroll_entry_id.in_(ids))
            .group_by(PaymentOrder.tax_kind)
        ).all():  # fmt: skip
            ordered[kind] = Decimal(amount)
    out = []
    for kind, (_label, component) in TAX_KINDS.items():
        due = sum((Decimal(p[component]) for r in rows for p in (r.entry.calc_details or {}).get("funding", [])
                   if Decimal(p.get(component) or 0) > 0), Decimal(0))  # fmt: skip
        o = ordered.get(kind, Decimal(0))
        out.append(PayKind(tax_kind=kind, label=KIND_LABEL[kind], due=due, ordered=o, left=max(due - o, Decimal(0))))
    return out


def _m(x: Decimal) -> str:
    """Suma cum o scrie contabilul: 9 500,00."""
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def month_flow(db: Session, org: uuid.UUID, year: int, month: int) -> MonthFlow:
    start, end = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    employees = db.scalar(select(func.count(Contract.id)).join(Person, Person.id == Contract.person_id).where(
        Person.organization_id == org, Contract.start_date <= end, or_(Contract.end_date.is_(None), Contract.end_date >= start)))  # fmt: skip
    sheets = db.execute(select(Timesheet.status).where(Timesheet.organization_id == org, Timesheet.year == year,
                                                        Timesheet.month == month)).scalars().all()  # fmt: skip
    rows = period_entries(db, org, year, month)
    totals = {k: sum((getattr(r.entry, k) or Decimal(0) for r in rows), Decimal(0))
              for k in ("gross", "net", "income_tax", "cnas_employer", "cnam_employee")}  # fmt: skip
    pays = _due_and_ordered(db, org, year, month)
    ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
    deadline = date(ny, nm, 25)
    # roșu doar pentru ultima lună de declarat: lunile vechi au fost, de regulă, demult depuse
    late = deadline < date.today() <= (date(ny + 1, 1, 25) if nm == 12 else date(ny, nm + 1, 25))
    left = [p for p in pays if p.left > 0]
    steps = [
        Step(key="people", title="Angajații și contractele", done=employees > 0,
             detail=f"{employees} contracte active în lună" if employees else "Nu sunt contracte active — adăugați angajații",
             link="Angajare"),
        Step(key="timesheet", title="Pontajul", done=bool(sheets) and all(s == "validated" for s in sheets),
             detail=("validat" if sheets and all(s == "validated" for s in sheets) else "de validat") if sheets
             else "fără pontaj: se iau toate zilele lucrătoare (sau zilele introduse la calcul)",
             link="Pontaj (tabel de pontaj)"),
        Step(key="calc", title="Calculul salariului", done=bool(rows),
             detail=f"brut {_m(totals['gross'])}, net {_m(totals['net'])}, impozit {_m(totals['income_tax'])} lei" if rows
             else "necalculat — apăsați „Calculează”", link="Calcul salariu"),
        Step(key="pay", title="Plata salariilor și a impozitelor", done=bool(rows) and not left,
             detail="toate ordinele sunt făcute" if rows and not left
             else ("de făcut: " + ", ".join(f"{p.label.lower()} {_m(p.left)}" for p in left)) if rows else "după calcul",
             link="Borderouri bancă"),
        Step(key="ipc21", title="Declarația IPC21", done=False, link="IPC21", late=late,
             detail=f"termen: {deadline:%d.%m.%Y}" + (" — a trecut; verificați dacă declarația e depusă" if late else "")),
    ]  # fmt: skip
    return MonthFlow(year=year, month=month, employees=employees or 0, calculated=bool(rows), totals=totals, payments=pays,
                     ipc21_deadline=deadline, steps=steps)  # fmt: skip


def _check(year: int, month: int) -> None:
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Luna nu este validă")


@router.get("/{year}/{month}", response_model=MonthFlow)
def get_month(year: int, month: int, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    _check(year, month)
    return month_flow(db, ctx.organization_id, year, month)


class PayIn(BaseModel):
    bank_account_id: uuid.UUID
    doc_date: date
    kinds: list[str] = Field(default_factory=lambda: list(TAX_KINDS), min_length=1)
    tax_counterparty_id: uuid.UUID | None = Field(default=None, description="gol = Ministerul Finanțelor / Trezoreria din contrapartide")
    grant_id: uuid.UUID | None = Field(default=None, description="doar partea plătită din acest grant")
    own_activity: bool = Field(default=False, description="doar partea din activitatea proprie (fără grant)")
    salary_iban: str | None = Field(default=None, max_length=34, description="contul de tranzit al salariilor; gol = cel din ultima plată")


class PayOut(BaseModel):
    created: list[dict]
    errors: dict[str, str]
    flow: MonthFlow


@router.post("/{year}/{month}/pay", response_model=PayOut)
def pay_month(year: int, month: int, body: PayIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Ordinele cumulate pentru tot ce n-a fost încă inclus: salariul net, impozitul, CNAS, CNAM. Impozitele merg la
    Trezorerie (IBAN-ul pe fiecare impozit din fișa beneficiarului)."""
    from app.documents.payments_router import next_number

    _check(year, month)
    ctx.require(POSTING_ROLES)
    org = ctx.organization_id
    bad = [k for k in body.kinds if k not in TAX_KINDS]
    if bad:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Tip de plată necunoscut: {', '.join(bad)}")
    treasury = body.tax_counterparty_id
    if treasury is None:
        treasury = next((c.id for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == org))
                         if TREASURY.search(c.name or "")), None)  # fmt: skip
    if body.grant_id and body.own_activity:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Alegeți fie grantul, fie activitatea proprie")
    left = {p.tax_kind: p.left for p in _due_and_ordered(db, org, year, month)}
    created, errors = [], {}
    for kind in body.kinds:
        if left.get(kind, 0) <= 0:
            continue
        sp = db.begin_nested()
        try:
            doc, order = create_grouped_payment(db, org, GroupedPaymentInput(
                year=year, month=month, tax_kind=kind, bank_account_id=body.bank_account_id, doc_number=next_number(db, org),
                doc_date=body.doc_date, counterparty_id=treasury if kind != "net_salary" else None,
                grant_id=body.grant_id, own_activity=body.own_activity,
                beneficiary_iban=body.salary_iban if kind == "net_salary" else None), ctx.user.id)  # fmt: skip
            sp.commit()
            created.append({"tax_kind": kind, "document_id": str(doc.id), "doc_number": doc.doc_number, "amount": str(doc.total_amount),
                            "beneficiary_iban": order.beneficiary_iban})  # fmt: skip
        except PostingError as exc:
            sp.rollback()
            if "Nu există sume de plătit" not in str(exc):  # altă sursă (grant / activitate proprie): nimic de plătit
                errors[KIND_LABEL[kind]] = str(exc)
    db.commit()
    if any(c["tax_kind"] == "net_salary" for c in created):  # borderoul lunii pleacă în arhiva aleasă
        from app.storage.service import payroll_paid

        payroll_paid(db, org, year, month)
    return PayOut(created=created, errors=errors, flow=month_flow(db, org, year, month))
