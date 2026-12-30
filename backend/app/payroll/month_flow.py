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
from app.payroll.service import TAX_KINDS, GroupedPaymentInput, create_grouped_payment, get_period, period_entries
from app.posting.engine import PostingError

router = APIRouter(prefix="/organizations/{organization_id}/payroll-month", tags=["salarii"])
KIND_LABEL = {"net_salary": "Salariul net (carduri și prestatori)", "income_tax": "Impozitul pe venit", "cnas": "Contribuții CNAS",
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
    from_1c: bool = False  # luna adusă din 1C: plătită și declarată acolo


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
        attr = {"income_tax": "income_tax", "cnas": "cnas_employer", "cnam": "cnam_employee", "net": "net"}[component]
        due = Decimal(0)
        for r in rows:
            parts = (r.entry.calc_details or {}).get("funding") or []
            if parts:
                due += sum((Decimal(p.get(component) or 0) for p in parts if Decimal(p.get(component) or 0) > 0), Decimal(0))
            else:  # rânduri fără repartizare pe surse (aduse din 1C): suma întreagă a rândului
                due += Decimal(getattr(r.entry, attr) or 0)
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
    # IPC21 și impozitele: până la 25 a lunii de după luna plății (îndreptarea către plată), nu a lunii calculate
    from app.payroll.calc import pay_month as _pay_month

    py, pm = _pay_month(db, org, year, month)
    paid_months = {(r.entry.paid_on.year, r.entry.paid_on.month) for r in rows if r.entry.paid_on}
    if paid_months:
        py, pm = max(paid_months)
    ny, nm = (py + 1, 1) if pm == 12 else (py, pm + 1)
    deadline = date(ny, nm, 25)
    # roșu doar pentru ultima lună de declarat: lunile vechi au fost, de regulă, demult depuse
    late = deadline < date.today() <= (date(ny + 1, 1, 25) if nm == 12 else date(ny, nm + 1, 25))
    left = [p for p in pays if p.left > 0]
    from_1c = bool(rows) and all((r.entry.calc_details or {}).get("source") == "1C" for r in rows)
    paid_1c = sorted({r.entry.paid_on for r in rows if r.entry.paid_on})
    paid_txt = ", ".join(f"{d:%d.%m.%Y}" for d in paid_1c) or "—"
    steps = [
        Step(key="people", title="Angajații și contractele", done=employees > 0,
             detail=f"{employees} contracte active în lună" if employees else "Nu sunt contracte active — adăugați angajații",
             link="Angajare"),
        Step(key="timesheet", title="Pontajul", done=not sheets or all(s == "validated" for s in sheets),
             detail=("validat" if all(s == "validated" for s in sheets) else "de validat") if sheets
             else "opțional: fără pontaj se iau zilele lucrătoare (concediile și boala se scad singure)",
             link="Pontaj (tabel de pontaj)"),
        Step(key="calc", title="Calculul salariului", done=bool(rows),
             detail=f"brut {_m(totals['gross'])}, net {_m(totals['net'])}, impozit {_m(totals['income_tax'])} lei" if rows
             else "necalculat — apăsați „Calculează”", link="Calcul salariu"),
        Step(key="pay", title="Plata salariilor și a impozitelor", done=from_1c or (bool(rows) and not left),
             detail=f"plătit în 1C (îndreptare către plată: {paid_txt})" if from_1c
             else "toate ordinele sunt făcute" if rows and not left
             else ("de făcut: " + ", ".join(f"{p.label.lower()} {_m(p.left)}" for p in left)) if rows else "după calcul",
             link="Borderouri bancă"),
        Step(key="ipc21", title="Declarația IPC21", done=from_1c, link="IPC21", late=late and not from_1c,
             detail=f"declarat din 1C în IPC21 pe {pm:02d}.{py}" if from_1c
             else f"se declară în IPC21 pe {pm:02d}.{py} (luna plății), termen: {deadline:%d.%m.%Y}" + (" — a trecut; verificați dacă declarația e depusă" if late else "")),
    ]  # fmt: skip
    return MonthFlow(year=year, month=month, employees=employees or 0, calculated=bool(rows), totals=totals, payments=pays,
                     ipc21_deadline=deadline, steps=steps, from_1c=from_1c)  # fmt: skip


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


def _remember_paid_on(db: Session, org: uuid.UUID, year: int, month: int, paid_on: date) -> None:
    """Data ordinului salariului net devine data plății lunii (dacă nu e pusă). Dacă în luna plății s-a mai plătit
    salariul altei luni, scutirile nu se mai cuvin: calculul făcut cu scutiri trebuie refăcut înainte de ordine."""
    from app.payroll.calc import exemption_spent

    from app.documents.models import Document, PaymentOrder, PaymentOrderLine
    from app.payroll.models import PayrollEntry

    period = get_period(db, org, year, month)
    if period is None:
        return
    old = period.paid_on
    if old is not None and (old.year, old.month) == (paid_on.year, paid_on.month):
        return
    started = db.scalar(
        select(func.count()).select_from(PaymentOrderLine)
        .join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.payment_order_id)
        .join(Document, Document.id == PaymentOrder.document_id)
        .join(PayrollEntry, PayrollEntry.id == PaymentOrderLine.payroll_entry_id)
        .where(PayrollEntry.period_id == period.id, PaymentOrder.tax_kind == "net_salary", Document.deletion_mark.is_not(True))
    )  # fmt: skip
    if started:
        return  # o parte s-a îndreptat deja către plată: restul ia data ordinului lui pe rând (IPC21)
    period.paid_on = paid_on
    db.flush()
    if old is not None and period_entries(db, org, year, month):
        # calculul s-a făcut pentru plata din altă lună: scutirile și luna IPC21 depind de luna plății
        db.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Ordinul e din {paid_on:%m.%Y}, iar calculul s-a făcut cu data plății {old:%d.%m.%Y}. Data plății s-a "
            f"schimbat în {paid_on:%d.%m.%Y}: recalculați luna, apoi faceți ordinele.",
        )
    stale = sorted({r.person.full_name for r in period_entries(db, org, year, month)
                    if (r.entry.calc_details or {}).get("exemptions") and not (r.entry.calc_details or {}).get("exemption_paid_month")
                    and exemption_spent(db, r.person.id, year, month)})  # fmt: skip
    if stale:
        db.commit()  # data plății rămâne salvată pentru recalcul
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"În {paid_on:%m.%Y} se plătește și salariul lunii precedente, iar scutirile lunii de plată s-au dat la el. "
            f"Recalculați luna (data plății {paid_on:%d.%m.%Y} e salvată), apoi faceți ordinele: " + ", ".join(stale),
        )


