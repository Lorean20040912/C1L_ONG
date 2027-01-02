"""Documentele 1C care nu au înregistrări contabile proprii, aduse ca fișe ContaHub: ordinele de personal (angajare,
transfer, eliberare), pontajele (Табель), borderourile de plată în bancă, titlurile executorii (popririle), facturile
fiscale primite și contractele cu partenerii. Fiecare document se aduce o singură dată (legătura GUID → fișă); ce a
schimbat contabilul după import rămâne. Rapoartele 1C (РегламентированныйОтчет) nu au conținut citibil în copie:
se întorc doar ca listă (denumire, perioadă), iar ContaHub le reface din contabilitate."""

import calendar
import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.l2.models import CounterpartyAgreement
from app.l5.models import Garnishment, HrOrder, PaySheet, PaySheetLine
from app.l6.models import VatInvoice
from app.onec_import.infobase import Infobase
from app.onec_import.infobase_hr import CUMUL, SALARY_KINDS, _link, _money, _remember, _valid
from app.onec_import.models import OnecImportRun
from app.payroll.models import Contract, Timesheet

ORDERS = (("ПриемНаРаботу", "hire"), ("КадровыйПеревод", "transfer"), ("Увольнение", "dismissal"))
# felul timpului din pontajul 1C → codul zilei din pontajul ContaHub (zilele lucrate rămân cu ore, fără cod)
TIME_KINDS = {"Явка": "", "Выходные дни": "", "Праздники": "Sn", "Отпуск": "C", "Отпуск основной": "C",
              "Отпуск без сохранения оплаты": "Cn", "Отпуск по беременности и родам": "Cc", "Отпуск по уходу за ребенком": "Cc",
              "Учебный отпуск": "Cs", "Болезнь": "Cm", "Больничный": "Cm", "Командировка": "D", "Неявки по невыясненным причинам": "A",
              "Прогулы": "A", "Простой": "St"}  # fmt: skip
AGREEMENT_KINDS = {"СПоставщиком": "supplier", "СПокупателем": "customer", "СКомитентом": "commission_principal",
                   "СКомиссионером": "commission_agent"}  # fmt: skip


def import_records(db: Session, org_id: uuid.UUID, run: OnecImportRun, ib: Infobase, refs: dict,
                   contracts: dict[str, Contract], deps: dict[str, uuid.UUID]) -> dict:  # fmt: skip
    persons = {g: i for (k, g), i in refs.items() if k == "person"}
    return {
        "hr_orders": _orders(db, org_id, run, ib, contracts, deps),
        "timesheets": _timesheets(db, org_id, run, ib, contracts),
        "pay_sheets": _pay_sheets(db, org_id, run, ib, persons, deps),
        "garnishments": _garnishments(db, org_id, run, ib, persons),
        "vat_invoices": _vat_invoices(db, org_id, run, ib, refs),
        "agreements": _agreements(db, org_id, run, ib, refs),
        "reports_1c": [{"name": d.get("НаименованиеОтчета") or "", "period": d.get("ПредставлениеПериода") or "",
                        "from": str(d.get("ДатаНачала") or ""), "to": str(d.get("ДатаОкончания") or "")}
                       for d in ib.objects.get("Document.РегламентированныйОтчет", []) if not d["_marked"]],  # fmt: skip
    }


def _once(db: Session, org_id: uuid.UUID, kind: str, d: dict) -> bool:
    return _link(db, org_id, kind, d["_guid"]) is None


def _orders(db, org_id, run, ib, contracts, deps) -> dict:
    names = ib.names
    made = skipped = 0
    for kind, code in ORDERS:
        for d in ib.objects.get(f"Document.{kind}", []):
            if not _valid(d) or not _once(db, org_id, f"HrOrder.{kind}", d):
                continue
            c = contracts.get(d.get("Сотрудник") or "")
            if c is None:
                skipped += 1
                continue
            gross = None
            for r in d["_parts"].get("Начисления", []):
                if names.get(r.get("Начисление") or "") in SALARY_KINDS and r.get("Действие") not in ("Отменить", "Прекратить") and r.get("Размер"):
                    gross = _money(r["Размер"])
            reason = {"dismissal": names.get(d.get("СтатьяТКРФ") or "") or d.get("ОснованиеУвольнения"),
                      "transfer": d.get("ПричинаПеревода") or d.get("ОснованиеПеревода")}.get(code)  # fmt: skip
            order = HrOrder(organization_id=org_id, kind=code, number=(d["_number"] or "")[:40] or None, order_date=d["_date"],
                            person_id=c.person_id, contract_id=None if code == "hire" else c.id,
                            new_contract_id=c.id if code == "hire" else None,
                            department_id=deps.get(d.get("Подразделение") or "") or c.department_id,
                            position=names.get(d.get("Должность") or "") or (c.position if code != "dismissal" else None),
                            gross_amount=gross, cumul_kind=CUMUL.get(d.get("ВидЗанятости") or "") if code != "dismissal" else None,
                            reason=(str(reason)[:300] if reason else None),
                            unused_leave_days=_money(d["КоличествоДнейОстаткаОтпуска"]) if d.get("КоличествоДнейОстаткаОтпуска") else None)  # fmt: skip
            db.add(order)
            db.flush()
            _remember(db, org_id, run, f"HrOrder.{kind}", d["_guid"], "l5_hr_orders", order.id)
            made += 1
    return {"created": made, "skipped": skipped}


