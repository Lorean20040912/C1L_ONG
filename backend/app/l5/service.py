"""Lotul L5 — logica „Salariu și cadre” (cap. 9 din ghidul 1C): parametri de contabilizare, cadre,
absențe (boală, concediu, ajutor material, fără plată), popriri, proiect salarial, borderouri, plăți."""

import calendar
import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.bank.models import BankAccount
from app.catalogs.models import Account, Department
from app.core.enums import ContractType, SubcontoType
from app.documents.models import Document
from app.l5.models import (
    Absence, AbsenceMonth, AccountingParam, Garnishment, HrOrder, PaySheet, PaySheetLine, PersonAccount, SalaryProject,
)
from app.l6.service import account_by_code, new_document
from app.payroll.models import Contract, ContractFunding, ExemptionClaim, PayrollEntry, PayrollPeriod, Person
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document, unpost_document

CENT = Decimal("0.01")
PARAM_SCOPES = ("income_type", "person", "department", "organization")  # prioritatea 1C: tip → angajat → subdiviziune → organizație
ABSENCE_KINDS = ("sick", "vacation", "unpaid", "material_aid", "bonus", "compensation", "absenteeism", "idle")
IDLE_PERCENT = Decimal(50)  # Codul muncii art. 80: staționarea nu din vina salariatului — cel puțin 50% din salariul de bază
SICK_EMPLOYER_DAYS = 3  # primele 3 zile calendaristice de boală le plătește angajatorul, restul CNAS


def money(v: Decimal) -> Decimal:
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def _person(db: Session, org: uuid.UUID, person_id: uuid.UUID) -> Person:
    p = db.scalar(select(Person).where(Person.id == person_id, Person.organization_id == org))
    if p is None:
        raise PostingError("Angajatul nu aparține organizației")
    return p


def _contract(db: Session, org: uuid.UUID, contract_id: uuid.UUID) -> Contract:
    c = db.scalar(
        select(Contract).join(Person, Person.id == Contract.person_id).where(Contract.id == contract_id, Person.organization_id == org)
    )
    if c is None:
        raise PostingError("Contractul nu aparține organizației")
    return c


def _audit(db, org, user_id, action, entity, entity_id, new=None):
    write_audit(db, action=action, entity=entity, entity_id=entity_id, organization_id=org, user_id=user_id, new_values=new)


def month_range(start: date, end: date):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def working_days_between(start: date, end: date) -> int:
    """Zilele lucrătoare fără sărbătorile legale — ca norma lunii la salarii (25.12 nu e zi lucrată și nici de concediu)."""
    from app.core.holidays import working_days

    return working_days(start, end)


def paid_leave_days(start: date, end: date) -> int:
    """Zilele de concediu plătite, ca în 1C (КоличествоДнейОтпуска): zile calendaristice − sărbători."""
    from app.core.holidays import holidays

    hol = {d for y in range(start.year, end.year + 1) for d in holidays(y)}
    return (end - start).days + 1 - sum(1 for d in hol if start <= d <= end)


def _check_months_open(db: Session, org: uuid.UUID, start: date, end: date) -> None:
    for y, m in month_range(start, end):
        closed = db.scalar(
            select(PayrollPeriod.is_closed).where(
                PayrollPeriod.organization_id == org, PayrollPeriod.year == y, PayrollPeriod.month == m
            )
        )
        if closed:
            raise PostingError(f"Luna {m:02d}.{y} este închisă la salarii")


# ───────────── 9.2 parametri de contabilizare ─────────────


def check_param(db: Session, org: uuid.UUID, p: AccountingParam) -> None:
    p.method = p.method or "accrual"
    p.ref_key = p.ref_key or ""
    if p.scope not in PARAM_SCOPES:
        raise PostingError("Aplicarea: tip de calcul, angajat, subdiviziune sau organizație")
    if p.scope == "organization":
        p.ref_key = ""
    elif not p.ref_key:
        raise PostingError("Alegeți tipul de calcul, angajatul sau subdiviziunea")
    if p.scope == "income_type" and p.ref_key not in ("SAL", "PL"):
        raise PostingError("Tipul de calcul: SAL (CIM) sau PL (contract civil)")
    if p.scope == "person":
        _person(db, org, uuid.UUID(p.ref_key))
    if p.scope == "department" and db.scalar(
        select(Department.id).where(Department.id == uuid.UUID(p.ref_key), Department.organization_id == org)
    ) is None:
        raise PostingError("Subdiviziunea nu aparține organizației")
    if p.method != "accrual":
        raise PostingError("Metoda de cheltuială: doar „la calcul” (la plată nu este încă disponibilă)")
    account = account_by_code(db, org, p.expense_account)
    if not account.code.startswith(("7", "81", "82")):
        # clasa 7 (cheltuieli ale perioadei) sau 811 / 812 / 821 (costuri de producție, auxiliare, indirecte — SNC „Stocuri”)
        raise PostingError("Contul de cheltuieli trebuie să fie din clasa 7 sau un cont de costuri 811 / 812 / 821")