def _provider_counterparty(db: Session, org: uuid.UUID, person: Person) -> Counterparty:
    """Contrapartida prestatorului (după IDNP, apoi după nume); dacă lipsește, se creează din fișa persoanei."""
    from app.core import crypto

    try:
        idnp = crypto.decrypt(person.idnp_enc)
    except Exception:  # noqa: BLE001 — IDNP-ul nu se poate citi: se caută doar după nume
        idnp = None
    idnp = idnp if idnp and re.fullmatch(r"\d{13}", idnp) else None
    cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == org, Counterparty.idno == idnp)) if idnp else None
    cp = cp or db.scalar(select(Counterparty).where(Counterparty.organization_id == org,
                                                    func.lower(Counterparty.name) == person.full_name.lower()))  # fmt: skip
    if cp is None:
        cp = Counterparty(organization_id=org, name=person.full_name, idno=idnp)
        db.add(cp)
        db.flush()
    return cp


def _pay_providers(db: Session, ctx: OrgContext, org: uuid.UUID, year: int, month: int, body: "PayIn",
                   created: list, errors: dict) -> None:  # fmt: skip
    """Contractele civile (prestatorii) nu merg pe contul de tranzit al salariilor: câte un ordin pe contul fiecăruia."""
    from app.core.enums import ContractType
    from app.documents.payments_router import next_number

    people = {r.person.id: r.person for r in period_entries(db, org, year, month) if r.contract.type != ContractType.cim}
    for person in sorted(people.values(), key=lambda p: p.full_name):
        sp = db.begin_nested()
        try:
            cp = _provider_counterparty(db, org, person)
            doc, order = create_grouped_payment(db, org, GroupedPaymentInput(
                year=year, month=month, tax_kind="net_salary", bank_account_id=body.bank_account_id,
                doc_number=next_number(db, org), doc_date=body.doc_date, counterparty_id=cp.id, person_id=person.id,
                grant_id=body.grant_id, own_activity=body.own_activity,
                purpose_prefix=f"Plata pentru servicii conform actului din {month:02d}.{year}"), ctx.user.id)  # fmt: skip
            if not order.beneficiary_iban:
                raise PostingError("lipsește contul bancar (IBAN) — adăugați-l la contrapartida prestatorului")
            sp.commit()
            created.append({"tax_kind": "net_salary", "document_id": str(doc.id), "doc_number": doc.doc_number,
                            "amount": str(doc.total_amount), "beneficiary_iban": order.beneficiary_iban,
                            "beneficiary": person.full_name})  # fmt: skip
        except PostingError as exc:
            sp.rollback()
            if "Nu există sume de plătit" not in str(exc):
                errors[f"Prestator {person.full_name}"] = str(exc)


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
    if "net_salary" in body.kinds:
        _remember_paid_on(db, org, year, month, body.doc_date)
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
    if "net_salary" in body.kinds:
        _pay_providers(db, ctx, org, year, month, body, created, errors)
    db.commit()
    if any(c["tax_kind"] == "net_salary" for c in created):  # borderoul lunii pleacă în arhiva aleasă
        from app.storage.service import payroll_paid

        payroll_paid(db, org, year, month)
    return PayOut(created=created, errors=errors, flow=month_flow(db, org, year, month))


