"""Importul complet din baza 1C: proiecte → granturi, angajări → contracte, salariile lunii cu cifrele din 1C
(scutirea cumulată devine lunară), finanțarea contractului din liniile de buget; fără dubluri (date inventate)."""

import uuid
from datetime import date
from decimal import Decimal as D

from sqlalchemy import func, select

from app.activity_kinds.models import ActivityKind
from app.grants.models import BudgetLine, Grant
from app.onec_import.infobase import Entry, Infobase
from app.onec_import.infobase_import import run_import
from app.payroll.models import Contract, ExemptionClaim, PayrollEntry, PayrollPeriod, Person
from app.posting.models import EntryLine
from tests.conftest import make_org, make_user

P, E, PR, BL, BL2, NZ8, NZ9, NV8, NV9, HIRE, CLAIM = (str(uuid.uuid4()) for _ in range(11))
SAL, OKLAD = str(uuid.uuid4()), str(uuid.uuid4())


def _doc(guid, posted=True, **kw):
    return {"_guid": guid, "_posted": posted, "_marked": False, "_number": "1", "_code": "", "_description": "",
            "_folder": False, "_date": kw.pop("_date", date(2026, 8, 31)), "_parts": kw.pop("_parts", {}),
            "_owner": kw.pop("_owner", None), "_parent": None, **kw}  # fmt: skip


def _nv(guid, month, gross, tax, cnam, cum_ex):
    return _doc(guid, МесяцНачисления=month, СуммаКВыплате=gross - tax - cnam, _parts={
        "Начисления": [{"Сотрудник": E, "Начисление": SAL, "Результат": gross}],
        "ФизическиеЛица": [{"ФизическоеЛицо": P}],
        "Налоги": [{"ФизическоеЛицо": P, "ВидНалога": "ПодоходныйНалог", "Результат": tax, "ИдентификаторСтрокиВидаРасчета": D(3000001)},
                   {"ФизическоеЛицо": P, "ВидНалога": "МедицинскоеСтрахованиеССотрудника", "Результат": cnam}],
        "Показатели": [{"Показатель": "ВычетыПН", "Значение": cum_ex, "ИдентификаторСтрокиВидаРасчета": D(3000001)}]})  # fmt: skip


