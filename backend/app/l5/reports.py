"""Rapoarte de salarii L5 (9.10): stat de plată cu reținuți/plătit, fișa de salariu pe an, contribuții CNAS/CNAM,
cheltuiala pe proiecte / linii bugetare (inclusiv ONG), restanțe la plată."""

import calendar
import uuid
from datetime import date
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Department
from app.grants.models import BudgetLine, Grant
from app.l5.models import PaySheet, PaySheetLine, PdConsent
from app.payroll.models import Contract, ExemptionClaim, PayrollEntry, PayrollPeriod, Person
from app.payroll.service import period_entries

Z = Decimal(0)


def _f(v) -> Decimal:
    return Decimal(v) if v is not None else Z


def _paid_by_person(db: Session, org: uuid.UUID, year: int, month: int) -> tuple[dict, dict, dict]:
    paid, garn, pending = defaultdict(lambda: Z), defaultdict(lambda: Z), defaultdict(lambda: Z)
    for ln in db.scalars(
        select(PaySheetLine).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
        .where(PaySheet.organization_id == org, PaySheet.year == year, PaySheet.month == month)
    ):
        if ln.status == "paid":
            paid[ln.person_id] += _f(ln.amount)
            garn[ln.person_id] += _f(ln.garnishment)
        else:
            pending[ln.person_id] += _f(ln.amount)
            garn[ln.person_id] += 0
    return paid, garn, pending


def statement(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    rows = period_entries(db, org, year, month)
    depts = dict(db.execute(select(Department.id, Department.name).where(Department.organization_id == org)).all())
    paid, garn, _ = _paid_by_person(db, org, year, month)
    people: dict[uuid.UUID, dict] = {}
    for r in rows:
        p = people.setdefault(r.person.id, {
            "person_id": str(r.person.id), "person_name": r.person.full_name,
            "department": depts.get(r.contract.department_id, "—"), "gross": Z, "cnam": Z, "income_tax": Z, "net": Z,
            "cnas_employer": Z,
        })
        e = r.entry
        p["gross"] += _f(e.gross); p["cnam"] += _f(e.cnam_employee); p["income_tax"] += _f(e.income_tax)  # noqa: E702
        p["net"] += _f(e.net); p["cnas_employer"] += _f(e.cnas_employer)  # noqa: E702
    out = []
    for pid, p in people.items():
        p["paid"] = paid.get(pid, Z)
        p["garnishment"] = garn.get(pid, Z)
        p["balance"] = p["net"] - p["paid"] - p["garnishment"] if pid in paid else p["net"]
        out.append({k: (str(v) if isinstance(v, Decimal) else v) for k, v in p.items()})
    out.sort(key=lambda x: (x["department"], x["person_name"]))
    keys = ("gross", "cnam", "income_tax", "net", "cnas_employer", "paid", "garnishment", "balance")
    by_dept: dict[str, dict] = {}
    for row in out:
        d = by_dept.setdefault(row["department"], {k: Z for k in keys})
        for k in keys:
            d[k] += Decimal(row[k])
    return {
        "year": year, "month": month, "rows": out,
        "by_department": [{"department": k, **{kk: str(v) for kk, v in d.items()}} for k, d in sorted(by_dept.items())],
        "totals": {k: str(sum((Decimal(r[k]) for r in out), Z)) for k in keys},
    }


def payslip(db: Session, org: uuid.UUID, person_id: uuid.UUID, year: int) -> dict:
    person = db.scalar(select(Person).where(Person.id == person_id, Person.organization_id == org))
    if person is None:
        raise LookupError("Angajatul nu a fost găsit")
    rows = db.execute(
        select(PayrollEntry, PayrollPeriod, Contract).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year, Contract.person_id == person_id)
    ).all()
    months: dict[int, dict] = {}
    for e, p, c in rows:
        m = months.setdefault(p.month, {"month": p.month, "gross": Z, "cnam": Z, "income_tax": Z, "net": Z, "cnas_employer": Z,
                                        "personal_exemption": Z, "dependents_exemption": Z})
        m["gross"] += _f(e.gross); m["cnam"] += _f(e.cnam_employee); m["income_tax"] += _f(e.income_tax)  # noqa: E702
        m["net"] += _f(e.net); m["cnas_employer"] += _f(e.cnas_employer)  # noqa: E702
        m["personal_exemption"] += _f(e.personal_exemption); m["dependents_exemption"] += _f(e.dependents_exemption)  # noqa: E702
    paid = defaultdict(lambda: Z)
    for ln, sh in db.execute(select(PaySheetLine, PaySheet).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
                             .where(PaySheet.organization_id == org, PaySheet.year == year, PaySheetLine.person_id == person_id,
                                    PaySheetLine.status == "paid")).all():
        paid[sh.month] += _f(ln.amount)
    out = []
    for mo in sorted(months):
        m = months[mo]
        out.append({k: str(v) if isinstance(v, Decimal) else v for k, v in {**m, "paid": paid.get(mo, Z)}.items()})
    keys = ("gross", "cnam", "income_tax", "net", "cnas_employer", "paid")
    return {"person_id": str(person.id), "person_name": person.full_name, "year": year, "months": out,
            "totals": {k: str(sum((Decimal(x[k]) for x in out), Z)) for k in keys}}


