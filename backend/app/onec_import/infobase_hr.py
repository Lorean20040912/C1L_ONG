"""Importul personalului și al salariilor din baza 1C citită direct (vezi `infobase.py`).

Din documentele 1C se fac obiectele ContaHub, nu doar înregistrări contabile:
- angajările 1C („Сотрудники”, cu „ПриемНаРаботу”, „КадровыйПеревод” și „Увольнение”) devin contracte CIM;
- cererile de scutire devin scutiri pe contract;
- fiecare lună calculată în 1C devine o lună de salarii închisă, cu cifrele din 1C: brutul, CNAS, impozitul, CNAM,
  scutirile și suma de plată.

Luna importată se închide: calculul ContaHub n-o refac. Înregistrările ei contabile sunt cele aduse din 1C, deci
balanța nu se schimbă. Lunile următoare se calculează în ContaHub, cu istoria anului (scutiri, impozit reținut)
luată din lunile importate. Repetarea importului nu dublează nimic: legătura cu 1C stă în `onec_id_map`."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Department
from app.core.enums import ContractType
from app.grants.models import BudgetLine
from app.month_close.depreciation import month_bounds
from app.onec_import.infobase import Infobase
from app.onec_import.models import OnecIdMap, OnecImportRun
from app.payroll.calc import rate_in_force
from app.payroll.models import (
    Contract,
    ContractFunding,
    ExemptionClaim,
    PayrollEntry,
    PayrollPeriod,
)

CENT = Decimal("0.01")
CUMUL = {
    "ОсновноеМестоРаботы": "baza",
    "ВнутреннееСовместительство": "intern",
    "Совместительство": "extern",
}
SALARY_KINDS = (
    "Оплата по окладу",
)  # felul de calcul al salariului lunar fix (tariful contractului)


def _link(db: Session, org_id: uuid.UUID, onec_type: str, g: str) -> OnecIdMap | None:
    return db.scalar(select(OnecIdMap).where(OnecIdMap.organization_id == org_id, OnecIdMap.onec_type == onec_type,
                                             OnecIdMap.onec_guid == uuid.UUID(g)))  # fmt: skip


def _remember(
    db: Session,
    org_id: uuid.UUID,
    run: OnecImportRun,
    onec_type: str,
    g: str,
    table: str,
    local_id,
) -> None:
    db.add(OnecIdMap(organization_id=org_id, onec_type=onec_type, onec_guid=uuid.UUID(g), local_table=table,
                     local_id=local_id, import_run_id=run.id))  # fmt: skip


def _valid(doc: dict) -> bool:
    """Documentul contează doar dacă e contabilizat în 1C și nu e marcat pentru ștergere."""
    return doc["_posted"] and not doc["_marked"]


def _money(v) -> Decimal:
    return Decimal(v or 0).quantize(CENT)


def _split(
    total: Decimal,
    weights: dict,
) -> dict:
    """Împarte suma pe chei proporțional cu ponderile; restul de rotunjire merge la cea mai mare pondere."""
    s = sum(weights.values(), Decimal(0))
    if not weights:
        return {}
    if s == 0:
        first = next(iter(weights))
        return {k: (total if k == first else Decimal(0)) for k in weights}
    out = {k: (total * w / s).quantize(CENT) for k, w in weights.items()}
    big = max(weights, key=lambda k: weights[k])
    out[big] += total - sum(out.values(), Decimal(0))
    return out


def _payouts(o: dict) -> dict[tuple[str, date], list[dict]]:
    """Plățile din „НаправлениеНаВыплату”, pe (angajare, luna calculată): data documentului, brutul îndreptat și
    impozitul / CNAM reținute atunci (ale persoanei, împărțite pe angajările ei din document după brut). Salariul
    unei luni poate fi plătit în mai multe documente, în luni diferite: IPC21 (Tabelul 1) le declară pe fiecare
    în luna lui."""
    out: dict[tuple[str, date], list[dict]] = defaultdict(list)
    kinds = {"ПодоходныйНалог": "income_tax", "МедицинскоеСтрахованиеССотрудника": "cnam_employee"}
    for d in sorted(o.get("Document.НаправлениеНаВыплату", []), key=lambda d: (d.get("_date"), d.get("_number") or "")):
        if not _valid(d) or not d.get("МесяцНачисления") or not d.get("_date"):
            continue
        month = d["МесяцНачисления"].replace(day=1)
        when = d["_date"]
        when = when.date() if hasattr(when, "date") and callable(when.date) else when
        person = {r.get("Сотрудник"): r.get("ФизическоеЛицо") for r in d["_parts"].get("Сотрудники", [])}
        jobs: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))  # persoana → angajare → brut
        for r in d["_parts"].get("Начисления", []):
            if r.get("Сотрудник"):
                jobs[person.get(r["Сотрудник"]) or ""][r["Сотрудник"]] += _money(r.get("Результат"))
        taxes: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for r in d["_parts"].get("Налоги", []):
            if r.get("ФизическоеЛицо") and r.get("ВидНалога") in kinds:
                taxes[r["ФизическоеЛицо"]][kinds[r["ВидНалога"]]] += _money(r.get("Результат"))
        for who, gross in jobs.items():
            split = {k: _split(taxes[who].get(k, Decimal(0)), gross) for k in kinds.values()}
            for g, amount in gross.items():
                out[(g, month)].append({"date": when.isoformat(), "document": d.get("_number"), "gross": str(amount),
                                        **{k: str(v[g]) for k, v in split.items()}})  # fmt: skip
    return out


def _cnas_bases(ib: Infobase) -> dict[tuple[str, date], Decimal]:
    """Baza contribuției CNAS a persoanei pe luna calculată, din documentele de calcul 1C („Расчетная база” de pe
    rândul „СоциальныйФонд”). Poate diferi de brutul îndreptat către plată (recalculări): Tabelul 2 din IPC21
    declară baza calculată."""
    out: dict[tuple[str, date], Decimal] = defaultdict(Decimal)
    for kind in ("НачислениеЗарплаты", "Отпуск"):
        for d in ib.objects.get(f"Document.{kind}", []):
            if not _valid(d):
                continue
            month = (d.get("МесяцНачисления") or d["_date"]).replace(day=1)
            line = {r.get("ИдентификаторСтрокиВидаРасчета"): r.get("ФизическоеЛицо") for r in d["_parts"].get("Налоги", [])
                    if r.get("ВидНалога") == "СоциальныйФонд" and r.get("ФизическоеЛицо")}  # fmt: skip
            for r in d["_parts"].get("Показатели", []):
                who = line.get(r.get("ИдентификаторСтрокиВидаРасчета"))
                if who and ib.names.get(r.get("Показатель"), r.get("Показатель")) == "Расчетная база":
                    out[(who, month)] += _money(r.get("Значение"))
    return out


def attach_1c_payments(db: Session, org_id: uuid.UUID, ib: Infobase) -> dict:
    """Completează rândurile de calcul aduse din 1C (cele calculate în ContaHub nu se ating):
    - `calc_details["payouts"]` — plățile din „НаправлениеНаВыплату” (`_payouts`), pentru IPC21 Tabelul 1;
    - `cnas_base` / `cnas_tariff` — baza CNAS calculată de 1C (`_cnas_bases`), când diferă de brut.
    Se poate repeta fără efecte în plus."""
    payouts = _payouts(ib.objects)
    bases = _cnas_bases(ib)

    def guids(kind: str) -> dict[uuid.UUID, str]:
        return {m.local_id: str(m.onec_guid) for m in db.scalars(
            select(OnecIdMap).where(OnecIdMap.organization_id == org_id, OnecIdMap.onec_type == kind))}  # fmt: skip

    by_contract, by_person = guids("Catalog.Сотрудники"), guids("Catalog.ФизическиеЛица")
    stats = {"payouts": 0, "cnas_base": 0}
    per_person: dict[tuple[str, date], list[PayrollEntry]] = defaultdict(list)
    for e, period, c in db.execute(
        select(PayrollEntry, PayrollPeriod, Contract)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .where(PayrollPeriod.organization_id == org_id)
    ).all():
        if (e.calc_details or {}).get("source") != "1C":
            continue
        month = date(period.year, period.month, 1)
        rows = payouts.get((by_contract.get(e.contract_id, ""), month))
        # plățile trebuie să acopere exact brutul rândului; altfel rămâne data plății rândului
        if rows and sum((Decimal(r["gross"]) for r in rows), Decimal(0)) == e.gross and e.calc_details.get("payouts") != rows:
            e.calc_details = {**e.calc_details, "payouts": rows}
            stats["payouts"] += 1
        if by_person.get(c.person_id):
            per_person[(by_person[c.person_id], month)].append(e)
    for key, entries in per_person.items():
        base = bases.get(key)
        if base is None or base == sum((e.cnas_base or Decimal(0) for e in entries), Decimal(0)):
            continue
        split = _split(base, {e.id: e.cnas_employer or Decimal(0) for e in entries})
        for e in entries:
            e.cnas_base = split[e.id]
            if e.cnas_base and e.cnas_employer:
                e.cnas_tariff = (e.cnas_employer * 100 / e.cnas_base).quantize(CENT)
            stats["cnas_base"] += 1
    db.flush()
    return stats


def _funding(db: Session, ib: Infobase, refs: dict, contracts: dict[str, Contract], employees: dict) -> dict:
    """Finanțarea contractului (grant și linie de buget) = cea a ultimului salariu calculat în 1C: rândurile
    Dt cheltuieli / Kt 531 ale persoanei, cu linia de buget pe debit; CNAS (Kt 533) dă linia contribuțiilor."""
    by_doc: dict[str, list] = defaultdict(list)
    for e in ib.entries:
        by_doc[e.recorder].append(e)
    last: dict[str, tuple[date, str]] = {}
    for d in ib.objects.get("Document.НачислениеЗарплаты", []):
        if not _valid(d):
            continue
        month = (d.get("МесяцНачисления") or d["_date"]).replace(day=1)
        for r in d["_parts"].get("Начисления", []):
            g = r.get("Сотрудник")
            if g in contracts and (g not in last or last[g][0] <= month):
                last[g] = (month, d["_guid"])
    made = 0
    for g, (_month, doc) in last.items():
        c = contracts[g]
        person = employees[g].get("ФизическоеЛицо")
        shares: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
        cnas_line = None
        for e in by_doc.get(doc, []):
            line = next((refs.get(("budget_line", ref)) for kind, ref in e.sub_dt if kind == "budget_line"), None)
            if line is None:
                continue
            if (e.credit or "").startswith("531") and ("person", person) in e.sub_ct:
                shares[line] += e.amount
            elif (e.credit or "").startswith("533") and cnas_line is None:
                cnas_line = line
        total = sum(shares.values(), Decimal(0))
        if not total or c.funding:
            continue  # fără linie de buget în 1C sau finanțare deja completată în ContaHub
        grant_of = dict(db.execute(select(BudgetLine.id, BudgetLine.grant_id).where(BudgetLine.id.in_([*shares, cnas_line]))).all())
        parts = {k: (v * 100 / total).quantize(CENT) for k, v in shares.items()}
        big = max(parts, key=lambda k: parts[k])
        parts[big] += Decimal(100) - sum(parts.values(), Decimal(0))
        for line, pct in parts.items():
            if pct > 0:
                cnas = cnas_line if cnas_line and grant_of.get(cnas_line) == grant_of[line] else None
                c.funding.append(ContractFunding(grant_id=grant_of[line], budget_line_id=line, cnas_budget_line_id=cnas,
                                                 share_percent=pct, valid_from=c.start_date))  # fmt: skip
        made += 1
    db.flush()
    return {"contracts": made}


CIVIL_KINDS = {"Transferarea pentru servicii expert"}


def _calculated_here(db: Session, c: Contract) -> bool:
    """Contractul are salarii calculate în ContaHub în luni închise (nu doar cele aduse din 1C): nu se mai schimbă la
    import. Lunile calculate aici, dar încă deschise, se recalculează după import."""
    from app.payroll.models import PayrollPeriod

    return any((e.calc_details or {}).get("source") != "1C" and closed
               for e, closed in db.execute(select(PayrollEntry, PayrollPeriod.is_closed)
                                           .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                                           .where(PayrollEntry.contract_id == c.id)).all())  # fmt: skip


def _job_on(jobs: list[Contract], when: date) -> Contract | None:
    """Locul de muncă de bază activ în luna dată (altfel cel mai apropiat contract al persoanei)."""
    active = [
        c
        for c in jobs
        if c.start_date <= when.replace(day=28)
        and (c.end_date is None or c.end_date >= when)
    ]
    for group in (
        [c for c in active if c.is_main_job],
        [c for c in active if c.type == ContractType.cim],
        active,
        sorted(jobs, key=lambda c: c.start_date),
    ):
        if group:
            return group[0]
    return None


def import_hr(
    db: Session,
    org_id: uuid.UUID,
    run: OnecImportRun,
    ib: Infobase,
    refs: dict,
) -> dict:
    """`refs`: (felul, GUID 1C) → id-ul ContaHub, din importul cataloagelor și al proiectelor."""
    persons = {g: i for (k, g), i in refs.items() if k == "person"}
    o = ib.objects
    names = ib.names
    stats: dict = {}

    # subdiviziunile (în ONG de obicei proiectele)
    deps: dict[str, uuid.UUID] = {}
    created = 0
    for d in o.get("Reference.ПодразделенияОрганизаций", []):
        if d["_folder"]:
            continue
        link = _link(db, org_id, "Catalog.ПодразделенияОрганизаций", d["_guid"])
        if link:
            deps[d["_guid"]] = link.local_id
            continue
        dep = Department(
            organization_id=org_id, name=d["_description"] or d["_code"] or "?"
        )
        db.add(dep)
        db.flush()
        _remember(
            db,
            org_id,
            run,
            "Catalog.ПодразделенияОрганизаций",
            d["_guid"],
            "departments",
            dep.id,
        )
        deps[d["_guid"]] = dep.id
        created += 1
    stats["departments"] = {"created": created}

    # istoria fiecărei angajări: angajarea, transferurile, eliberarea (în ordinea datelor)
    events: dict[str, list[tuple[date, str, dict]]] = defaultdict(list)
    for kind, key in (
        ("ПриемНаРаботу", "ДатаПриема"),
        ("КадровыйПеревод", "ДатаНачала"),
        ("Увольнение", "ДатаУвольнения"),
    ):
        for d in o.get(f"Document.{kind}", []):
            if _valid(d) and d.get("Сотрудник"):
                events[d["Сотрудник"]].append((d.get(key) or d["_date"], kind, d))

    # brutul lunar din salarii (pentru contractele în acord, fără tarif fix)
    accrued: dict[tuple[str, date], Decimal] = defaultdict(
        Decimal
    )  # (angajarea, luna) → brut
    by_month: dict[date, dict] = {}
    paid_as: dict[str, set[str]] = defaultdict(set)  # angajarea → felurile de calcul cu care a fost plătită
    for d in o.get("Document.НаправлениеНаВыплату", []):
        if not _valid(d) or not d.get("МесяцНачисления"):
            continue
        month = d["МесяцНачисления"].replace(day=1)
        for r in d["_parts"].get("Начисления", []):
            if r.get("Сотрудник"):
                accrued[(r["Сотрудник"], month)] += _money(r.get("Результат"))
                paid_as[r["Сотрудник"]].add(names.get(r.get("Начисление") or "", ""))
        by_month.setdefault(month, {})

    employees = {
        e["_guid"]: e for e in o.get("Reference.Сотрудники", []) if not e["_folder"]
    }

    def person_of_emp(e: dict) -> str:
        return e.get("ФизическоеЛицо") or ""

    contracts: dict[str, Contract] = {}
    civil_names: list[str] = []
    created = updated = 0
    no_person = []
    for g, emp in employees.items():
        evs = sorted(events.get(g, []), key=lambda x: x[0])
        months = sorted(m for (e, m) in accrued if e == g)
        if not evs and not months:
            continue  # angajare fără documente și fără salarii (de obicei marcată pentru ștergere)
        person_ref = emp.get("ФизическоеЛицо") or next(
            (d.get("ФизическоеЛицо") for _, _, d in evs if d.get("ФизическоеЛицо")),
            None,
        )
        person_id = persons.get(person_ref or "")
        if person_id is None:
            no_person.append(emp["_description"])
            continue
        start = end = number = position = dep = kind = None
        amount = Decimal(0)
        for when, what, d in evs:
            if what == "Увольнение":
                end = when
                continue
            if what == "ПриемНаРаботу":
                start = when
                number = d.get("ТрудовойДоговорНомер") or d["_number"]
                end = (
                    d.get("ДатаЗавершенияТрудовогоДоговора")
                    if d.get("СрочныйДоговор")
                    else None
                )
            elif d.get("ДатаЗавершенияТрудовогоДоговора") and d.get(
                "ИзменитьСведенияОДоговореКонтракте"
            ):
                end = d["ДатаЗавершенияТрудовогоДоговора"]
            if d.get("Должность"):
                position = names.get(d["Должность"], position)
            if d.get("Подразделение"):
                dep = deps.get(d["Подразделение"], dep)
            kind = d.get("ВидЗанятости") or kind
            for r in d["_parts"].get("Начисления", []):
                if (
                    names.get(r.get("Начисление")) in SALARY_KINDS
                    and r.get("Действие") != "Отменить"
                    and r.get("Размер")
                ):
                    amount = _money(r["Размер"])
                    # 1C calculează din indicatorul „Оклад” al rândului (ex. 4032,00), nu din „Размер” (4032,26)
                    for x in d["_parts"].get("Показатели", []):
                        if (
                            names.get(x.get("Показатель")) == "Оклад"
                            and x.get("ИдентификаторСтрокиВидаРасчета") == r.get("ИдентификаторСтрокиВидаРасчета")
                            and x.get("Значение")
                        ):
                            amount = _money(x["Значение"])
            if d.get("СовокупнаяТарифнаяСтавка") and not amount:
                amount = _money(d["СовокупнаяТарифнаяСтавка"])
        if start is None:
            start = months[0] if months else date.today()
        if not amount and months:
            amount = accrued[
                (g, months[-1])
            ]  # salariu în acord: brutul ultimei luni calculate
        kind = kind or emp.get("УдалитьВидЗанятости")
        cumul = CUMUL.get(kind or "", "baza")
        # 1C nu are contract civil: prestările (plătite doar ca „servicii expert”) erau trecute drept cumul la CIM
        civil = bool(paid_as[g]) and paid_as[g] <= CIVIL_KINDS
        if civil:
            civil_names.append(f"{emp['_description']} ({number or emp['_code'] or ''})")
        values = dict(person_id=person_id, type=ContractType.civil if civil else ContractType.cim,
                      is_main_job=cumul == "baza" and not civil, cumul_kind=None if civil else cumul,
                      department_id=dep, number=(number or emp["_code"] or "")[:60] or None, start_date=start,
                      end_date=end, gross_amount=amount, position=position)  # fmt: skip
        link = _link(db, org_id, "Catalog.Сотрудники", g)
        c = db.get(Contract, link.local_id) if link else None
        if c is None:
            c = Contract(**values)
            db.add(c)
            db.flush()
            _remember(db, org_id, run, "Catalog.Сотрудники", g, "contracts", c.id)
            created += 1
        else:
            for k, v in values.items():  # doar câmpurile goale: ce a corectat contabilul rămâne
                if getattr(c, k) is None and v is not None:
                    setattr(c, k, v)
            if civil and c.type == ContractType.cim and not _calculated_here(db, c):
                c.type, c.is_main_job, c.cumul_kind = ContractType.civil, False, None
            updated += 1
        contracts[g] = c
    db.flush()
    stats["contracts"] = {
        "created": created,
        "updated": updated,
        "without_person": no_person,
    }
    stats["funding"] = _funding(db, ib, refs, contracts, employees)
    # contracte în vigoare (fără eliberare în 1C) care n-au avut salariu în ultima lună calculată în 1C
    last_month = max((m for (_e, m) in accrued), default=None)
    stats["contracts"]["civil"] = sorted(civil_names)
    # rămase deschise în 1C (fără eliberare și fără dată de încetare), dar neplătite în ultima lună: se închid la
    # sfârșitul ultimei luni plătite, ca să nu intre în calculul lunilor următoare
    closed, open_unpaid = [], []
    dismissed = {d.get("Сотрудник") for d in o.get("Document.Увольнение", []) if _valid(d)}
    for g, c in contracts.items():
        paid = sorted(m for (e, m) in accrued if e == g and accrued[(e, m)])
        if not last_month or accrued.get((g, last_month), Decimal(0)) or (c.end_date and c.end_date <= last_month):
            continue
        label = f"{employees[g]['_description']} ({c.number or ''})"
        if c.end_date is None and g not in dismissed and paid and not _calculated_here(db, c):
            c.end_date = month_bounds(paid[-1].year, paid[-1].month)[1]
            closed.append(f"{label} — încheiat la {c.end_date:%d.%m.%Y}")
        else:
            open_unpaid.append(label)
    db.flush()
    stats["contracts"]["closed_at_last_pay"] = sorted(closed)
    stats["contracts"]["not_paid_last_month"] = sorted(open_unpaid)

    # cererile de scutire (în 1C sunt pe persoană) → scutiri pe locul de muncă de bază al persoanei din luna cererii
    created = 0
    by_person: dict[str, list[Contract]] = defaultdict(list)
    for g, c in contracts.items():
        by_person[person_of_emp(employees[g])].append(c)
    dependents_of: dict[
        str, int
    ] = {}  # persoana → numărul de persoane întreținute (din ultima cerere)
    claims = sorted((d for d in o.get("Document.ЗаявлениеНаПредоставлениеСтандартныхВычетовПоНДФЛ", []) if _valid(d)),
                    key=lambda d: d.get("Месяц") or d["_date"])  # fmt: skip
    for d in claims:
        since = (d.get("Месяц") or d["_date"]).replace(day=1)
        who = d.get("ФизическоеЛицо") or d.get("Сотрудник") or ""
        if who not in by_person and who in employees:
            who = person_of_emp(employees[who])
        dependents_of[who] = len(d["_parts"].get("ВычетыНаДетей", []))
        c = _job_on(by_person.get(who, []), since)
        if c is None or _link(
            db,
            org_id,
            "Document.ЗаявлениеНаПредоставлениеСтандартныхВычетовПоНДФЛ",
            d["_guid"],
        ):
            continue
        first = None
        if d.get("КодВычетаЛичный"):
            first = ExemptionClaim(
                person_id=c.person_id,
                contract_id=c.id,
                kind="personal",
                valid_from=since,
            )
            db.add(first)
        kids = d["_parts"].get("ВычетыНаДетей", [])
        if kids:
            dep_claim = ExemptionClaim(person_id=c.person_id, contract_id=c.id, kind="dependents",
                                       dependents_count=len(kids), valid_from=since)  # fmt: skip
            db.add(dep_claim)
            first = first or dep_claim
        db.flush()
        if first is not None:
            _remember(db, org_id, run, "Document.ЗаявлениеНаПредоставлениеСтандартныхВычетовПоНДФЛ", d["_guid"],
                      "exemption_claims", first.id)  # fmt: skip
            created += 1
    stats["exemptions"] = {"created": created}

    # salariile pe luni, cu cifrele din 1C
    gross: dict[date, dict[str, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )  # luna → angajare → brut
    person_of: dict[str, str] = {g: person_of_emp(e) for g, e in employees.items()}
    cum_exemption: dict[
        tuple[str, date], Decimal
    ] = {}  # (persoana, luna) → scutirea acordată de la începutul anului
    taxes: dict[date, dict[str, dict[str, Decimal]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(Decimal))
    )
    # data „Îndreptării către plată” = data reală a plății (IPC21 ia salariul în luna ei): (persoana, luna) → data
    paid_dates: dict[tuple[str, date], date] = {}
    for d in o.get("Document.НаправлениеНаВыплату", []):
        if not _valid(d) or not d.get("МесяцНачисления"):
            continue
        month = d["МесяцНачисления"].replace(day=1)
        when = d.get("_date")
        when = when.date() if hasattr(when, "date") and callable(when.date) else when
        for who in {r.get("ФизическоеЛицо") for r in d["_parts"].get("Налоги", []) + d["_parts"].get("Сотрудники", [])}:
            if who and when and ((who, month) not in paid_dates or when < paid_dates[(who, month)]):
                paid_dates[(who, month)] = when
        for r in d["_parts"].get("Начисления", []):
            if r.get("Сотрудник") in contracts:
                gross[month][r["Сотрудник"]] += _money(r.get("Результат"))
        for r in d["_parts"].get("Налоги", []):
            if r.get("ФизическоеЛицо"):
                taxes[month][r["ФизическоеЛицо"]][r.get("ВидНалога") or ""] += _money(
                    r.get("Результат")
                )
        # „ВычетыПН” = scutirea cumulată de la începutul anului, pe rândul impozitului fiecărei persoane
        line_person = {r.get("ИдентификаторСтрокиВидаРасчета"): r.get("ФизическоеЛицо") for r in d["_parts"].get("Налоги", [])
                       if r.get("ВидНалога") == "ПодоходныйНалог"}  # fmt: skip
        for r in d["_parts"].get("Показатели", []):
            who = line_person.get(r.get("ИдентификаторСтрокиВидаРасчета"))
            if (
                who
                and names.get(r.get("Показатель"), r.get("Показатель")) == "ВычетыПН"
            ):
                key = (who, month)
                cum_exemption[key] = max(
                    cum_exemption.get(key, Decimal(0)), _money(r.get("Значение"))
                )
    for kind in (
        "НачислениеЗарплаты",
        "Отпуск",
    ):  # CNAS angajator se calculează în aceste documente
        for d in o.get(f"Document.{kind}", []):
            if not _valid(d):
                continue
            month = (d.get("МесяцНачисления") or d["_date"]).replace(day=1)
            for r in d["_parts"].get("Налоги", []):
                if r.get("ФизическоеЛицо") and r.get("ВидНалога") == "СоциальныйФонд":
                    taxes[month][r["ФизическоеЛицо"]]["CNAS"] += _money(
                        r.get("Результат")
                    )

    # în 1C scutirea e a persoanei: dacă și-a schimbat locul de bază (contract nou) și 1C a acordat în continuare
    # scutirea, cererile trec și pe noul contract de bază, din prima lună a lui
    carried = 0

    def claims_of(c: Contract) -> list[ExemptionClaim]:
        return list(db.scalars(select(ExemptionClaim).where(ExemptionClaim.contract_id == c.id)))

    for who, jobs in by_person.items():
        mains = sorted((c for c in jobs if c.is_main_job and c.type == ContractType.cim), key=lambda c: c.start_date)
        for i, c in enumerate(mains[1:], 1):
            if claims_of(c):
                continue
            months = sorted(m for (p_, m) in cum_exemption if p_ == who)

            def grew(m: date) -> bool:  # scutirea cumulată pe an a crescut în luna m
                prev = [x for x in months if x.year == m.year and x < m]
                return cum_exemption[(who, m)] > (cum_exemption[(who, prev[-1])] if prev else Decimal(0))

            if not any(grew(m) for m in months if m >= c.start_date.replace(day=1)):
                continue
            src = next((cl for x in reversed(mains[:i]) if (cl := claims_of(x))), [])
            for e in src:
                if e.valid_to is not None and e.valid_to < c.start_date:
                    continue
                db.add(ExemptionClaim(person_id=c.person_id, contract_id=c.id, kind=e.kind, dependents_count=e.dependents_count,
                                      valid_from=max(e.valid_from, c.start_date)))  # fmt: skip
                carried += 1
    db.flush()
    stats["exemptions"]["carried_to_new_main_job"] = carried

    periods = entries = 0
    for month in sorted(gross):
        period = db.scalar(select(PayrollPeriod).where(PayrollPeriod.organization_id == org_id,
                                                       PayrollPeriod.year == month.year, PayrollPeriod.month == month.month))  # fmt: skip
        if period is not None and db.scalar(
            select(PayrollEntry.id).where(PayrollEntry.period_id == period.id).limit(1)
        ):
            # luna are deja salarii (importate sau calculate în ContaHub): nu se suprascrie; rândurile aduse din 1C
            # primesc doar data îndreptării către plată, dacă le lipsește
            for e, c in db.execute(select(PayrollEntry, Contract).join(Contract, Contract.id == PayrollEntry.contract_id)
                                   .where(PayrollEntry.period_id == period.id, PayrollEntry.paid_on.is_(None))).all():  # fmt: skip
                if (e.calc_details or {}).get("source") != "1C":
                    continue
                g = next((k for k, v in contracts.items() if v.id == c.id), None)
                when = paid_dates.get((person_of.get(g), month)) if g else None
                if when:
                    e.paid_on = when
            continue
        if period is None:
            period = PayrollPeriod(
                organization_id=org_id, year=month.year, month=month.month
            )
            db.add(period)
            db.flush()
        period.is_closed = True
        start, end = month_bounds(month.year, month.month)
        per_person: dict[str, dict[str, Decimal]] = defaultdict(dict)
        for g, amount in gross[month].items():
            per_person[person_of[g]][g] = amount
        for person, jobs in per_person.items():
            t = taxes[month][person]
            mains = [g for g in jobs if contracts[g].is_main_job] or list(jobs)
            split = {k: _split(t.get(src, Decimal(0)), jobs) for k, src in
                     (("income_tax", "ПодоходныйНалог"), ("cnam", "МедицинскоеСтрахованиеССотрудника"), ("cnas", "CNAS"))}  # fmt: skip
            prev = [
                m
                for (p, m) in cum_exemption
                if p == person and m.year == month.year and m < month
            ]
            before = cum_exemption[(person, max(prev))] if prev else Decimal(0)
            exemption = max(
                cum_exemption.get((person, month), before) - before, Decimal(0)
            )
            # partea pentru persoanele întreținute, după cotele anuale în vigoare (scutirea personală + n × întreținut)
            n_dep = dependents_of.get(person, 0)
            dep_part = Decimal(0)
            if exemption and n_dep:
                pers = rate_in_force(
                    db, "PERSONAL_EXEMPTION_YEAR", ContractType.cim, end
                ).value
                dep = (
                    rate_in_force(
                        db, "DEPENDENT_EXEMPTION_YEAR", ContractType.cim, end
                    ).value
                    * n_dep
                )
                dep_part = (exemption * dep / (pers + dep)).quantize(CENT)
            carrier = max(mains, key=lambda g: jobs[g])
            for g, amount in jobs.items():
                ex = exemption if g == carrier else Decimal(0)
                dep_ex = dep_part if g == carrier else Decimal(0)
                tax, cnam, cnas = (
                    split["income_tax"][g],
                    split["cnam"][g],
                    split["cnas"][g],
                )
                db.add(PayrollEntry(period_id=period.id, contract_id=contracts[g].id, income_code="SAL",
                                    period_start=max(start, contracts[g].start_date), period_end=end,
                                    insured_category="angajat", cnas_base=amount, gross=amount,
                                    cnas_tariff=(cnas * 100 / amount).quantize(CENT) if amount else None,
                                    personal_exemption=ex - dep_ex, dependents_exemption=dep_ex,
                                    taxable_income=max(amount - ex - cnam, Decimal(0)), income_tax=tax,
                                    cnam_employee=cnam, cnas_employer=cnas, net=amount - tax - cnam,
                                    paid_on=paid_dates.get((person, month)),
                                    calc_details={"source": "1C", "note": "cifrele din 1C (НаправлениеНаВыплату)",
                                                  # la rândurile din 1C câmpurile scutirii țin scutirea LUNII
                                                  "exemption_month": str(ex),
                                                  "exemption_cumulative": str(cum_exemption.get((person, month), before))
                                                  if g == carrier else "0"}))  # fmt: skip
                entries += 1
        periods += 1
    db.flush()
    stats["payroll_1c_payments"] = attach_1c_payments(db, org_id, ib)
    stats["payroll"] = {"months": periods, "entries": entries,
                        "first_month": min(gross).isoformat() if gross else None}  # fmt: skip
    stats["absences"] = _import_leaves(db, org_id, run, ib, contracts)
    from app.onec_import.infobase_records import import_records

    stats.update(import_records(db, org_id, run, ib, refs, contracts, deps))  # ordine, pontaje, borderouri, popriri …
    return stats


def _import_leaves(db: Session, org_id: uuid.UUID, run: OnecImportRun, ib: Infobase, contracts: dict[str, Contract]) -> dict:
    """Concediile din 1C (Отпуск) → „Foaie de boală, concediu”: câte un document pe fiecare contract din rândurile
    lui, cu sumele calculate de 1C (nu se recalculează). Salariul lunii vine deja din 1C, deci rândurile pe luni
    țin doar zilele, pentru pontaj și pentru media zilnică a concediilor următoare."""
    from app.l5.models import Absence, AbsenceMonth
    from app.l5.service import month_range, paid_leave_days, working_days_between

    created = skipped = 0
    for d in ib.objects.get("Document.Отпуск", []):
        if not _valid(d):
            continue
        start, end = d.get("ДатаНачалаОсновногоОтпуска"), d.get("ДатаОкончанияОсновногоОтпуска")
        if not start or not end or end < start:
            skipped += 1
            continue
        if _link(db, org_id, "Absence.Отпуск", d["_guid"]):
            continue  # adus la un import anterior
        per_job: dict[str, Decimal] = defaultdict(Decimal)
        for r in d["_parts"].get("Начисления", []):
            if r.get("Сотрудник") in contracts:
                per_job[r["Сотрудник"]] += _money(r.get("Результат"))
        jobs = {g: a for g, a in per_job.items() if a > 0} or (
            {d["Сотрудник"]: _money(d.get("Начислено"))} if d.get("Сотрудник") in contracts else {})
        if not jobs:
            skipped += 1
            continue
        days = int(d.get("КоличествоДнейОсновногоОтпуска") or (end - start).days + 1)
        # baza mediei din 1C: venitul lunilor pe fiecare angajare și zilele lunilor (calendaristice − sărbători)
        time_rows = {r["Период"]: r for r in d["_parts"].get("ОтработанноеВремяДляСреднегоОбщий", []) if r.get("Период")}
        base_sum: dict[tuple[str, date], Decimal] = defaultdict(Decimal)
        for r in d["_parts"].get("СреднийЗаработокОбщий", []):
            if r.get("Период") and r.get("Сотрудник"):
                base_sum[(r["Сотрудник"], r["Период"])] += _money(r.get("Сумма"))
        first = None
        for g, amount in jobs.items():
            c = contracts[g]
            overlap = db.scalar(select(Absence.id).where(Absence.contract_id == c.id, Absence.start_date <= end,
                                                         Absence.end_date >= start).limit(1))  # fmt: skip
            if overlap:
                skipped += 1
                continue
            paid_days = paid_leave_days(start, end) or days  # pentru împărțirea pe luni
            months_1c = [{"year": p_.year, "month": p_.month, "gross": str(base_sum.get((g, p_), Decimal(0))),
                          "calendar": int(t.get("ОтработаноДнейКалендарных") or 0), "holidays": int(t.get("ПраздничныхДней") or 0),
                          "worked": int(t.get("ОтработаноДней") or 0), "norm": int(t.get("НормаДней") or 0)}
                         for p_, t in sorted(time_rows.items())]  # fmt: skip
            base_total = sum((Decimal(m["gross"]) for m in months_1c), Decimal(0))
            base_days = sum((Decimal(m["calendar"] - m["holidays"]) for m in months_1c), Decimal(0))
            ab = Absence(organization_id=org_id, kind="vacation", number=d["_number"], contract_id=c.id,
                         start_date=start, end_date=end, calendar_days=(end - start).days + 1,
                         base_total=base_total or None, base_days=base_days or None,
                         avg_daily=(amount / days).quantize(CENT) if days else None,  # zilele plătite de 1C
                         amount=amount, employer_amount=amount,
                         details={"source": "1C", "paid_days": days, "months": months_1c,
                                  "holidays_in": int(d.get("ПраздничныхДнейВПериодОтпуска") or 0),
                                  "avg_daily_1c": str(_money(d.get("СреднийЗаработок"))), "total_1c": str(_money(d.get("Начислено")))},
                         note="din 1C (Отпуск)")  # fmt: skip
            db.add(ab)
            db.flush()
            months = list(month_range(start, end))
            left = amount
            for i, (y, m) in enumerate(months):
                a, b = max(start, date(y, m, 1)), min(end, month_bounds(y, m)[1])
                pay = left if i == len(months) - 1 else (amount * paid_leave_days(a, b) / paid_days).quantize(CENT)
                left -= pay
                db.add(AbsenceMonth(absence_id=ab.id, contract_id=c.id, year=y, month=m,
                                    working_days=working_days_between(a, b), extra_gross=pay))  # fmt: skip
            first = first or ab.id
            created += 1
        if first:
            _remember(db, org_id, run, "Absence.Отпуск", d["_guid"], "l5_absences", first)  # documentul contabil e deja „Document.Отпуск”
    db.flush()
    return {"created": created, "skipped": skipped}