def _ib() -> Infobase:
    ib = Infobase(organizations=[{"guid": str(uuid.uuid4()), "name": "AO Demo", "idno": "1099000000001"}])
    ib.accounts = [{"code": c, "name": c, "kind": "active_passive", "off_balance": False, "currency": False, "quantity": False}
                   for c in ("712", "531.1", "533.1")]  # fmt: skip
    ib.catalogs = {"counterparty": [], "item": [], "fixed_asset": [],
                   "person": [{"guid": P, "code": "1", "name": "Ionescu Ana", "idno": "2099000000013"}]}  # fmt: skip
    ib.names = {SAL: "Оплата по окладу", OKLAD: "Оклад", "ВычетыПН": "ВычетыПН"}
    ib.objects = {
        "Reference.НКО_Проекты": [_doc(PR, _code="001_26", _description="Proiect demo", СуммаПроекта=D(100000),
                                       ВидФинансирования="Гранты"),
                                  _doc(str(uuid.uuid4()), _code="003_99", _description="Activitate proprie demo",
                                       ВидФинансирования="ФинансированиеОтУчредителя")],
        "Reference.НКО_БюджетныеЛинии": [_doc(BL, _code="000000001", _description="1. Resurse umane", _owner=PR),
                                          _doc(BL2, _code="000000002", _description="1.2 Contribuții", _owner=PR)],
        "Reference.Сотрудники": [_doc(E, _code="0001", _description="Ionescu Ana", ФизическоеЛицо=P)],
        "Document.ПриемНаРаботу": [_doc(HIRE, Сотрудник=E, ФизическоеЛицо=P, ДатаПриема=date(2026, 8, 1),
                                        ВидЗанятости="ОсновноеМестоРаботы", ТрудовойДоговорНомер="7", _parts={
            "Начисления": [{"Начисление": SAL, "Размер": D("10000.26"), "ИдентификаторСтрокиВидаРасчета": D(1)}],
            "Показатели": [{"Показатель": OKLAD, "Значение": D("10000.0"), "ИдентификаторСтрокиВидаРасчета": D(1)}]})],
        "Document.ЗаявлениеНаПредоставлениеСтандартныхВычетовПоНДФЛ": [_doc(CLAIM, Сотрудник=P, Месяц=date(2026, 8, 1),
                                                                             КодВычетаЛичный="Личное освобождение")],
        "Document.НачислениеЗарплаты": [
            _doc(NZ8, МесяцНачисления=date(2026, 8, 1), _parts={"Начисления": [{"Сотрудник": E, "Результат": D(10000)}],
                 "Налоги": [{"ФизическоеЛицо": P, "ВидНалога": "СоциальныйФонд", "Результат": D(2400)}]}),
            _doc(NZ9, МесяцНачисления=date(2026, 9, 1), _parts={"Начисления": [{"Сотрудник": E, "Результат": D(10000)}],
                 "Налоги": [{"ФизическоеЛицо": P, "ВидНалога": "СоциальныйФонд", "Результат": D(2400)}]})],
        "Document.НаправлениеНаВыплату": [_nv(NV8, date(2026, 8, 1), D(10000), D("610.20"), D(900), D(4950)),
                                          _nv(NV9, date(2026, 9, 1), D(10000), D("907.20"), D(900), D(7425))],
    }  # fmt: skip
    ib.documents = {NZ8: {"type": "НачислениеЗарплаты", "number": "1", "date": date(2026, 8, 31)},
                    NZ9: {"type": "НачислениеЗарплаты", "number": "2", "date": date(2026, 9, 30)}}
    ib.entries = [
        Entry(NZ8, "НачислениеЗарплаты", date(2026, 8, 31), 1, "712", "531.1", D(10000), sub_dt=[("budget_line", BL)], sub_ct=[("person", P)]),
        Entry(NZ8, "НачислениеЗарплаты", date(2026, 8, 31), 2, "712", "533.1", D(2400), sub_dt=[("budget_line", BL2)]),
        Entry(NZ9, "НачислениеЗарплаты", date(2026, 9, 30), 1, "712", "531.1", D(10000), sub_dt=[("budget_line", BL)], sub_ct=[("person", P)]),
        Entry(NZ9, "НачислениеЗарплаты", date(2026, 9, 30), 2, "712", "533.1", D(2400), sub_dt=[("budget_line", BL2)]),
    ]  # fmt: skip
    return ib


def test_personalul_salariile_si_proiectele_din_1c(db):
    user = make_user(db, "ibhr@exemplu.md")
    org = make_org(db, user, "AO Import Complet")
    run = run_import(db, organization_id=org.id, user_id=user.id, ib=_ib())
    hr = run.stats["hr"]
    assert set(run.stats["features"]) == {"payroll", "ngo_grants"}  # fila „Salarii” și „Granturi” apar
    assert hr["contracts"]["created"] == 1 and hr["payroll"] == {"months": 2, "entries": 2, "first_month": "2026-08-01"}
    grant = db.scalar(select(Grant).where(Grant.organization_id == org.id, Grant.code == "001_26"))
    # „finanțare de la fondator” fără linii și fără cheltuieli = subdiviziune a activității economice, nu grant
    assert db.scalar(select(Grant).where(Grant.organization_id == org.id, Grant.code == "003_99")) is None
    own = db.scalar(select(ActivityKind).where(ActivityKind.organization_id == org.id, ActivityKind.name == "Activitate proprie demo"))
    assert own.report_activity_type == "economic" and own.code == "ACTIVITATE_PROPRIE_DEMO"
    assert run.stats["economic"] == ["Activitate proprie demo"]
    assert grant.code == "001_26" and grant.total_amount == D(100000)
    person = db.scalar(select(Person).where(Person.organization_id == org.id))
    contract = db.scalar(select(Contract).where(Contract.person_id == person.id))
    assert contract.gross_amount == D("10000.00") and contract.is_main_job and contract.number == "7"  # din „Оклад”
    line = db.scalar(select(BudgetLine).where(BudgetLine.grant_id == grant.id, BudgetLine.name == "1. Resurse umane"))
    cnas = db.scalar(select(BudgetLine).where(BudgetLine.grant_id == grant.id, BudgetLine.name == "1.2 Contribuții"))
    assert [(f.grant_id, f.budget_line_id, f.cnas_budget_line_id, f.share_percent) for f in contract.funding] == [
        (grant.id, line.id, cnas.id, D(100))]
    claims = db.scalars(select(ExemptionClaim).where(ExemptionClaim.contract_id == contract.id)).all()
    assert [(c.kind, c.valid_from) for c in claims] == [("personal", date(2026, 8, 1))]
    rows = db.execute(select(PayrollPeriod.month, PayrollPeriod.is_closed, PayrollEntry.gross, PayrollEntry.personal_exemption,
                             PayrollEntry.income_tax, PayrollEntry.cnam_employee, PayrollEntry.cnas_employer, PayrollEntry.net)
                      .join(PayrollEntry).where(PayrollPeriod.organization_id == org.id).order_by(PayrollPeriod.month)).all()  # fmt: skip
    assert rows == [(8, True, D(10000), D(4950), D("610.20"), D(900), D(2400), D("8489.80")),
                    (9, True, D(10000), D(2475), D("907.20"), D(900), D(2400), D("8192.80"))]  # scutirea cumulată → lunară
    lines = db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id)).all()
    assert {ln.grant_id for ln in lines} == {grant.id} and {ln.budget_line_id for ln in lines} == {line.id, cnas.id}
    again = run_import(db, organization_id=org.id, user_id=user.id, ib=_ib())  # repetat: nimic nou, aceleași sume
    assert again.stats["features"] == []
    assert again.stats["hr"]["contracts"]["created"] == 0 and again.stats["hr"]["payroll"]["entries"] == 0
    assert db.scalar(select(func.count()).select_from(EntryLine).where(EntryLine.organization_id == org.id)) == 4
    assert db.scalar(select(func.count()).select_from(Grant).where(Grant.organization_id == org.id)) == 1