def resolve_param(
    db: Session, org: uuid.UUID, on_date: date, *, income_code: str | None, person_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
) -> AccountingParam | None:
    keys = {
        "income_type": income_code,
        "person": str(person_id) if person_id else None,
        "department": str(department_id) if department_id else None,
        "organization": "",
    }
    for scope in PARAM_SCOPES:
        key = keys[scope]
        if key is None:
            continue
        found = db.scalar(
            select(AccountingParam)
            .where(
                AccountingParam.organization_id == org, AccountingParam.scope == scope, AccountingParam.ref_key == key,
                AccountingParam.valid_from <= on_date,
            )
            .order_by(AccountingParam.valid_from.desc()).limit(1)
        )
        if found:
            return found
    return None


# ───────────── medii zilnice ─────────────


def _past_entries(db: Session, org: uuid.UUID, person_id: uuid.UUID, before: date, months: int = 12):
    keys = []
    y, m = before.year, before.month
    for _ in range(months):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        keys.append((y, m))
    rows = db.execute(
        select(PayrollEntry, PayrollPeriod, Contract)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .where(PayrollPeriod.organization_id == org, Contract.person_id == person_id)
    ).all()
    return keys, [r for r in rows if (r[1].year, r[1].month) in keys]


def _calendar_days_without_holidays(y: int, m: int) -> int:
    from app.core.holidays import holidays

    return calendar.monthrange(y, m)[1] - sum(1 for d in holidays(y) if d.month == m)


def average_daily(db: Session, org: uuid.UUID, contract: Contract, before: date, *, calendar_basis: bool,
                  months: int = 12) -> dict:
    """Venitul mediu zilnic din ultimele 12 luni calculate. calendar_basis (concediu și boală, ca în 1C):
    (brut / zile lucrate × norma) / (zile calendaristice − sărbători); altfel brut / zile lucrate. Fără istoric:
    salariul contractului / zilele calendaristice fără sărbători (sau / zilele lucrătoare ale lunii)."""
    def same_job(rs):
        # concediul de odihnă se plătește din salariul locului de muncă respectiv: fără contracte civile și fără
        # celălalt loc (cumul / de bază), ca să nu se adune venituri care nu țin de acest contract
        if months >= 12:
            return rs
        return [r for r in rs if r[2].type == ContractType.cim and bool(r[2].is_main_job) == bool(contract.is_main_job)]

    keys, rows = _past_entries(db, org, contract.person_id, before, months)
    rows = same_job(rows)
    if months < 12 and not rows:
        # HG 426/2004: fără venit în ultimele luni — ultimele luni cu venit din cele 12 premergătoare
        _, all_rows = _past_entries(db, org, contract.person_id, before, 12)
        all_rows = same_job(all_rows)
        keep = sorted({(p.year, p.month) for _, p, _ in all_rows})[-months:]
        rows = [r for r in all_rows if (r[1].year, r[1].month) in keep]
    total = sum((Decimal(e.gross) for e, _, _ in rows), Decimal(0))
    if calendar_basis:
        # 1C (БольничныйЛист, de la 01.07.2019): (venit / zile lucrate × norma de zile) / (zile calendaristice − sărbători)
        months = {(p.year, p.month) for _, p, _ in rows}
        worked = norm = Decimal(0)
        for e, _, _ in rows:
            wd = (e.calc_details or {}).get("working_days") or {}
            worked += Decimal(wd.get("worked") or 0)
            norm += Decimal(wd.get("month") or 0)
        cal = Decimal(sum(_calendar_days_without_holidays(y, m) for y, m in months))
        if worked > 0 and norm > 0:
            total = total / worked * norm
        days = cal
    else:
        days = Decimal(0)
        for e, p, _ in rows:
            wd = (e.calc_details or {}).get("working_days") or {}
            days += Decimal(wd.get("worked") or 0)
    source = "history"
    if total <= 0 or days <= 0:
        source = "contract"
        y, m = before.year, before.month
        base = Decimal(contract.gross_amount)
        total = base
        if calendar_basis:
            days = Decimal(_calendar_days_without_holidays(y, m))
        else:
            days = Decimal(working_days_between(date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])))
    return {"base_total": money(total), "base_days": days, "avg_daily": (total / days).quantize(Decimal("0.0001")), "source": source,
            "months": len({(p.year, p.month) for _, p, _ in rows})}


def sick_percent(years: Decimal) -> Decimal:
    """% din venitul mediu zilnic după stagiul de cotizare (Legea 289/2004): <3 ani 60, 3–5 65, 5–8 70, ≥8 ani 80."""
    if years < 3:
        return Decimal(60)
    if years < 5:
        return Decimal(65)
    if years < 8:
        return Decimal(70)
    return Decimal(80)


# ───────────── 9.4 absențe ─────────────