def contributions(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    rows = period_entries(db, org, year, month)
    people: dict[uuid.UUID, dict] = {}
    for r in rows:
        p = people.setdefault(r.person.id, {"person_name": r.person.full_name, "cpas": r.person.cpas, "cnas_base": Z, "cnas_employer": Z,
                                            "cnam_employee": Z, "income_tax": Z})
        e = r.entry
        p["cnas_base"] += _f(e.cnas_base if e.cnas_base is not None else e.gross)
        p["cnas_employer"] += _f(e.cnas_employer); p["cnam_employee"] += _f(e.cnam_employee); p["income_tax"] += _f(e.income_tax)  # noqa: E702
    out = [{k: str(v) if isinstance(v, Decimal) else v for k, v in p.items()} for p in sorted(people.values(), key=lambda x: x["person_name"])]
    keys = ("cnas_base", "cnas_employer", "cnam_employee", "income_tax")
    return {"year": year, "month": month, "rows": out, "totals": {k: str(sum((Decimal(x[k]) for x in out), Z)) for k in keys}}


def cost_by_project(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    """Cheltuiala cu salariile pe proiect / linie bugetară (brut + CNAS), din repartizarea înghețată a calculului."""
    rows = period_entries(db, org, year, month)
    lines = {str(b.id): f"{b.code} {b.name}" for b in db.scalars(select(BudgetLine).join(Grant, Grant.id == BudgetLine.grant_id).where(Grant.organization_id == org))}
    grants = {str(g.id): g.code for g in db.scalars(select(Grant).where(Grant.organization_id == org))}
    acc: dict[tuple, dict] = {}
    for r in rows:
        for part in (r.entry.calc_details or {}).get("funding", []):
            sal_line = part.get("budget_line_id")
            for line_id, what in ((sal_line, "gross"), (part.get("cnas_budget_line_id") or sal_line, "cnas")):
                key = (part["grant_id"], line_id)
                a = acc.setdefault(key, {"grant": grants.get(part["grant_id"], part.get("grant_code")),
                                         "budget_line": lines.get(line_id or "", "—"), "gross": Z, "cnas": Z, "total": Z})
                a[what] += Decimal(part[what])
                a["total"] = a["gross"] + a["cnas"]
    out = [{k: str(v) if isinstance(v, Decimal) else v for k, v in a.items()} for a in sorted(acc.values(), key=lambda x: (x["grant"] or "", x["budget_line"]))]
    return {"year": year, "month": month, "rows": out, "totals": {k: str(sum((Decimal(x[k]) for x in out), Z)) for k in ("gross", "cnas", "total")}}


def unpaid(db: Session, org: uuid.UUID) -> list[dict]:
    out = []
    for ln, sh, p in db.execute(
        select(PaySheetLine, PaySheet, Person).join(PaySheet, PaySheet.id == PaySheetLine.sheet_id)
        .join(Person, Person.id == PaySheetLine.person_id)
        .where(PaySheet.organization_id == org, PaySheetLine.status.in_(("pending", "deposited")), PaySheet.status != "draft")
        .order_by(PaySheet.year, PaySheet.month, Person.full_name)
    ).all():
        out.append({"sheet_id": str(sh.id), "kind": sh.kind, "year": sh.year, "month": sh.month, "number": sh.number,
                    "person_name": p.full_name, "amount": str(ln.amount), "status": ln.status})
    return out


# ───────────── rapoarte de personal după 1C (ОстаткиОтпусков, ОтчетПоПринятымИУволенным, реестр больничных) ─────────────

LEAVE_DAYS_PER_YEAR = 28  # Codul muncii, art. 113 — concediul anual de bază (zile calendaristice)


def _add_years(d, n: int):
    from datetime import date as _d

    try:
        return d.replace(year=d.year + n)
    except ValueError:  # 29 februarie
        return _d(d.year + n, 3, 1)


def _full_months(a, b) -> int:
    """Luni întregi între a (inclusiv) și b (inclusiv)."""
    m = (b.year - a.year) * 12 + (b.month - a.month)
    if b.day + 1 < a.day:
        m -= 1
    return max(0, m)


def leave_balance(db: Session, org: uuid.UUID, year: int, month: int, days_per_year: int = LEAVE_DAYS_PER_YEAR) -> dict:
    """Concedii rămase la sfârșitul lunii (1C „Остатки отпусков”): pe ani de muncă de la angajare; anii încheiați dau
    zilele întregi, anul curent — proporțional cu lunile întregi lucrate (zile/12 pe lună); zilele luate se scad
    începând cu cel mai vechi an de muncă."""
    import calendar
    from datetime import date, timedelta

    from app.core.enums import ContractType
    from app.l5.models import Absence

    on = date(year, month, calendar.monthrange(year, month)[1])
    rows, tot = [], defaultdict(Decimal)
    contracts = db.execute(select(Contract, Person).join(Person, Person.id == Contract.person_id).where(
        Person.organization_id == org, Contract.type == ContractType.cim, Contract.start_date <= on,
        (Contract.end_date.is_(None)) | (Contract.end_date >= date(year, 1, 1))).order_by(Person.full_name)).all()
    for c, p in contracts:
        end = min(on, c.end_date) if c.end_date else on
        used = sum((Decimal(a.calendar_days or 0) for a in db.scalars(select(Absence).where(
            Absence.contract_id == c.id, Absence.kind == "vacation", Absence.start_date <= end))), Decimal(0))
        earned, k = Decimal(0), 0
        while _add_years(c.start_date, k) <= end:
            ys, ye = _add_years(c.start_date, k), _add_years(c.start_date, k + 1)
            if ye <= end + timedelta(days=1):
                earned += days_per_year
            else:
                earned += (Decimal(days_per_year) * _full_months(ys, end) / 12).quantize(Decimal("0.01"))
            k += 1
        bal = earned - used
        rows.append({"person_name": p.full_name, "start_date": c.start_date.isoformat(), "earned": str(earned), "used": str(used), "balance": str(bal)})
        tot["earned"] += earned
        tot["used"] += used
        tot["balance"] += bal
    return {"rows": rows, "totals": {k: str(v) for k, v in tot.items()}, "on": on.isoformat(), "days_per_year": days_per_year}


def hired_dismissed(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    """Persoanele angajate și concediate în lună (1C „Отчет по принятым и уволенным”), din ordinele de personal."""
    import calendar
    from datetime import date

    from app.l5.models import HrOrder

    a, b = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    names = dict(db.execute(select(Person.id, Person.full_name).where(Person.organization_id == org)).all())
    label = {"hire": "Angajare", "dismissal": "Concediere", "transfer": "Transfer"}
    rows = [{"order_date": o.order_date.isoformat(), "kind": label.get(o.kind, o.kind), "number": o.number or "", "person_name": names.get(o.person_id, ""),
             "position": o.position or "", "reason": getattr(o, "reason", None) or ""}
            for o in db.scalars(select(HrOrder).where(HrOrder.organization_id == org, HrOrder.order_date.between(a, b), HrOrder.kind.in_(("hire", "dismissal"))).order_by(HrOrder.order_date))]
    return {"rows": rows, "totals": {"hired": str(sum(r["kind"] == "Angajare" for r in rows)), "dismissed": str(sum(r["kind"] == "Concediere" for r in rows))}}


def sick_register(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    """Registrul indemnizațiilor medicale pe lună: certificatele de concediu medical, partea angajatorului și a CNAS."""
    import calendar
    from datetime import date

    from app.l5.models import Absence

    a, b = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    rows, tot = [], defaultdict(Decimal)
    q = (select(Absence, Person).join(Contract, Contract.id == Absence.contract_id).join(Person, Person.id == Contract.person_id)
         .where(Absence.organization_id == org, Absence.kind == "sick", Absence.start_date <= b, Absence.end_date >= a).order_by(Absence.start_date))
    for ab, p in db.execute(q).all():
        rows.append({"person_name": p.full_name, "number": ab.number or "", "start_date": ab.start_date.isoformat(), "end_date": ab.end_date.isoformat(),
                     "calendar_days": str(ab.calendar_days), "avg_daily": str(ab.avg_daily or ""), "percent": str(ab.percent or ""),
                     "employer_amount": str(ab.employer_amount), "cnas_amount": str(ab.cnas_amount), "amount": str(ab.amount)})
        for k in ("employer_amount", "cnas_amount", "amount"):
            tot[k] += Decimal(getattr(ab, k) or 0)
    return {"rows": rows, "totals": {k: str(v) for k, v in tot.items()}}


def exemptions_control(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    """Controlul utilizării scutirilor (1C „Контроль использования освобождений”): pe persoană și lună, de la începutul
    anului — scutirea personală și pentru persoanele întreținute aplicate, baza impozabilă, impozitul și avertismentele."""
    rows, tot = [], defaultdict(Decimal)
    q = (select(PayrollEntry, PayrollPeriod, Contract, Person).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
         .join(Contract, Contract.id == PayrollEntry.contract_id).join(Person, Person.id == Contract.person_id)
         .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year, PayrollPeriod.month <= month)
         .order_by(Person.full_name, PayrollPeriod.month))
    claims = defaultdict(list)
    for x in db.scalars(select(ExemptionClaim).join(Contract, Contract.id == ExemptionClaim.contract_id)
                        .join(Person, Person.id == Contract.person_id).where(Person.organization_id == org)):
        claims[x.contract_id].append(x)
    for e, p, c, person in db.execute(q).all():
        det = e.calc_details or {}
        cum = det.get("cumulative") or {}
        ms, me = date(p.year, p.month, 1), date(p.year, p.month, calendar.monthrange(p.year, p.month)[1])
        act = [x for x in claims[c.id] if x.valid_from <= me and (x.valid_to is None or x.valid_to >= ms)]
        codes = ", ".join(sorted({CLAIM_LABEL.get(x.kind, x.kind) for x in act}))
        children = sum(int(x.dependents_count or 0) for x in act)
        warn = "; ".join(det.get("exemption_warnings") or [])
        rows.append({"person_name": person.full_name, "month": f"{p.month:02d}.{p.year}", "contract": c.number or "",
                     "claimed": codes, "dependents_count": children,
                     "personal": str(Decimal(cum.get("personal_exemption") or 0)),
                     "dependents": str(Decimal(cum.get("dependents_exemption") or 0) + Decimal(cum.get("spouse_exemption") or 0)),
                     "taxable": str(Decimal(e.taxable_income or 0)), "income_tax": str(Decimal(e.income_tax or 0)), "warnings": warn})
        tot["income_tax"] += Decimal(e.income_tax or 0)
    return {"rows": rows, "totals": {k: str(v) for k, v in tot.items()}}


def _consent_rows(db: Session, org: uuid.UUID, on) -> list:
    """Ultimul acord al fiecărui subiect primit până la data dată (ca „срез последних” din 1C)."""
    rows = db.execute(select(PdConsent, Person.full_name).join(Person, Person.id == PdConsent.person_id)
                      .where(PdConsent.organization_id == org, PdConsent.received_date <= on)
                      .order_by(PdConsent.person_id, PdConsent.received_date.desc())).all()
    last = {}
    for c, name in rows:
        last.setdefault(c.person_id, (c, name))
    return sorted(last.values(), key=lambda x: x[1])


def _consent_dict(c, name) -> dict:
    return {"person_name": name, "number": c.number or "", "received_date": c.received_date.isoformat(),
            "valid_until": c.valid_until.isoformat() if c.valid_until else "nelimitat", "responsible": c.responsible or ""}


def consents_active(db: Session, org: uuid.UUID, on) -> dict:
    """Acorduri valabile la dată (1C „Согласия на обработку ПДн действующие”): nerevocate, fără termen sau cu termen ≥ data."""
    rows = [_consent_dict(c, n) for c, n in _consent_rows(db, org, on)
            if not (c.revoked_date and c.revoked_date <= on) and (c.valid_until is None or c.valid_until >= on)]
    return {"rows": rows, "totals": {}}


def consents_expiring(db: Session, org: uuid.UUID, start, end) -> dict:
    """Acorduri care expiră în perioadă (1C „... истекающие”): termenul ultimului acord este între început și sfârșit."""
    rows = [_consent_dict(c, n) for c, n in _consent_rows(db, org, end)
            if c.valid_until and start <= c.valid_until <= end and not (c.revoked_date and c.revoked_date <= end)]
    return {"rows": rows, "totals": {}}


KIND_LABEL = {"vacation": "Concediu de odihnă", "idle": "Staționare", "sick": "Indemnizație boală (angajator)", "material_aid": "Ajutor material", "bonus": "Premiu",
              "compensation": "Compensație concediu nefolosit", "absenteeism": "Absență nemotivată", "unpaid": "Concediu neplătit"}
CLAIM_LABEL = {"personal": "personală", "major_personal": "personală majorată", "spouse": "soț/soție", "dependents": "persoane întreținute",
               "disabled_dependents": "întreținuți cu dizabilități"}


def accruals_analysis(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    """Analiza calculelor și reținerilor (1C „Анализ начислений и удержаний”): pe angajat, grupele Calculat / Reținut / Plătit
    și tipurile de calcul, cu zilele lucrate și plătite."""
    from app.l5.models import Absence, AbsenceMonth

    rows, tot = [], defaultdict(Decimal)
    ab = defaultdict(list)
    for k, cid, wd, x in db.execute(select(Absence.kind, Absence.contract_id, AbsenceMonth.working_days, AbsenceMonth.extra_gross)
                                    .join(Absence, Absence.id == AbsenceMonth.absence_id)
                                    .where(Absence.organization_id == org, AbsenceMonth.year == year, AbsenceMonth.month == month)):
        ab[cid].append((k, int(wd or 0), _f(x)))
    paid, garn, _ = _paid_by_person(db, org, year, month)

    def add(name, group, kind, amount, days=""):
        if amount:
            rows.append({"person_name": name, "group": group, "kind": kind, "days": str(days), "amount": str(amount)})
            tot[group] += amount

    seen = set()
    for r in period_entries(db, org, year, month):
        e, name = r.entry, r.person.full_name
        extra = sum((x for _, _, x in ab[r.contract.id]), Z)
        worked = ((e.calc_details or {}).get("working_days") or {}).get("worked", "")
        add(name, "Calculat", f"Salariu ({e.income_code})", _f(e.gross) - extra, worked)
        for k, wd, x in ab[r.contract.id]:
            add(name, "Calculat", KIND_LABEL.get(k, k), x, wd or "")
        add(name, "Calculat", "Indemnizație din BASS (CNAS)", _f(e.sick_benefit))
        add(name, "Reținut", "Prima CNAM", _f(e.cnam_employee))
        add(name, "Reținut", "Impozit pe venit", _f(e.income_tax))
        if r.person.id not in seen:
            seen.add(r.person.id)
            add(name, "Reținut", "Poprire / cotizație", _f(garn.get(r.person.id)))
            add(name, "Plătit", "Achitat prin borderou", _f(paid.get(r.person.id)))
    return {"year": year, "month": month, "rows": rows, "totals": {k: str(v) for k, v in tot.items()}}


def labor_cost_analysis(db: Session, org: uuid.UUID, year: int, month: int) -> dict:
    """Analiza cheltuielilor pentru retribuirea muncii (1C „Анализ расходов на оплату труда”): pe contul de cheltuieli,
    subdiviziune și angajat — salariul calculat, contribuția angajatorului și totalul."""
    deps = {d.id: d.name for d in db.scalars(select(Department).where(Department.organization_id == org))}
    acc: dict[tuple, dict] = {}
    for r in period_entries(db, org, year, month):
        e = r.entry
        account = ((e.calc_details or {}).get("accounting_param") or {}).get("account") or "—"
        key = (account, deps.get(r.contract.department_id, "—"), r.person.full_name)
        a = acc.setdefault(key, {"account": key[0], "department": key[1], "person_name": key[2], "gross": Z, "cnas": Z, "total": Z})
        a["gross"] += _f(e.gross)
        a["cnas"] += _f(e.cnas_employer)
        a["total"] = a["gross"] + a["cnas"]
    out = [{k: str(v) if isinstance(v, Decimal) else v for k, v in a.items()} for _, a in sorted(acc.items())]
    return {"year": year, "month": month, "rows": out, "totals": {k: str(sum((Decimal(x[k]) for x in out), Z)) for k in ("gross", "cnas", "total")}}