def salary_file_rows(db: Session, org_id: uuid.UUID, document_id: uuid.UUID):
    """Lista proiectului salarial din ordinul salariului net (pe contul de tranzit): persoanele și sumele din ordin,
    cardul fiecăruia din conturile personale (proiectul salarial al aceluiași cont plătitor, altfel oricare activ)."""
    from collections import defaultdict

    from app.core import crypto
    from app.l5.models import PersonAccount, SalaryProject
    from app.l5.salary_file import SalaryRow

    row = db.execute(select(Document, PaymentOrder).join(PaymentOrder, PaymentOrder.document_id == Document.id)
                     .where(Document.id == document_id, Document.organization_id == org_id)).first()  # fmt: skip
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ordinul nu a fost găsit")
    doc, order = row
    if order.kind != "grouped_tax" or order.tax_kind != "net_salary":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Lista pentru proiectul salarial se face din ordinul salariului net")
    amounts: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    for ln in db.scalars(select(PaymentOrderLine).where(PaymentOrderLine.payment_order_id == order.id)):
        if ln.person_id:
            amounts[ln.person_id] += ln.amount
    people = {p.id: p for p in db.scalars(select(Person).where(Person.id.in_(list(amounts))))}
    cards: dict[uuid.UUID, str] = {}
    for pa, project in db.execute(select(PersonAccount, SalaryProject).join(SalaryProject, SalaryProject.id == PersonAccount.project_id)
                                  .where(PersonAccount.person_id.in_(list(amounts)), PersonAccount.is_active.is_(True),
                                         SalaryProject.organization_id == org_id)):  # fmt: skip
        if pa.person_id not in cards or project.bank_account_id == order.bank_account_id:
            cards[pa.person_id] = pa.iban
    missing = sorted(people[pid].full_name for pid in amounts if pid not in cards)
    if missing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Lipsește contul de card (Salarii → Proiect salarial → conturi personale): " + ", ".join(missing))  # fmt: skip
    rows = [SalaryRow(people[pid].full_name, crypto.decrypt(people[pid].idnp_enc), cards[pid], amt) for pid, amt in amounts.items()]
    rows.sort(key=lambda r: r.full_name)
    total = sum((r.amount for r in rows), Decimal(0))
    if total != doc.total_amount:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Suma listei ({total}) nu e suma ordinului ({doc.total_amount})")
    return doc, rows


@router.get("/{year}/{month}/salary-file/{document_id}")
def salary_file(year: int, month: int, document_id: uuid.UUID, fmt: str = "dbf", ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    """Fișierul pentru „Cerere plată salarii” → „Import din fișier” (MAIB): Nume, Prenume, IDNP, IBAN, Suma Salariu."""
    from fastapi import Response

    from app.l5.salary_file import FORMATS, write

    if fmt not in FORMATS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Formatul: dbf, csv, txt sau xlsx")
    doc, rows = salary_file_rows(db, ctx.organization_id, document_id)
    media = {"dbf": "application/x-dbf", "csv": "text/csv", "txt": "text/plain",
             "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}[fmt]  # fmt: skip
    name = f"salarii_{doc.doc_date:%Y%m%d}_nr{re.sub(r'[^0-9A-Za-z]', '', doc.doc_number or '')}.{fmt}"
    return Response(write(rows, fmt), media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})