def create_absence(
    db: Session, org: uuid.UUID, user_id, *, kind: str, contract_id: uuid.UUID, start: date, end: date,
    number: str | None = None, amount: Decimal | None = None, contribution_years: Decimal | None = None,
    note: str | None = None, percent: Decimal | None = None,
) -> Absence:
    if kind not in ABSENCE_KINDS:
        raise PostingError("Tipul: boală, concediu, fără plată, ajutor material, premiu, compensație, absență nemotivată sau staționare")
    if end < start:
        raise PostingError("Data de sfârșit este înainte de început")
    contract = _contract(db, org, contract_id)
    if contract.type != ContractType.cim:
        raise PostingError("Absențele se calculează doar la contractul individual de muncă")
    if start < contract.start_date or (contract.end_date and start > contract.end_date):
        raise PostingError("Perioada este în afara contractului")
    _check_months_open(db, org, start, end)
    if kind not in ("material_aid", "bonus", "compensation"):
        overlap = db.scalar(
            select(Absence.id).where(
                Absence.contract_id == contract_id, Absence.kind.in_(("sick", "vacation", "unpaid", "absenteeism", "idle")),
                Absence.start_date <= end, Absence.end_date >= start,
            )
        )
        if overlap:
            raise PostingError("Perioada se suprapune cu altă absență a contractului")
    cal_days = (end - start).days + 1
    ab = Absence(organization_id=org, kind=kind, number=number, contract_id=contract_id, start_date=start, end_date=end,
                 calendar_days=cal_days, note=note, created_by=user_id)
    months: list[AbsenceMonth] = []
    details: dict = {}
    if kind in ("material_aid", "bonus"):
        if amount is None or amount <= 0:
            raise PostingError("Indicați suma " + ("ajutorului material" if kind == "material_aid" else "premiului"))
        ab.amount = ab.employer_amount = money(amount)
        months.append(AbsenceMonth(contract_id=contract_id, year=start.year, month=start.month, working_days=0, extra_gross=ab.amount))
    elif kind == "idle":
        # 1C „Plata orelor de inactivitate din salariul tarifar”: salariul pe zi lucrătoare × zile × %
        from app.l5.payhooks import monthly_base

        pct = Decimal(percent if percent is not None else IDLE_PERCENT)
        if not (0 < pct <= 100):
            raise PostingError("Procentul plății staționării: între 0 și 100")
        ab.percent, total = pct, Decimal(0)
        for y, m in month_range(start, end):
            a, b = max(start, date(y, m, 1)), min(end, date(y, m, calendar.monthrange(y, m)[1]))
            month_end = date(y, m, calendar.monthrange(y, m)[1])
            base, _fx = monthly_base(db, org, contract, month_end)
            norm = working_days_between(date(y, m, 1), month_end)
            wd = working_days_between(a, b)
            pay = money(Decimal(base) / norm * wd * pct / 100) if norm else Decimal(0)
            total += pay
            months.append(AbsenceMonth(contract_id=contract_id, year=y, month=m, working_days=wd, extra_gross=pay))
        ab.amount = ab.employer_amount = total
    elif kind in ("unpaid", "absenteeism"):
        for y, m in month_range(start, end):
            a, b = max(start, date(y, m, 1)), min(end, date(y, m, calendar.monthrange(y, m)[1]))
            months.append(AbsenceMonth(contract_id=contract_id, year=y, month=m, working_days=working_days_between(a, b)))
    elif kind == "vacation":
        # 1C (Отпуск): СреднедневнойЗаработок = Окр((Σ venit / zile lucrate × norma) / Σ(zile calendaristice −
        # sărbători), 2); Результат = Средний × (zile calendaristice ale concediului − sărbători)
        # HG 426/2004 (Modul de calculare a salariului mediu): ultimele 3 luni calendaristice, zile fără sărbători
        avg = average_daily(db, org, contract, start, calendar_basis=True, months=3)
        avg_daily = money(avg["avg_daily"])
        ab.base_total, ab.base_days, ab.avg_daily = avg["base_total"], avg["base_days"], avg_daily
        details["source"] = avg["source"]
        total = Decimal(0)
        for y, m in month_range(start, end):
            a, b = max(start, date(y, m, 1)), min(end, date(y, m, calendar.monthrange(y, m)[1]))
            wd = working_days_between(a, b)
            pay = money(avg_daily * paid_leave_days(a, b))
            total += pay
            months.append(AbsenceMonth(contract_id=contract_id, year=y, month=m, working_days=wd, extra_gross=pay))
        ab.amount = ab.employer_amount = total
    elif kind == "sick":
        avg = average_daily(db, org, contract, start, calendar_basis=True)
        pct = sick_percent(Decimal(contribution_years if contribution_years is not None else 0))
        ab.base_total, ab.base_days, ab.avg_daily, ab.percent = avg["base_total"], avg["base_days"], avg["avg_daily"], pct
        details["source"] = avg["source"]
        daily = money(avg["avg_daily"] * pct / 100)  # 1C: ДневноеПособие = Окр(СреднийДневной × % / 100, 2)
        emp_total = cnas_total = Decimal(0)
        day, n = start, 0
        per_month: dict[tuple[int, int], list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
        while day <= end:
            n += 1
            per_month[(day.year, day.month)][0 if n <= SICK_EMPLOYER_DAYS else 1] += daily
            day += timedelta(days=1)
        for (y, m), (emp, cnas) in per_month.items():
            a, b = max(start, date(y, m, 1)), min(end, date(y, m, calendar.monthrange(y, m)[1]))
            emp, cnas = money(emp), money(cnas)
            emp_total += emp
            cnas_total += cnas
            months.append(AbsenceMonth(contract_id=contract_id, year=y, month=m, working_days=working_days_between(a, b),
                                       extra_gross=emp, cnas_benefit=cnas))
        ab.employer_amount, ab.cnas_amount, ab.amount = emp_total, cnas_total, emp_total + cnas_total
    else:  # compensation: compensația pentru concediul neutilizat (la concediere)
        if amount is None or amount <= 0:
            raise PostingError("Indicați suma compensației")
        ab.amount = ab.employer_amount = money(amount)
        months.append(AbsenceMonth(contract_id=contract_id, year=end.year, month=end.month, working_days=0, extra_gross=ab.amount))
    ab.details = details
    db.add(ab)
    db.flush()
    for mo in months:
        mo.absence_id = ab.id
        db.add(mo)
    db.flush()
    _audit(db, org, user_id, "create", "l5_absences", ab.id, {"kind": kind, "amount": str(ab.amount)})
    return ab


def delete_absence(db: Session, org: uuid.UUID, user_id, absence_id: uuid.UUID) -> None:
    ab = db.scalar(select(Absence).where(Absence.id == absence_id, Absence.organization_id == org))
    if ab is None:
        raise LookupError("Documentul nu a fost găsit")
    months = list(db.scalars(select(AbsenceMonth).where(AbsenceMonth.absence_id == absence_id)))
    for mo in months:
        closed = db.scalar(select(PayrollPeriod.is_closed).where(
            PayrollPeriod.organization_id == org, PayrollPeriod.year == mo.year, PayrollPeriod.month == mo.month))
        if closed:
            raise PostingError(f"Luna {mo.month:02d}.{mo.year} este închisă la salarii")
        db.delete(mo)
    db.delete(ab)
    db.flush()
    _audit(db, org, user_id, "delete", "l5_absences", absence_id)


# ───────────── 9.3 cadre ─────────────


def _copy_contract(old: Contract, **changes) -> Contract:
    new = Contract(
        person_id=old.person_id, type=old.type, is_main_job=old.is_main_job, cumul_kind=old.cumul_kind,
        external_employer=old.external_employer, department_id=old.department_id,
        special_function_code=old.special_function_code, number=old.number, start_date=old.start_date, end_date=None,
        gross_amount=old.gross_amount, salary_currency=old.salary_currency,
        salary_currency_amount=old.salary_currency_amount, position=old.position,
    )
    for k, v in changes.items():
        setattr(new, k, v)
    return new


def create_hr_order(
    db: Session, org: uuid.UUID, user_id, *, kind: str, order_date: date, person_id: uuid.UUID,
    number: str | None = None, contract_id: uuid.UUID | None = None, department_id: uuid.UUID | None = None,
    position: str | None = None, gross_amount: Decimal | None = None, cumul_kind: str | None = None,
    external_employer: str | None = None, reason: str | None = None, unused_leave_days: Decimal | None = None,
    salary_currency: str | None = None, salary_currency_amount: Decimal | None = None, end_date: date | None = None,
) -> HrOrder:
    _person(db, org, person_id)
    if department_id and db.scalar(select(Department.id).where(Department.id == department_id, Department.organization_id == org)) is None:
        raise PostingError("Subdiviziunea nu aparține organizației")
    order = HrOrder(organization_id=org, kind=kind, number=number, order_date=order_date, person_id=person_id,
                    department_id=department_id, position=position, gross_amount=gross_amount, cumul_kind=cumul_kind,
                    reason=reason, created_by=user_id)
    if kind == "hire":
        ck = cumul_kind or "baza"
        if ck not in ("baza", "intern", "extern"):
            raise PostingError("Felul angajării: de bază, cumul intern sau cumul extern")
        if gross_amount is None and salary_currency_amount is None:
            raise PostingError("Indicați salariul")
        mains = list(db.scalars(select(Contract).where(
            Contract.person_id == person_id, Contract.type == ContractType.cim, Contract.is_main_job.is_(True))))
        active_main = [c for c in mains if c.start_date <= order_date and (c.end_date is None or c.end_date >= order_date)]
        if ck == "baza" and active_main:
            raise PostingError("Angajatul are deja un loc de muncă de bază activ — folosiți cumul intern sau extern")
        if ck == "intern" and not active_main:
            raise PostingError("Cumulul intern cere un loc de muncă de bază activ la aceeași organizație")
        if ck == "extern" and not external_employer:
            raise PostingError("Cumulul extern cere angajatorul de bază (denumire / IDNO)")
        gross = money(gross_amount) if gross_amount is not None else Decimal(0)
        c = Contract(person_id=person_id, type=ContractType.cim, is_main_job=(ck == "baza"),
                     cumul_kind=None if ck == "baza" else ck, external_employer=external_employer if ck == "extern" else None,
                     department_id=department_id, number=number or f"CIM-{order_date:%y%m%d}", start_date=order_date,
                     end_date=end_date, gross_amount=gross, position=position,
                     salary_currency=(salary_currency or None), salary_currency_amount=salary_currency_amount)
        db.add(c)
        db.flush()
        order.new_contract_id, order.contract_id, order.cumul_kind = c.id, c.id, ck
    elif kind in ("transfer", "dismissal"):
        if contract_id is None:
            raise PostingError("Alegeți contractul")
        old = _contract(db, org, contract_id)
        if old.person_id != person_id:
            raise PostingError("Contractul nu aparține angajatului")
        if old.type != ContractType.cim:
            raise PostingError("Cadrele se aplică contractelor individuale de muncă")
        if old.end_date and old.end_date < order_date:
            raise PostingError("Contractul este deja încheiat la data ordinului")
        order.contract_id = old.id
        if kind == "transfer":
            if order_date < old.start_date:
                raise PostingError("Data transferului este înainte de începutul contractului")
            changes = {"start_date": order_date}
            if department_id:
                changes["department_id"] = department_id
            if position:
                changes["position"] = position
            if gross_amount is not None:
                changes["gross_amount"] = money(gross_amount)
            if salary_currency is not None:
                changes["salary_currency"] = salary_currency or None
                changes["salary_currency_amount"] = salary_currency_amount
            if len(changes) == 1:
                raise PostingError("Transferul nu schimbă nimic: indicați subdiviziunea, funcția sau salariul")
            _check_months_open(db, org, order_date, order_date)
            if order_date == old.start_date:  # același început: modificare directă a contractului
                for k, v in changes.items():
                    setattr(old, k, v)
                order.new_contract_id = old.id
            else:
                new = _copy_contract(old, **changes)
                old_end = old.end_date
                old.end_date = order_date - timedelta(days=1)
                new.end_date = old_end
                db.add(new)
                db.flush()
                for f in old.funding:
                    if f.valid_to is None or f.valid_to >= order_date:
                        db.add(ContractFunding(contract_id=new.id, grant_id=f.grant_id, budget_line_id=f.budget_line_id,
                                               cnas_budget_line_id=f.cnas_budget_line_id, share_percent=f.share_percent, valid_from=max(f.valid_from, order_date), valid_to=f.valid_to))
                for e in old.exemptions:
                    if e.valid_to is None or e.valid_to >= order_date:
                        db.add(ExemptionClaim(person_id=e.person_id, contract_id=new.id, kind=e.kind, dependents_count=e.dependents_count,
                                              valid_from=max(e.valid_from, order_date), valid_to=e.valid_to,
                                              spouse_has_exemption=e.spouse_has_exemption, dependent_income=e.dependent_income))
                order.new_contract_id = new.id
        else:
            _check_months_open(db, org, order_date, order_date)
            old.end_date = order_date
            if unused_leave_days and unused_leave_days > 0:
                avg = average_daily(db, org, old, order_date, calendar_basis=True, months=3)  # ca la concediu (1C)
                order.unused_leave_days = unused_leave_days
                order.leave_compensation = money(money(avg["avg_daily"]) * unused_leave_days)
                if order.leave_compensation > 0:
                    create_absence(db, org, user_id, kind="compensation", contract_id=old.id, start=order_date, end=order_date,
                                   number=number, amount=order.leave_compensation, note="Compensație pentru concediul neutilizat")
    else:
        raise PostingError("Tipul ordinului: angajare, transfer sau concediere")
    db.add(order)
    db.flush()
    _audit(db, org, user_id, "create", "l5_hr_orders", order.id, {"kind": kind, "person_id": str(person_id)})
    return order


# ───────────── 9.4.4 popriri ─────────────


def garnishment_amount(g: Garnishment, net_available: Decimal, gross_base: Decimal | None = None) -> Decimal:
    """Reținerea lunii: % din net sau suma fixă, plafonată la `max_percent` din net și la datoria rămasă.
    Cotizația sindicală (kind `union`, 1C „ПРФВЗ”): baza × % / 100, unde baza = brutul fără indemnizațiile de boală."""
    if net_available <= 0:
        return Decimal(0)
    if g.kind == "union" and g.method == "percent" and gross_base is not None:
        raw = gross_base * g.value / 100
    else:
        raw = net_available * g.value / 100 if g.method == "percent" else Decimal(g.value)
    cap = net_available * g.max_percent / 100
    amount = min(raw, cap)
    if g.total_limit is not None:
        amount = min(amount, max(Decimal(0), Decimal(g.total_limit) - Decimal(g.withheld)))
    return money(max(Decimal(0), amount))


def check_garnishment(db: Session, org: uuid.UUID, g: Garnishment) -> None:
    g.kind = g.kind or "debt"
    g.max_percent = g.max_percent if g.max_percent is not None else Decimal(50)
    g.withheld = g.withheld if g.withheld is not None else Decimal(0)
    _person(db, org, g.person_id)
    if g.method not in ("percent", "fixed"):
        raise PostingError("Metoda reținerii: procent sau sumă fixă")
    if g.kind not in ("alimony", "debt", "fine", "union"):
        raise PostingError("Felul reținerii: pensie de întreținere, datorie, amendă sau cotizație sindicală")
    if g.value <= 0 or (g.method == "percent" and g.value > 100):
        raise PostingError("Valoarea reținerii nu este validă")
    if not (0 < g.max_percent <= 100):
        raise PostingError("Plafonul din net trebuie să fie între 0 și 100%")


# ───────────── 9.7.1–9.7.2 proiect salarial, conturi personale ─────────────


def check_salary_project(db: Session, org: uuid.UUID, p: SalaryProject) -> None:
    p.file_format = p.file_format or "csv"
    bank = db.get(BankAccount, p.bank_account_id)
    if bank is None or bank.organization_id != org:
        raise PostingError("Contul bancar nu aparține organizației")
    if bank.currency != "MDL":
        raise PostingError("Proiectul salarial se ține pe cont în MDL")
    if p.file_format not in ("dbf", "csv", "txt", "xlsx"):
        raise PostingError("Formatul fișierului: dbf, csv, txt sau xlsx (ca în șablonul băncii)")


def check_person_account(db: Session, org: uuid.UUID, pa: PersonAccount) -> None:
    _person(db, org, pa.person_id)
    project = db.get(SalaryProject, pa.project_id)
    if project is None or project.organization_id != org:
        raise PostingError("Proiectul salarial nu aparține organizației")
    iban = (pa.iban or "").replace(" ", "").upper()
    if not (iban.startswith("MD") and len(iban) == 24 and iban[2:4].isdigit()):
        raise PostingError("IBAN invalid: formatul MD + 2 cifre + 20 caractere (24 în total)")
    pa.iban = iban


# ───────────── 9.5–9.7 borderouri și plăți ─────────────


def _period_rows(db: Session, org: uuid.UUID, year: int, month: int):
    from app.payroll.service import period_entries

    rows = period_entries(db, org, year, month)
    if not rows:
        raise PostingError(f"Nu există calculul salariului pe {month:02d}.{year}")
    return rows


def _allocated(db: Session, org: uuid.UUID, year: int, month: int, exclude: uuid.UUID | None = None) -> dict[uuid.UUID, Decimal]:
    q = (
        select(PaySheetLine.person_id, func.sum(PaySheetLine.amount + PaySheetLine.garnishment))
        .join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
        .where(PaySheet.organization_id == org, PaySheet.year == year, PaySheet.month == month)
        .group_by(PaySheetLine.person_id)
    )
    if exclude:
        q = q.where(PaySheet.id != exclude)
    return {pid: Decimal(v or 0) for pid, v in db.execute(q).all()}


def build_sheet(
    db: Session, org: uuid.UUID, user_id, *, kind: str, year: int, month: int, sheet_date: date,
    number: str | None = None, project_id: uuid.UUID | None = None, department_id: uuid.UUID | None = None,
    note: str | None = None,
) -> PaySheet:
    if kind not in ("cash", "bank"):
        raise PostingError("Borderou: casierie sau bancă")
    bank_account_id = None
    accounts: dict[uuid.UUID, str] = {}
    if kind == "bank":
        project = db.scalar(select(SalaryProject).where(SalaryProject.id == project_id, SalaryProject.organization_id == org)) if project_id else None
        if project is None:
            raise PostingError("Alegeți proiectul salarial")
        bank_account_id = project.bank_account_id
        accounts = {pa.person_id: pa.iban for pa in db.scalars(
            select(PersonAccount).where(PersonAccount.project_id == project.id, PersonAccount.is_active.is_(True)))}
    elif project_id:
        raise PostingError("Borderoul de casierie nu are proiect salarial")
    rows = _period_rows(db, org, year, month)
    net_by_person: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    gross_by_person: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    names: dict[uuid.UUID, str] = {}
    for r in rows:
        if department_id and r.contract.department_id != department_id:
            continue
        net_by_person[r.person.id] += Decimal(r.entry.net or 0)
        gross_by_person[r.person.id] += Decimal(r.entry.gross or 0) - Decimal(r.entry.sick_benefit or 0)
        names[r.person.id] = r.person.full_name
    allocated = _allocated(db, org, year, month)
    month_start, month_end = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    garns = defaultdict(list)
    for g in db.scalars(select(Garnishment).where(
            Garnishment.organization_id == org, Garnishment.is_active.is_(True), Garnishment.valid_from <= month_end)):
        if g.valid_to is None or g.valid_to >= month_start:
            garns[g.person_id].append(g)
    done_garn = {gid for (gid,) in db.execute(
        select(PaySheetLine.garnishment_id).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
        .where(PaySheet.organization_id == org, PaySheet.year == year, PaySheet.month == month,
               PaySheetLine.garnishment_id.is_not(None)))}
    sheet = PaySheet(organization_id=org, kind=kind, year=year, month=month, number=number, sheet_date=sheet_date,
                     project_id=project_id, bank_account_id=bank_account_id, department_id=department_id, note=note, created_by=user_id)
    db.add(sheet)
    db.flush()
    total = Decimal(0)
    skipped_no_account: list[str] = []
    for pid in sorted(net_by_person, key=lambda i: names[i]):
        left = net_by_person[pid] - allocated.get(pid, Decimal(0))
        if left <= 0:
            continue
        if kind == "bank" and pid not in accounts:
            skipped_no_account.append(names[pid])
            continue
        held, g_id = Decimal(0), None
        for g in garns.get(pid, []):
            if g.id in done_garn:
                continue
            amt = garnishment_amount(g, left - held, gross_by_person.get(pid))
            if amt > 0:
                held += amt
                g_id = g_id or g.id
        pay = left - held
        if pay <= 0 and held <= 0:
            continue
        db.add(PaySheetLine(sheet_id=sheet.id, person_id=pid, net=money(left), garnishment=money(held), garnishment_id=g_id,
                            amount=money(pay), iban=accounts.get(pid)))
        total += money(pay)
    sheet.total = total
    if total <= 0 and not db.scalar(select(PaySheetLine.id).where(PaySheetLine.sheet_id == sheet.id)):
        raise PostingError("Nu există sume de plătit (salariile sunt deja incluse în borderouri)"
                           + (f"; fără cont personal: {', '.join(skipped_no_account)}" if skipped_no_account else ""))
    sheet.note = (note or "") + (f" Fără cont personal în proiect: {', '.join(skipped_no_account)}." if skipped_no_account else "")
    db.flush()
    _audit(db, org, user_id, "create", "l5_pay_sheets", sheet.id, {"kind": kind, "total": str(total)})
    return sheet


def get_sheet(db: Session, org: uuid.UUID, sheet_id: uuid.UUID, lock: bool = False) -> PaySheet:
    q = select(PaySheet).where(PaySheet.id == sheet_id, PaySheet.organization_id == org)
    if lock:
        q = q.with_for_update()
    s = db.scalar(q)
    if s is None:
        raise LookupError("Borderoul nu a fost găsit")
    return s


def sheet_lines(db: Session, sheet_id: uuid.UUID) -> list[PaySheetLine]:
    return list(db.scalars(select(PaySheetLine).where(PaySheetLine.sheet_id == sheet_id)))


def issue_sheet(db: Session, org: uuid.UUID, user_id, sheet_id: uuid.UUID) -> PaySheet:
    s = get_sheet(db, org, sheet_id, lock=True)
    if s.status != "draft":
        raise PostingError("Borderoul este deja îndreptat spre plată")
    if not sheet_lines(db, s.id):
        raise PostingError("Borderoul nu are rânduri")
    s.status = "issued"
    _audit(db, org, user_id, "update", "l5_pay_sheets", s.id, {"status": "issued"})
    return s


def pay_sheet(
    db: Session, org: uuid.UUID, user_id, sheet_id: uuid.UUID, *, pay_date: date, line_ids: list[uuid.UUID] | None = None,
    cash_account: str = "241",
) -> Document:
    """Plata (casierie: Dt 531 / Kt 241, bancă: Dt 531 / Kt contul proiectului) a rândurilor în așteptare / depuse;
    reținerea popririi: Dt 531 / Kt 544."""
    s = get_sheet(db, org, sheet_id, lock=True)
    if s.status == "draft":
        raise PostingError("Îndreptați borderoul spre plată înainte de a-l plăti")
    lines = [ln for ln in sheet_lines(db, s.id) if ln.status in ("pending", "deposited") and (not line_ids or ln.id in line_ids)]
    if not lines:
        raise PostingError("Nu sunt rânduri de plătit")
    if pay_date < date(s.year, s.month, 1):
        raise PostingError("Data plății este înainte de luna salariului")
    d531 = account_by_code(db, org, "531")
    if s.kind == "cash":
        k_acc = account_by_code(db, org, cash_account).id
    else:
        bank = db.get(BankAccount, s.bank_account_id)
        k_acc = bank.account_id
        if k_acc is None:
            raise PostingError("Contul bancar nu are cont contabil")
    k544 = None
    inputs: list[LineInput] = []
    total = Decimal(0)
    names = dict(db.execute(select(Person.id, Person.full_name).where(Person.id.in_({ln.person_id for ln in lines}))).all())
    garn_rows = {g.id: g for g in db.scalars(select(Garnishment).where(Garnishment.id.in_({ln.garnishment_id for ln in lines if ln.garnishment_id})))}
    garn_to_add: dict[uuid.UUID, Decimal] = {}
    for ln in lines:
        who = [AnalyticsInput(side="D", subconto_type=SubcontoType.person, ref_id=ln.person_id)]
        label = f"{'Plată salariu' if s.kind == 'cash' else 'Transfer salariu'} {s.month:02d}.{s.year} — {names[ln.person_id]}"
        if ln.amount > 0:
            inputs.append(LineInput(debit_account_id=(_deposit_account(db, org).id if ln.status == "deposited" else d531.id), credit_account_id=k_acc, amount=ln.amount, entry_date=pay_date,
                                    description=label, analytics=list(who)))
            total += ln.amount
        if ln.garnishment > 0 and not ln.payment_document_id and ln.status == "pending":
            k544 = k544 or account_by_code(db, org, "544").id
            inputs.append(LineInput(debit_account_id=d531.id, credit_account_id=k544, amount=ln.garnishment, entry_date=pay_date,
                                    description=f"Poprire {s.month:02d}.{s.year} — {names[ln.person_id]}", analytics=list(who)))
            if ln.garnishment_id:
                garn_to_add[ln.garnishment_id] = garn_to_add.get(ln.garnishment_id, Decimal(0)) + ln.garnishment
    if not inputs:
        raise PostingError("Nu sunt sume de înregistrat")
    doc = new_document(db, org, s.number, pay_date, user_id, None, total + sum((ln.garnishment for ln in lines), Decimal(0)))
    post_document(db, organization_id=org, document_id=doc.id, lines=inputs, user_id=user_id, rule_refs=[f"l5.pay_sheet.{s.kind}"])
    for ln in lines:
        ln.status, ln.paid_date, ln.payment_document_id = "paid", pay_date, doc.id
    for gid, amt in garn_to_add.items():
        garn_rows[gid].withheld = Decimal(garn_rows[gid].withheld) + amt
    _refresh_status(db, s)
    _audit(db, org, user_id, "update", "l5_pay_sheets", s.id, {"paid": str(total), "document": str(doc.id)})
    return doc


def _refresh_status(db: Session, s: PaySheet) -> None:
    ls = sheet_lines(db, s.id)
    db.flush()
    s.status = "paid" if ls and all(ln.status in ("paid", "deposited") for ln in ls) else "issued"


def cancel_payment(db: Session, org: uuid.UUID, user_id, sheet_id: uuid.UUID, document_id: uuid.UUID) -> PaySheet:
    s = get_sheet(db, org, sheet_id, lock=True)
    lines = [ln for ln in sheet_lines(db, s.id) if ln.payment_document_id == document_id]
    if not lines:
        raise PostingError("Plata nu aparține borderoului")
    unpost_document(db, organization_id=org, document_id=document_id, user_id=user_id)
    doc = db.get(Document, document_id)
    doc.deletion_mark = True
    for ln in lines:
        if ln.garnishment_id and ln.garnishment > 0:
            g = db.get(Garnishment, ln.garnishment_id)
            g.withheld = max(Decimal(0), Decimal(g.withheld) - Decimal(ln.garnishment))
        ln.status, ln.paid_date, ln.payment_document_id = "pending", None, None
    _refresh_status(db, s)
    _audit(db, org, user_id, "update", "l5_pay_sheets", s.id, {"payment_cancelled": str(document_id)})
    return s


def _deposit_account(db: Session, org: uuid.UUID) -> Account:
    """531.2 „Obligații față de deponenți” (după planul de conturi 1C); se creează sub 531 dacă lipsește."""
    acc = db.scalar(select(Account).where(Account.organization_id == org, Account.code == "531.2"))
    if acc is None:
        parent = account_by_code(db, org, "531")
        acc = Account(organization_id=org, code="531.2", name="Obligații față de deponenți", parent_id=parent.id, account_kind=parent.account_kind)
        db.add(acc)
        db.flush()
    return acc


def deposit_lines(db: Session, org: uuid.UUID, user_id, sheet_id: uuid.UUID, line_ids: list[uuid.UUID] | None = None) -> int:
    """9.6.4 Depunere: sumele neridicate în termen se marchează „depuse” (rămân datorie 531, nu se mai așteaptă la casă)."""
    s = get_sheet(db, org, sheet_id, lock=True)
    if s.kind != "cash" or s.status == "draft":
        raise PostingError("Depunerea se face doar pe borderouri de casierie îndreptate spre plată")
    n = 0
    moved: list[PaySheetLine] = []
    for ln in sheet_lines(db, s.id):
        if ln.status == "pending" and (not line_ids or ln.id in line_ids):
            ln.status = "deposited"
            moved.append(ln)
            n += 1
    if not n:
        raise PostingError("Nu sunt rânduri nerealizate de depus")
    # depunerea ca în 1C: Dt 531.1 (salarii) — Kt 531.2 (deponenți), pe suma netă de plată a rândului
    dep, d531 = _deposit_account(db, org), account_by_code(db, org, "531")
    day = date.today() if date.today() >= date(s.year, s.month, 1) else date(s.year, s.month, 1)
    inputs = [LineInput(debit_account_id=d531.id, credit_account_id=dep.id, amount=ln.amount, entry_date=day,
                        description=f"Depunere salariu {s.month:02d}.{s.year}") for ln in moved if ln.amount > 0]
    if inputs:
        doc = new_document(db, org, f"{s.number}-DEP", day, user_id, None, sum((i.amount for i in inputs), Decimal(0)))
        post_document(db, organization_id=org, document_id=doc.id, lines=inputs, user_id=user_id, rule_refs=["l5.deposit"])
    _refresh_status(db, s)
    _audit(db, org, user_id, "update", "l5_pay_sheets", s.id, {"deposited": n})
    return n


def delete_sheet(db: Session, org: uuid.UUID, user_id, sheet_id: uuid.UUID) -> None:
    s = get_sheet(db, org, sheet_id, lock=True)
    if any(ln.status == "paid" for ln in sheet_lines(db, s.id)):
        raise PostingError("Borderoul are plăți înregistrate; anulați-le întâi")
    db.delete(s)
    db.flush()
    _audit(db, org, user_id, "delete", "l5_pay_sheets", sheet_id)


def sheet_file(db: Session, org: uuid.UUID, sheet_id: uuid.UUID) -> tuple[str, bytes]:
    """Fișierul pentru proiectul salarial după șablonul băncii (MAIB): Nume, Prenume, IDNP, IBAN, Suma Salariu."""
    from app.core import crypto
    from app.l5.salary_file import SalaryRow, write

    s = get_sheet(db, org, sheet_id)
    if s.kind != "bank" or s.status == "draft":
        raise PostingError("Fișierul se generează doar pentru borderouri de bancă îndreptate spre plată")
    lines = [ln for ln in sheet_lines(db, s.id) if ln.amount > 0 and ln.status != "paid"]
    people = {p.id: p for p in db.scalars(select(Person).where(Person.id.in_({ln.person_id for ln in lines})))}
    rows = [SalaryRow(people[ln.person_id].full_name, crypto.decrypt(people[ln.person_id].idnp_enc), ln.iban or "", ln.amount)
            for ln in lines]
    fmt = db.get(SalaryProject, s.project_id).file_format
    fmt = fmt if fmt in ("dbf", "csv", "txt", "xlsx") else "csv"
    return f"salarii_{s.year}_{s.month:02d}_{s.number or str(s.id)[:8]}.{fmt}", write(rows, fmt)