def _timesheets(db, org_id, run, ib, contracts) -> dict:
    names = ib.names
    made = 0
    for d in ib.objects.get("Document.ТабельУчетаРабочегоВремени", []):
        if not _valid(d) or not _once(db, org_id, "Timesheet.Табель", d):
            continue
        month = d.get("ПериодРегистрации") or d["_date"]
        y, m = month.year, month.month
        n = calendar.monthrange(y, m)[1]
        a, b = d.get("ДатаНачалаПериода") or date(y, m, 1), d.get("ДатаОкончанияПериода") or date(y, m, n)
        rows = []
        for r in d["_parts"].get("ДанныеОВремени", []):
            c = contracts.get(r.get("Сотрудник") or "")
            if c is None:
                continue
            cells = []
            for i in range(1, n + 1):
                kind = names.get(r.get(f"ВидВремени{i}") or "", "")
                hours = Decimal(str(r.get(f"Часов{i}") or 0))
                code = TIME_KINDS.get(kind, "")
                worked = kind == "Явка" and hours > 0
                cells.append({"c": code, "h": format(hours.normalize(), "f") if worked else None})
            # proiectul rândului: finanțarea contractului din luna pontajului, când e una singură
            funding = [f for f in c.funding if f.valid_from <= b and (f.valid_to is None or f.valid_to >= a)]
            one = funding[0] if len(funding) == 1 else None
            rows.append({"contract_id": str(c.id), "grant_id": str(one.grant_id) if one and one.grant_id else None,
                         "budget_line_id": str(one.budget_line_id) if one and one.budget_line_id else None, "share": "100",
                         "description": None, "cells": cells})  # fmt: skip
        dep = names.get(d.get("Подразделение") or "")
        ts = Timesheet(organization_id=org_id, year=y, month=m, doc_number=(d["_number"] or "")[:40] or None, doc_date=d["_date"],
                       status="validated", period_kind="month" if (a, b) == (date(y, m, 1), date(y, m, n)) else "custom",
                       period_from=a, period_to=b, approver_name=names.get(d.get("Руководитель") or "") or None,
                       approver_position=names.get(d.get("ДолжностьРуководителя") or "") or None,
                       comment=f"din 1C{f' (subdiviziunea {dep})' if dep else ''}"[:1000], rows=rows)  # fmt: skip
        db.add(ts)
        db.flush()
        _remember(db, org_id, run, "Timesheet.Табель", d["_guid"], "timesheets", ts.id)
        made += 1
    return {"created": made}


def _pay_sheets(db, org_id, run, ib, persons, deps) -> dict:
    made = 0
    for d in ib.objects.get("Document.ВедомостьНаВыплатуЗарплатыВБанк", []):
        if not _valid(d) or not _once(db, org_id, "PaySheet.ВедомостьВБанк", d):
            continue
        month = d.get("ПериодРегистрации") or d["_date"]
        account = {r.get("ФизическоеЛицо"): r.get("НомерЛицевогоСчета") for r in d["_parts"].get("Состав", [])}
        per_person: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
        iban: dict[uuid.UUID, str | None] = {}
        for r in d["_parts"].get("Зарплата", []):
            pid = persons.get(r.get("ФизическоеЛицо") or "")
            if pid is None:
                continue
            per_person[pid] += _money(r.get("КВыплате"))
            iban[pid] = r.get("НомерЛицевогоСчета") or account.get(r.get("ФизическоеЛицо"))
        total = _money(d.get("СуммаПоДокументу")) or sum(per_person.values(), Decimal(0))
        sheet = PaySheet(organization_id=org_id, kind="bank", year=month.year, month=month.month, number=(d["_number"] or "")[:40] or None,
                         sheet_date=d["_date"], status="paid", department_id=deps.get(d.get("Подразделение") or ""), total=total,
                         note="din 1C (borderou de plată în bancă)")  # fmt: skip
        db.add(sheet)
        db.flush()
        for pid, amount in per_person.items():
            db.add(PaySheetLine(sheet_id=sheet.id, person_id=pid, net=amount, amount=amount, status="paid",
                                iban=(iban.get(pid) or None), paid_date=d["_date"]))  # fmt: skip
        db.flush()
        _remember(db, org_id, run, "PaySheet.ВедомостьВБанк", d["_guid"], "l5_pay_sheets", sheet.id)
        made += 1
    return {"created": made}