def test_banca_si_facturile_din_1c(db):
    """Contul bancar al organizației, factura de cumpărare cu rândul ei și plata necontabilizată în 1C (ciornă)."""
    user = make_user(db, "ibdoc@exemplu.md")
    org = make_org(db, user, "AO Import Documente")
    ib = _ib()
    org_g, cp, acc, inv_g, pay_g = ib.organizations[0]["guid"], *(str(uuid.uuid4()) for _ in range(4))
    ib.catalogs["counterparty"] = [{"guid": cp, "code": "1", "name": "SRL Furnizor Demo", "idno": "1099000000019"}]
    ib.names[cp] = "SRL Furnizor Demo"
    ib.objects["Reference.БанковскиеСчета"] = [_doc(acc, НомерСчета="MD24AG000225100013104168", _owner=org_g)]
    ib.objects["Document.ПоступлениеТоваровУслуг"] = [_doc(inv_g, posted=False, Контрагент=cp, СуммаДокумента=D(300),
        НомерВходящегоДокумента="FD-1", СуммаВключаетНДС=True, _parts={"Услуги": [
            {"Содержание": "Servicii demo", "Количество": D(1), "Цена": D(300), "Сумма": D(300), "Субконто1": BL}]})]  # fmt: skip
    ib.objects["Document.СписаниеСРасчетногоСчета"] = [_doc(pay_g, posted=False, Контрагент=cp, СуммаДокумента=D(300),
        ВидОперации="ОплатаПоставщику", СчетОрганизации=acc, НазначениеПлатежа="Plata FD-1")]  # fmt: skip
    run_import(db, organization_id=org.id, user_id=user.id, ib=ib)
    from app.bank.models import BankAccount
    from app.documents.models import Document, Invoice, PaymentOrder

    bank = db.scalars(select(BankAccount).where(BankAccount.organization_id == org.id)).all()
    assert [b.iban for b in bank] == ["MD24AG000225100013104168"]
    docs = db.execute(select(Document.type, Document.doc_number, Document.is_posted, Document.total_amount)
                      .where(Document.organization_id == org.id, Document.is_posted.is_(False))).all()  # fmt: skip
    assert sorted((t.value, n, p, a) for t, n, p, a in docs) == [("invoice", "FD-1", False, D(300)), ("payment_order", "1", False, D(300))]
    inv = db.scalar(select(Invoice).join(Document).where(Document.organization_id == org.id))
    assert [(ln.description, ln.amount, ln.line_kind.value) for ln in inv.lines] == [("Servicii demo", D(300), "service")]
    order = db.scalar(select(PaymentOrder).join(Document).where(Document.organization_id == org.id))
    assert (order.operation, order.bank_status, order.bank_account_id, order.purpose) == ("supplier", "draft", bank[0].id, "Plata FD-1")
    # contabilul lucrează în ContaHub, apoi reimportă aceeași bază: ce a schimbat rămâne
    contract = db.scalar(select(Contract).join(Person).where(Person.organization_id == org.id))
    contract.end_date = date(2026, 11, 30)
    order.bank_status = "exported"
    inv.lines[0].description = "Corectat"
    db.flush()
    run_import(db, organization_id=org.id, user_id=user.id, ib=ib)
    db.expire_all()
    assert db.get(Contract, contract.id).end_date == date(2026, 11, 30)
    assert db.get(PaymentOrder, order.id).bank_status == "exported"
    assert [ln.description for ln in db.get(Invoice, inv.id).lines] == ["Corectat"]
    assert db.scalar(select(func.count()).select_from(PaymentOrder).join(Document).where(Document.organization_id == org.id)) == 1


