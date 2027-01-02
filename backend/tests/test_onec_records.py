"""Importul din 1C al documentelor fără înregistrări proprii: ordine de personal, pontaj, borderou de plată în bancă,
titlu executoriu, factură fiscală primită, contracte cu partenerii și lista rapoartelor 1C (date inventate)."""

import uuid
from datetime import date
from decimal import Decimal as D

from sqlalchemy import func, select

from app.l2.models import CounterpartyAgreement
from app.l5.models import Garnishment, HrOrder, PaySheet, PaySheetLine
from app.l6.models import VatInvoice
from app.onec_import.infobase_import import run_import
from app.payroll.models import Contract, Timesheet
from tests.conftest import make_org, make_user
from tests.test_onec_infobase_hr import E, P, _doc, _ib

CP, AG, TS, VS, IL, SF, FIRE, JAVKA, OFF, LEAVE = (str(uuid.uuid4()) for _ in range(10))


def _ib_records():
    ib = _ib()
    ib.catalogs["counterparty"] = [{"guid": CP, "code": "1", "name": "Furnizor Demo SRL", "idno": "1099000000002"}]
    ib.names.update({JAVKA: "Явка", OFF: "Выходные дни", LEAVE: "Отпуск"})
    cells = {}
    for d in range(1, 31):
        day = date(2026, 9, d)
        kind = LEAVE if d in (28, 29, 30) else OFF if day.weekday() >= 5 else JAVKA
        cells[f"ВидВремени{d}"] = kind
        cells[f"Часов{d}"] = D(8) if kind == JAVKA else D(0)
    ib.objects.update({
        "Document.Увольнение": [_doc(FIRE, Сотрудник=E, ФизическоеЛицо=P, ДатаУвольнения=date(2026, 9, 30),
                                     _date=date(2026, 9, 30), КоличествоДнейОстаткаОтпуска=D(3))],
        "Document.ТабельУчетаРабочегоВремени": [_doc(TS, _date=date(2026, 9, 30), ПериодРегистрации=date(2026, 9, 1),
                                                     ДатаНачалаПериода=date(2026, 9, 1), ДатаОкончанияПериода=date(2026, 9, 30),
                                                     _parts={"ДанныеОВремени": [{"Сотрудник": E, **cells}]})],
        "Document.ВедомостьНаВыплатуЗарплатыВБанк": [_doc(VS, _date=date(2026, 9, 10), ПериодРегистрации=date(2026, 8, 1),
                                                          СуммаПоДокументу=D("8489.80"), _parts={
            "Состав": [{"ФизическоеЛицо": P, "НомерЛицевогоСчета": "MD00AA0000000000000000001"}],
            "Зарплата": [{"Сотрудник": E, "ФизическоеЛицо": P, "КВыплате": D("8489.80")}]})],
        "Document.ИсполнительныйЛист": [_doc(IL, ФизическоеЛицо=P, ДатаДействия=date(2026, 9, 1), ДатаОкончания=None,
                                             СпособРасчета="Процентом", Процент=D(20), Сумма=D(0), Предел=D(5000))],
        "Document.СчетФактураПолученный": [_doc(SF, Контрагент=CP, НомерВходящегоДокумента="EA0000001",
                                                ДатаВходящегоДокумента=date(2026, 9, 5), СуммаДокумента=D(1200),
                                                СуммаНДСДокумента=D(200))],
        "Reference.ДоговорыКонтрагентов": [_doc(AG, _owner=CP, _description="Contract nr. 5", Номер="5",
                                                Дата=date(2026, 1, 10), ВидДоговора="СПоставщиком")],
        "Document.РегламентированныйОтчет": [_doc(str(uuid.uuid4()), posted=False, НаименованиеОтчета="IPC",
                                                  ПредставлениеПериода="Сентябрь 2026", ДатаНачала=date(2026, 9, 1),
                                                  ДатаОкончания=date(2026, 9, 30))],
    })  # fmt: skip
    return ib


def test_documentele_fara_inregistrari_din_1c(db):
    user = make_user(db, "ibrec@exemplu.md")
    org = make_org(db, user, "AO Import Fișe")
    hr = run_import(db, organization_id=org.id, user_id=user.id, ib=_ib_records()).stats["hr"]
    assert hr["hr_orders"] == {"created": 2, "skipped": 0} and hr["timesheets"] == {"created": 1}
    assert hr["pay_sheets"] == {"created": 1} and hr["garnishments"] == {"created": 1, "skipped": 0}
    assert hr["vat_invoices"] == {"created": 1} and hr["agreements"] == {"created": 1, "skipped": 0}
    assert hr["reports_1c"] == [{"name": "IPC", "period": "Сентябрь 2026", "from": "2026-09-01", "to": "2026-09-30"}]

    contract = db.scalar(select(Contract).join(Contract.person).where(Contract.person.has(organization_id=org.id)))
    orders = {o.kind: o for o in db.scalars(select(HrOrder).where(HrOrder.organization_id == org.id))}
    assert orders["hire"].new_contract_id == contract.id and orders["hire"].gross_amount == D("10000.26")
    assert orders["dismissal"].contract_id == contract.id and orders["dismissal"].unused_leave_days == D(3)

    ts = db.scalar(select(Timesheet).where(Timesheet.organization_id == org.id))
    row = ts.rows[0]
    assert (ts.year, ts.month, ts.status, ts.period_kind) == (2026, 9, "validated", "month")
    assert row["contract_id"] == str(contract.id) and row["grant_id"] == str(contract.funding[0].grant_id)
    assert row["cells"][0] == {"c": "", "h": "8"} and row["cells"][4] == {"c": "", "h": None}  # 5.09 e sâmbătă
    assert row["cells"][27] == {"c": "C", "h": None} and len(row["cells"]) == 30  # concediu anual

    sheet = db.scalar(select(PaySheet).where(PaySheet.organization_id == org.id))
    line = db.scalar(select(PaySheetLine).where(PaySheetLine.sheet_id == sheet.id))
    assert (sheet.kind, sheet.year, sheet.month, sheet.total, sheet.status) == ("bank", 2026, 8, D("8489.80"), "paid")
    assert (line.amount, line.status, line.paid_date) == (D("8489.80"), "paid", date(2026, 9, 10))

    g = db.scalar(select(Garnishment).where(Garnishment.organization_id == org.id))
    assert (g.method, g.value, g.total_limit, g.is_active) == ("percent", D(20), D(5000), True)
    inv = db.scalar(select(VatInvoice).where(VatInvoice.organization_id == org.id))
    assert (inv.direction, inv.number, inv.base, inv.vat_amount, inv.vat_rate) == ("received", "EA0000001", D(1000), D(200), D(20))
    ag = db.scalar(select(CounterpartyAgreement).where(CounterpartyAgreement.organization_id == org.id))
    assert (ag.number, ag.kind, ag.agreement_date, ag.counterparty_id) == ("5", "supplier", date(2026, 1, 10), inv.counterparty_id)

    again = run_import(db, organization_id=org.id, user_id=user.id, ib=_ib_records()).stats["hr"]  # repetat: nimic nou
    assert again["hr_orders"]["created"] == again["timesheets"]["created"] == again["vat_invoices"]["created"] == 0
    for model in (HrOrder, Timesheet, PaySheet, Garnishment, VatInvoice, CounterpartyAgreement):
        assert db.scalar(select(func.count()).select_from(model).where(model.organization_id == org.id)) == 1 + (model is HrOrder)