def _garnishments(db, org_id, run, ib, persons) -> dict:
    names = ib.names
    made = skipped = 0
    for d in ib.objects.get("Document.ИсполнительныйЛист", []):
        if not _valid(d) or not _once(db, org_id, "Garnishment.ИсполнительныйЛист", d):
            continue
        pid = persons.get(d.get("ФизическоеЛицо") or "")
        if pid is None:
            skipped += 1
            continue
        way = d.get("СпособРасчета") or ""
        if way == "Процентом":
            method, value = "percent", _money(d.get("Процент"))
        elif way == "Долей" and d.get("Знаменатель"):
            method, value = "percent", (Decimal(str(d.get("Числитель") or 0)) * 100 / Decimal(str(d["Знаменатель"]))).quantize(Decimal("0.01"))
        else:
            method, value = "fixed", _money(d.get("Сумма"))
        end = d.get("ДатаОкончания")
        g = Garnishment(organization_id=org_id, person_id=pid, number=(d["_number"] or "")[:40] or None,
                        issuer=names.get(d.get("Получатель") or "") or None, kind="debt", method=method, value=value,
                        total_limit=_money(d["Предел"]) if d.get("Предел") else None, valid_from=d.get("ДатаДействия") or d["_date"],
                        valid_to=end, beneficiary_name=names.get(d.get("Получатель") or "") or None,
                        is_active=end is None or end >= date.today())  # fmt: skip
        db.add(g)
        db.flush()
        _remember(db, org_id, run, "Garnishment.ИсполнительныйЛист", d["_guid"], "l5_garnishments", g.id)
        made += 1
    return {"created": made, "skipped": skipped}


def _vat_invoices(db, org_id, run, ib, refs) -> dict:
    made = 0
    for d in ib.objects.get("Document.СчетФактураПолученный", []):
        if not _valid(d) or not _once(db, org_id, "VatInvoice.СчетФактураПолученный", d):
            continue
        total, vat = _money(d.get("СуммаДокумента")), _money(d.get("СуммаНДСДокумента"))
        base = total - vat
        rate = (vat * 100 / base).quantize(Decimal("1")) if base and vat else Decimal(0)
        source = _link(db, org_id, "Document.ПоступлениеТоваровУслуг", d.get("ДокументОснование") or "") if d.get("ДокументОснование") else None
        number = (d.get("НомерВходящегоДокумента") or d["_number"] or "1C").strip()
        inv = VatInvoice(organization_id=org_id, source_document_id=source.local_id if source else None, direction="received",
                         kind="regular" if vat else "exempt", number=number[:60], issue_date=d.get("ДатаВходящегоДокумента") or d["_date"],
                         counterparty_id=refs.get(("counterparty", d.get("Контрагент") or "")), base=base, vat_rate=rate,
                         vat_amount=vat, status="posted", note="din 1C (factura fiscală primită)")  # fmt: skip
        db.add(inv)
        db.flush()
        _remember(db, org_id, run, "VatInvoice.СчетФактураПолученный", d["_guid"], "vat_invoices", inv.id)
        made += 1
    return {"created": made}


def _agreements(db, org_id, run, ib, refs) -> dict:
    made = skipped = 0
    for d in ib.objects.get("Reference.ДоговорыКонтрагентов", []):
        if d["_folder"] or d["_marked"] or not _once(db, org_id, "Catalog.ДоговорыКонтрагентов", d):
            continue
        cp = refs.get(("counterparty", d.get("_owner") or ""))
        if cp is None:
            skipped += 1
            continue
        title = (d.get("_description") or "").strip()
        currency = (ib.names.get(d.get("ВалютаВзаиморасчетов") or "", "MDL") or "MDL")[:3]
        a = CounterpartyAgreement(organization_id=org_id, counterparty_id=cp, number=(d.get("Номер") or title or "1C")[:60],
                                  name=title or None, agreement_date=d.get("Дата") or None, valid_until=d.get("СрокДействия") or None,
                                  kind=AGREEMENT_KINDS.get(d.get("ВидДоговора") or "", "other"), currency=currency,
                                  conventional_units=bool(d.get("РасчетыВУсловныхЕдиницах")),
                                  is_default=title.lower().startswith(("основной", "без договора")), notes="din 1C")  # fmt: skip
        db.add(a)
        db.flush()
        _remember(db, org_id, run, "Catalog.ДоговорыКонтрагентов", d["_guid"], "counterparty_agreements", a.id)
        made += 1
    return {"created": made, "skipped": skipped}