def test_concediile_din_1c(db):
    """Отпуск din 1C → documentul de concediu al contractului, cu suma din 1C împărțită pe luni; fără dubluri."""
    from app.l5.models import Absence, AbsenceMonth

    user = make_user(db, "ibconc@exemplu.md")
    org = make_org(db, user, "AO Concedii 1C")
    ib = _ib()
    leave = str(uuid.uuid4())
    ib.objects["Document.Отпуск"] = [_doc(leave, _number="0000-000005", _date=date(2026, 8, 20), Сотрудник=E, ФизическоеЛицо=P,
                                          ДатаНачалаОсновногоОтпуска=date(2026, 8, 25), ДатаОкончанияОсновногоОтпуска=date(2026, 9, 7),
                                          КоличествоДнейОсновногоОтпуска=D(14), СреднийЗаработок=D("450.00"), Начислено=D("6300.00"),
                                          _parts={"Начисления": [{"Сотрудник": E, "Результат": D("6300.00")}],
                                                  "СреднийЗаработокОбщий": [{"Период": date(2026, 7, 1), "Сотрудник": E, "Сумма": D(14000)}],
                                                  "ОтработанноеВремяДляСреднегоОбщий": [{"Период": date(2026, 7, 1), "Сотрудник": E,
                                                      "ОтработаноДнейКалендарных": D(31), "ОтработаноДней": D(23), "НормаДней": D(23),
                                                      "ПраздничныхДней": D(0)}]})]  # fmt: skip
    # același document vine și cu înregistrările contabile (fondul social), ca în 1C
    ib.documents[leave] = {"type": "Отпуск", "number": "0000-000005", "date": date(2026, 8, 20)}
    ib.entries.append(Entry(leave, "Отпуск", date(2026, 8, 20), 1, "712", "533.1", D(1512), sub_dt=[("budget_line", BL2)]))
    run = run_import(db, organization_id=org.id, user_id=user.id, ib=ib)
    assert run.stats["hr"]["absences"] == {"created": 1, "skipped": 0}
    ab = db.scalar(select(Absence).where(Absence.organization_id == org.id))
    assert (ab.kind, ab.number, ab.start_date, ab.end_date, ab.amount, ab.avg_daily) == (
        "vacation", "0000-000005", date(2026, 8, 25), date(2026, 9, 7), D("6300.00"), D("450.00"))
    months = db.execute(select(AbsenceMonth.month, AbsenceMonth.working_days, AbsenceMonth.extra_gross)
                        .where(AbsenceMonth.absence_id == ab.id).order_by(AbsenceMonth.month)).all()  # fmt: skip
    assert [m for m, _, _ in months] == [8, 9] and sum(x for _, _, x in months) == D("6300.00")
    assert months[0][2] == D("2625.00")  # 5 din 12 zile plătite (fără 27 și 31 august) cad în august
    # calculul mediei: luna din 1C, venitul și zilele (calendaristice − sărbători), ca în documentul 1C
    from app.payroll.hrprints import average_note

    class Ctx:
        organization_id = org.id

    note = average_note(ab.id, Ctx(), db)
    assert note["months"] == [{"year": 2026, "month": 7, "worked": "23", "norm": "23", "calendar": 31, "holidays": 0, "gross": "14000.00"}]
    assert (note["paid_days"], note["holidays_in"], note["base_total"], note["base_days"]) == (14, 0, "14000.00", "31")
    again = run_import(db, organization_id=org.id, user_id=user.id, ib=ib)
    assert again.stats["hr"]["absences"]["created"] == 0
    assert db.scalar(select(func.count()).select_from(Absence).where(Absence.organization_id == org.id)) == 1
