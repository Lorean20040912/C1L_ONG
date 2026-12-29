"""Lotul L5 „Salariu și cadre”: parametri de contabilizare, cadre, absențe, popriri, borderouri, valută, rapoarte."""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest
from app.documents.models import Document
from sqlalchemy import select

from app.bank.models import BankAccount, ExchangeRate
from app.core.enums import ContractType
from app.l5 import reports, service
from app.l5.models import AccountingParam, Garnishment, PersonAccount, SalaryProject
from app.month_close.service import run_step
from app.payroll import calc
from app.payroll.models import Contract, PayrollEntry
from app.posting.engine import PostingError
from app.posting.models import EntryLine
from app.catalogs.models import Account
from tests.conftest import auth_headers, make_accounts
from tests.test_payroll import Y, M, calc_of, contract, exempt, ong, person  # noqa: F401

D = Decimal


def staff(db, ong, gross="10000", funding=True):
    _, org, acc, g, bl, bank = ong
    extra = make_accounts(db, org, "241", "713")
    ion = person(db, org, "Popescu Ion")
    c = contract(db, ion, gross=gross, funding=[(g["sor"], bl["sal"], 100)] if funding else [])
    return org, c, {**acc, **extra}, g, bl, bank


def test_concediu_media_zilnica_si_brutul_lunii(db, ong):
    org, c, *_ = staff(db, ong)
    ab = service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    # ca în 1C: fără istoric 10 000 / 30 zile calendaristice (fără sărbători) = 333.33 × 5 zile de concediu
    assert ab.avg_daily == D("333.33") and ab.amount == D("1666.65")
    r = calc_of(db, c)
    assert r.gross == D("7619.05") + D("1666.65") and r.details["absence_days_off"] == 5


def test_salariu_fix_dupa_buget_concediul_din_salariu(db, ong):
    """Contract cu salariu fix (buget fix): concediul la media zilnică, zilele lucrate = salariul − concediul, brutul
    lunii rămâne cel din contract; zilele fără plată scad salariul ca de obicei."""
    org, c, *_ = staff(db, ong)
    c.fixed_salary = True
    db.flush()
    ab = service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    r = calc_of(db, c)
    assert r.gross == D("10000.00") and D(r.details["fixed_salary"]["worked_part"]) == D("10000.00") - ab.amount
    service.create_absence(db, org.id, None, kind="unpaid", contract_id=c.id, start=date(2026, 11, 2), end=date(2026, 11, 6))
    assert calc_of(db, c).gross == D("10000.00") - D("2380.95")  # 5 din 21 zile fără plată


def test_concediul_se_imparte_pe_luni_si_nu_se_suprapune(db, ong):
    org, c, *_ = staff(db, ong)
    ab = service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 10, 28), end=date(2026, 11, 3))
    from app.l5.models import AbsenceMonth

    rows = {(m.year, m.month): m.working_days for m in db.scalars(select(AbsenceMonth).where(AbsenceMonth.absence_id == ab.id))}
    assert rows == {(2026, 10): 3, (2026, 11): 2}
    with pytest.raises(PostingError, match="suprapune"):
        service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 2), end=date(2026, 11, 5))


def test_foaie_de_boala_angajator_3_zile_restul_cnas(db, ong):
    org, c, *_ = staff(db, ong)
    ab = service.create_absence(db, org.id, None, kind="sick", contract_id=c.id, start=date(2026, 11, 2), end=date(2026, 11, 8),
                                contribution_years=D(4))
    daily = D("10000") / 30 * D("0.65")  # fără istoric: salariul / zile calendaristice × 65% (stagiu 3–5 ani)
    assert ab.percent == D(65) and ab.calendar_days == 7
    assert ab.employer_amount == service.money(daily * 3) or abs(ab.employer_amount - daily * 3) < D("0.05")
    assert ab.cnas_amount > 0 and ab.amount == ab.employer_amount + ab.cnas_amount
    r = calc_of(db, c)
    assert r.sick_benefit == ab.cnas_amount  # se raportează în IPC21, nu intră în brut
    assert D(r.details["absence_extra_gross"]) == ab.employer_amount


def test_ajutor_material_si_fara_plata(db, ong):
    org, c, *_ = staff(db, ong)
    service.create_absence(db, org.id, None, kind="material_aid", contract_id=c.id, start=date(2026, 11, 20), end=date(2026, 11, 20), amount=D("1500"))
    assert calc_of(db, c).gross == D("11500.00")
    service.create_absence(db, org.id, None, kind="unpaid", contract_id=c.id, start=date(2026, 11, 2), end=date(2026, 11, 6))
    assert calc_of(db, c).gross == D("11500.00") - D("2380.95")  # 5 din 21 zile fără plată
    with pytest.raises(PostingError, match="suma"):
        service.create_absence(db, org.id, None, kind="material_aid", contract_id=c.id, start=date(2026, 11, 20), end=date(2026, 11, 20))


def test_cadre_angajare_transfer_concediere(db, ong):
    _, org, acc, g, bl, bank = ong
    p = person(db, org, "Rusu Maria", "2009876543210")
    o = service.create_hr_order(db, org.id, None, kind="hire", order_date=date(2026, 3, 1), person_id=p.id,
                                gross_amount=D("8000"), position="Contabil")
    base = db.get(Contract, o.new_contract_id)
    assert base.is_main_job and base.cumul_kind is None and base.position == "Contabil"
    with pytest.raises(PostingError, match="de bază activ"):
        service.create_hr_order(db, org.id, None, kind="hire", order_date=date(2026, 4, 1), person_id=p.id, gross_amount=D("1000"))
    intern = service.create_hr_order(db, org.id, None, kind="hire", order_date=date(2026, 4, 1), person_id=p.id,
                                     gross_amount=D("1000"), cumul_kind="intern")
    assert db.get(Contract, intern.new_contract_id).cumul_kind == "intern"
    with pytest.raises(PostingError, match="angajatorul"):
        service.create_hr_order(db, org.id, None, kind="hire", order_date=date(2026, 4, 1), person_id=p.id, gross_amount=D("1000"), cumul_kind="extern")
    t = service.create_hr_order(db, org.id, None, kind="transfer", order_date=date(2026, 6, 1), person_id=p.id,
                                contract_id=base.id, gross_amount=D("9000"), position="Contabil-șef")
    new = db.get(Contract, t.new_contract_id)
    assert base.end_date == date(2026, 5, 31) and new.start_date == date(2026, 6, 1) and new.gross_amount == D("9000.00")
    assert new.is_main_job
    d = service.create_hr_order(db, org.id, None, kind="dismissal", order_date=date(2026, 11, 20), person_id=p.id,
                                contract_id=new.id, unused_leave_days=D(5), reason="art. 85")
    assert new.end_date == date(2026, 11, 20) and d.leave_compensation > 0
    with pytest.raises(PostingError, match="schimbă nimic"):
        service.create_hr_order(db, org.id, None, kind="transfer", order_date=date(2026, 7, 1), person_id=p.id, contract_id=intern.new_contract_id)


def test_parametri_contabilizare_cont_cheltuiala_si_prioritate(db, ong):
    org, c, acc, g, bl, bank = staff(db, ong, funding=False)
    # fără finanțare pe granturi calculul cere repartizare; folosim finanțare 100% pe grantul propriu (717) și forțăm 713
    c.funding = []
    from app.payroll.models import ContractFunding

    db.add(ContractFunding(contract_id=c.id, grant_id=g["own"].id, budget_line_id=bl["own"].id, share_percent=D(100), valid_from=date(2026, 1, 1)))
    db.flush()
    db.refresh(c)
    org_p = AccountingParam(organization_id=org.id, scope="organization", ref_key="", valid_from=date(2026, 1, 1), expense_account="713")
    service.check_param(db, org.id, org_p)
    db.add(org_p)
    person_p = AccountingParam(organization_id=org.id, scope="income_type", ref_key="SAL", valid_from=date(2026, 1, 1), expense_account="718")
    service.check_param(db, org.id, person_p)
    db.add(person_p)
    db.flush()
    r = service.resolve_param(db, org.id, date(2026, 11, 30), income_code="SAL", person_id=c.person_id, department_id=None)
    assert r.expense_account == "718"  # tipul de calcul bate organizația
    db.delete(person_p)
    db.flush()
    r = service.resolve_param(db, org.id, date(2026, 11, 30), income_code="SAL", person_id=c.person_id, department_id=None)
    assert r.expense_account == "713"
    plan = calc.plan(db, org.id, Y, M)
    assert not plan.errors
    assert any(code(db, ln.line.debit_account_id) == "713" and code(db, ln.line.credit_account_id) == "531" for ln in plan.lines)
    with pytest.raises(PostingError, match="clasa 7"):
        service.check_param(db, org.id, AccountingParam(organization_id=org.id, scope="organization", ref_key="", valid_from=date(2026, 1, 1), expense_account="241"))
    with pytest.raises(PostingError, match="la plată"):
        service.check_param(db, org.id, AccountingParam(organization_id=org.id, scope="organization", ref_key="", valid_from=date(2026, 1, 1), expense_account="713", method="cash"))


def code(db, account_id):
    return db.get(Account, account_id).code


def test_salariu_in_valuta_curs_bnm(db, ong):
    org, c, *_ = staff(db, ong)
    c.salary_currency, c.salary_currency_amount = "EUR", D("1000")
    db.flush()
    with pytest.raises(PostingError, match="curs"):
        calc.calculate_contract(db, c, Y, M)
    db.add(ExchangeRate(organization_id=org.id, currency="EUR", rate_date=date(2026, 11, 30), rate=D("19.5000")))
    db.flush()
    db.expire_all()
    r = calc.calculate_contract(db, db.get(Contract, c.id), Y, M)
    assert r.gross == D("19500.00") and r.details["salary_fx"]["rate"] == "19.5000"


def _calc_month(db, org, user):
    run_step(db, org.id, Y, M, "payroll", user.id)


def test_borderou_casierie_plata_poprire_si_anulare(db, ong):
    user, *_ = ong
    org, c, acc, g, bl, bank = staff(db, ong)
    gar = Garnishment(organization_id=org.id, person_id=c.person_id, method="percent", value=D(30), valid_from=date(2026, 1, 1), kind="debt", total_limit=D("1000"))
    service.check_garnishment(db, org.id, gar)
    db.add(gar)
    db.flush()
    _calc_month(db, org, user)
    entry = db.scalar(select(PayrollEntry))
    net = entry.net
    sheet = service.build_sheet(db, org.id, user.id, kind="cash", year=Y, month=M, sheet_date=date(2026, 12, 1), number="B1")
    lines = service.sheet_lines(db, sheet.id)
    assert len(lines) == 1 and lines[0].garnishment == D("1000.00") or lines[0].garnishment == service.money(net * D("0.30"))
    ln = lines[0]
    assert ln.amount + ln.garnishment == net
    with pytest.raises(PostingError, match="ndreptați"):
        service.pay_sheet(db, org.id, user.id, sheet.id, pay_date=date(2026, 12, 2))
    # a doua construire în aceeași lună nu mai găsește nimic de plătit
    service.issue_sheet(db, org.id, user.id, sheet.id)
    with pytest.raises(PostingError, match="deja incluse"):
        service.build_sheet(db, org.id, user.id, kind="cash", year=Y, month=M, sheet_date=date(2026, 12, 1))
    doc = service.pay_sheet(db, org.id, user.id, sheet.id, pay_date=date(2026, 12, 2))
    rows = [(code(db, e.debit_account_id), code(db, e.credit_account_id), e.amount) for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc.id).order_by(EntryLine.line_no))]
    assert ("531", "241", ln.amount) in rows and ("531", "544", ln.garnishment) in rows
    db.refresh(gar)
    assert gar.withheld == ln.garnishment and service.get_sheet(db, org.id, sheet.id).status == "paid"
    st = reports.statement(db, org.id, Y, M)
    assert D(st["totals"]["paid"]) == ln.amount and D(st["totals"]["balance"]) == D(0)
    service.cancel_payment(db, org.id, user.id, sheet.id, doc.id)
    db.refresh(gar)
    assert gar.withheld == 0 and service.get_sheet(db, org.id, sheet.id).status == "issued"
    # depunere
    assert service.deposit_lines(db, org.id, user.id, sheet.id) == 1
    assert reports.unpaid(db, org.id)[0]["status"] == "deposited"
    dep = db.scalar(select(Document).where(Document.organization_id == org.id, Document.doc_number.like("%-DEP")))
    assert [(code(db, e.debit_account_id), code(db, e.credit_account_id)) for e in db.scalars(select(EntryLine).where(EntryLine.document_id == dep.id))] == [("531", "531.2")]
    doc2 = service.pay_sheet(db, org.id, user.id, sheet.id, pay_date=date(2026, 12, 20))
    assert ("531.2", "241") in [(code(db, e.debit_account_id), code(db, e.credit_account_id)) for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc2.id))]
    assert reports.unpaid(db, org.id) == []


def test_borderou_banca_proiect_salarial_si_fisier(db, ong):
    user, *_ = ong
    org, c, acc, g, bl, bank = staff(db, ong)
    proj = SalaryProject(organization_id=org.id, name="Salarial BC", bank_account_id=bank.id)
    service.check_salary_project(db, org.id, proj)
    db.add(proj)
    db.flush()
    _calc_month(db, org, user)
    with pytest.raises(PostingError, match="cont personal"):
        service.build_sheet(db, org.id, user.id, kind="bank", year=Y, month=M, sheet_date=date(2026, 12, 1), project_id=proj.id)
    bad = PersonAccount(organization_id=org.id, project_id=proj.id, person_id=c.person_id, iban="MD12")
    with pytest.raises(PostingError, match="IBAN"):
        service.check_person_account(db, org.id, bad)
    pa = PersonAccount(organization_id=org.id, project_id=proj.id, person_id=c.person_id, iban="md24 ag00 0000 0000 0000 1234")
    service.check_person_account(db, org.id, pa)
    db.add(pa)
    db.flush()
    sheet = service.build_sheet(db, org.id, user.id, kind="bank", year=Y, month=M, sheet_date=date(2026, 12, 1), project_id=proj.id)
    service.issue_sheet(db, org.id, user.id, sheet.id)
    name, data = service.sheet_file(db, org.id, sheet.id)
    text = data.decode("cp1251")  # șablonul MAIB: Nume,Prenume,IDNP,IBAN,Suma Salariu
    assert name.endswith(".csv") and text.startswith("Nume,Prenume,IDNP,IBAN,Suma Salariu\r\n")
    assert ",MD24AG000000000000001234," in text and "Popescu,Ion," in text
    doc = service.pay_sheet(db, org.id, user.id, sheet.id, pay_date=date(2026, 12, 2))
    rows = [(code(db, e.debit_account_id), code(db, e.credit_account_id)) for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc.id))]
    assert rows == [("531", "242")]


def test_rapoarte_fisa_contributii_proiecte(db, ong):
    user, *_ = ong
    org, c, acc, g, bl, bank = staff(db, ong)
    _calc_month(db, org, user)
    ps = reports.payslip(db, org.id, c.person_id, Y)
    assert ps["months"][0]["month"] == M and D(ps["totals"]["gross"]) == D("10000.00")
    ct = reports.contributions(db, org.id, Y, M)
    assert D(ct["totals"]["cnas_employer"]) == D("2400.00") and D(ct["totals"]["cnam_employee"]) == D("900.00")
    cp = reports.cost_by_project(db, org.id, Y, M)
    assert cp["rows"][0]["grant"] == "SOR-2026-01" and D(cp["totals"]["total"]) == D("12400.00")


def test_api_l5(client, db, ong):
    user, org, acc, g, bl, bank = ong
    make_accounts(db, org, "713")
    p = person(db, org, "Ceban Ana", "2005555555551")
    h = auth_headers(user)
    base = f"/organizations/{org.id}/l5"
    r = client.post(f"{base}/hr-orders", json={"kind": "hire", "order_date": "2026-01-01", "person_id": str(p.id), "gross_amount": "7000"}, headers=h)
    assert r.status_code == 201, r.text
    cid = r.json()["new_contract_id"]
    r = client.post(f"{base}/absences/preview", json={"kind": "vacation", "contract_id": cid, "start_date": "2026-11-09", "end_date": "2026-11-13"}, headers=h)
    assert r.status_code == 200 and D(r.json()["amount"]) > 0
    assert client.get(f"{base}/absences", headers=h).json() == []  # previzualizarea nu înregistrează
    r = client.put(f"{base}/accounting-params", json={"scope": "organization", "valid_from": "2026-01-01", "expense_account": "713"}, headers=h)
    assert r.status_code == 200, r.text
    r = client.put(f"{base}/accounting-params", json={"scope": "organization", "valid_from": "2026-01-01", "expense_account": "241"}, headers=h)
    assert r.status_code == 422
    r = client.get(f"{base}/accounting-params/resolve", params={"on_date": "2026-05-01", "income_code": "SAL"}, headers=h)
    assert r.json()["expense_account"] == "713"
    r = client.post(f"{base}/garnishments", json={"person_id": str(p.id), "method": "percent", "value": "20", "valid_from": "2026-01-01"}, headers=h)
    assert r.status_code == 201 and D(r.json()["max_percent"]) == 50
    assert client.post(f"{base}/pay-sheets", json={"kind": "cash", "year": 2026, "month": 11, "sheet_date": "2026-12-01"}, headers=h).status_code == 422
    assert client.get(f"{base}/reports/unpaid", headers=h).json() == []
    other = client.get(f"/organizations/{org.id}/l5/hr-orders", headers={})
    assert other.status_code in (401, 403)


def test_borderou_de_calcul_excel_si_pdf(db, ong):
    import io

    import openpyxl

    from app.l5 import borderou

    user, *_ = ong
    org, c, *_ = staff(db, ong)
    _calc_month(db, org, user)
    d = borderou.build(db, org.id, Y, M)
    assert d["rows"] and d["totals"]["total"] == d["totals"]["cas"] + d["totals"]["gross"]
    assert d["title"].startswith("BORDEROU DE CALCUL nr.") and d["period"].startswith("pentru ")
    ws = openpyxl.load_workbook(io.BytesIO(borderou.to_xlsx(d))).active
    assert ws["B10"].value == "Popescu Ion" and ws["C10"].value == "=D10+E10" and ws["B11"].value == "TOTAL:"
    assert borderou.to_pdf(d)[:4] == b"%PDF"


def test_cotizatie_sindicala_din_brut_ca_in_1c():
    g = Garnishment(kind="union", method="percent", value=D("1"), max_percent=D("50"), withheld=D("0"))
    assert service.garnishment_amount(g, D("8000"), D("10000")) == D("100.00")  # 1% din brut, nu din net
    g2 = Garnishment(kind="debt", method="percent", value=D("10"), max_percent=D("50"), withheld=D("0"))
    assert service.garnishment_amount(g2, D("8000"), D("10000")) == D("800.00")


def test_tichete_de_masa_ca_in_1c(db, ong):
    from app.l5 import meal

    user, *_ = ong
    org, c, acc, g, bl, bank = staff(db, ong)
    make_accounts(db, org, "532.2.1")
    _calc_month(db, org, user)
    rows = meal.calc(db, org.id, Y, M, D("55"))
    days = rows[0].days
    assert rows[0].tickets == days and rows[0].amount == D("55") * days and rows[0].contribution == 0
    half = meal.calc(db, org.id, Y, M, D("55"), hours_per_day={c.person_id: D(4)})
    assert half[0].tickets == int(D(days * 4) / 8 + D("0.5"))  # graficul pe ore: ore / 8, rotunjire 1C (0,5 în sus)
    doc_id = meal.post(db, org.id, user.id, Y, M, rows, "713")
    got = [(code(db, e.debit_account_id), code(db, e.credit_account_id), e.amount) for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc_id))]
    assert got == [("713", "532.2.1", D("55") * days)]
    with pytest.raises(PostingError):
        meal.calc(db, org.id, Y, M, D("0"))


def test_concedii_ramase_si_registre_personal(db, ong):
    org, c, *_ = staff(db, ong)
    service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    r = reports.leave_balance(db, org.id, 2026, 11)
    row = r["rows"][0]
    assert row["earned"] == "23.33" and row["used"] == "5" and row["balance"] == "18.33"  # 28 × 10 luni / 12 − 5
    assert reports.leave_balance(db, org.id, 2027, 1)["rows"][0]["earned"] == "28.00"  # anul de muncă încheiat la 01.01.2027
    assert reports.hired_dismissed(db, org.id, 2026, 11)["rows"] == []
    assert reports.sick_register(db, org.id, 2026, 11)["totals"] == {}


def test_stationare_si_absenta_nemotivata_ca_in_1c(db, ong):
    org, c, *_ = staff(db, ong)
    idle = service.create_absence(db, org.id, None, kind="idle", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    assert idle.percent == D(50) and idle.amount == D("1190.48")  # 10 000 / 21 × 5 × 50%
    ab = service.create_absence(db, org.id, None, kind="absenteeism", contract_id=c.id, start=date(2026, 11, 16), end=date(2026, 11, 16))
    assert ab.amount == 0
    r = calc_of(db, c)
    assert r.gross == service.money(D(10000) * 15 / 21) + D("1190.48")  # 21 − 5 − 1 zile lucrate + plata staționării
    with pytest.raises(PostingError, match="suprapune"):
        service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 13), end=date(2026, 11, 13))


def test_rezerva_de_concedii_ca_in_1c(db, ong):
    from app.l5 import vacation_reserve as vr

    user, *_ = ong
    org, c, *_ = staff(db, ong)
    make_accounts(db, org, "538.1.1", "538.1.2")
    _calc_month(db, org, user)
    p = vr.plan(db, org.id, Y, M)
    row = p.rows[0]
    assert row.reserve == (row.avg_daily * row.remaining_days).quantize(D("0.01")) and row.reserve > 0
    assert row.contributions == (row.reserve * D(24) / 100).quantize(D("0.01"))  # cota CNAS a angajatorului
    assert p.charge == p.required and p.balance == 0
    doc = vr.post(db, org.id, user.id, Y, M, p)
    got = sorted((code(db, e.debit_account_id), code(db, e.credit_account_id)) for e in db.scalars(select(EntryLine).where(EntryLine.document_id == doc)))
    assert got == [("713", "538.1.1"), ("713", "538.1.2")]
    again = vr.plan(db, org.id, Y, M)  # rezerva e deja constituită: doar diferența
    assert again.balance == p.required and again.charge == 0 and again.charge_contrib == 0
    with pytest.raises(PostingError, match="nu se modifică"):
        vr.post(db, org.id, user.id, Y, M, again)
    n = vr.plan(db, org.id, Y, M, method="normative", normative_pct=D("8"))
    assert n.rows[0].reserve == D("800.00") and n.rows[0].contributions == D("192.00")  # 10 000 × 8% ; CNAS 2 400 × 8%
    with pytest.raises(PostingError, match="normativul"):
        vr.plan(db, org.id, Y, M, method="normative")


def test_m3_raport_statistic_salariu(db, ong):
    from app.l5 import m3

    user, *_ = ong
    org, c, *_ = staff(db, ong)
    service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    _calc_month(db, org, user)
    c.person.gender = "F"
    db.flush()
    r = m3.build(db, org.id, 2026, training=D("100"), inputs={"r6": "50"})
    t1, w1 = r["cap1"]["total"], r["cap1"]["women"]
    k = lambda v: (D(v) / 1000).quantize(D("0.1"), ROUND_HALF_UP)  # noqa: E731
    assert t1["c1"] == "1" and w1["c1"] == "1" and t1["c3"] is not None and w1["c3"] is None  # „X” la femei
    assert D(t1["c2"]) == D(t1["c3"]) + D(t1["c5"]) and D(t1["c4"]) == 0
    assert D(t1["c8"]) == k(5 * 8) and D(t1["c6"]) == k(16 * 8)  # mii ore-om
    e = db.scalar(select(PayrollEntry))
    t2 = r["cap2"]["total"]
    assert D(t2["c1"]) == k(e.gross) and D(t2["c7"]) == k(e.income_tax) and D(t2["c6"]) == k(e.cnam_employee)
    cap5 = {x["row"]: D(x["value"]) for x in r["cap5"]}
    assert cap5["2"] == k(e.cnas_employer) and cap5["5"] == k(50) and cap5["4"] == k(100)
    assert cap5["1"] == k(e.cnas_employer + 100 + 50)


def test_certificat_privind_salariul(db, ong):
    from app.l5 import certificate

    user, *_ = ong
    org, c, *_ = staff(db, ong)
    _calc_month(db, org, user)
    d = certificate.data(db, org.id, c.person_id, date(2026, 1, 1), date(2026, 12, 31))
    e = db.scalar(select(PayrollEntry))
    assert d["rows"][-1]["label"] == "noiembrie 2026" and D(d["rows"][-1]["gross"]) == e.gross and D(d["totals"]["net"]) >= e.net - D("0.01")
    assert certificate.to_pdf(d)[:4] == b"%PDF"


def test_controlul_scutirilor(db, ong):
    user, *_ = ong
    org, c, *_ = staff(db, ong)
    exempt(db, c, "personal")
    exempt(db, c, "dependents", 2)
    _calc_month(db, org, user)
    r = reports.exemptions_control(db, org.id, Y, M)
    e = db.scalar(select(PayrollEntry))
    last = r["rows"][-1]
    assert last["month"] == f"{M:02d}.{Y}" and D(last["income_tax"]) == e.income_tax
    assert last["claimed"] == "persoane întreținute, personală" and last["dependents_count"] == 2
    assert D(last["dependents"]) > 0 and D(last["personal"]) > 0


def test_m1_raport_trimestrial(db, ong):
    from app.l5 import m1

    user, *_ = ong
    org, c, *_ = staff(db, ong)
    contract(db, person(db, org, "Rusu Ana", idnp="2001234567891"), funding=[], start=date(2026, 1, 1), end=date(2026, 10, 15))
    _calc_month(db, org, user)
    r = {x["row"]: x["value"] for x in m1.build(db, org.id, Y, (M - 1) // 3 + 1)["rows"]}
    e = db.scalar(select(PayrollEntry))
    assert r["10"] == "1" and r["20"] == "0" and r["200"] == "0"
    assert D(r["70"]) == (e.gross / 1000).quantize(D("0.1"))
    assert D(r["50"]) == D(r["51"]) + D(r["52"])
    r30 = D(r["30"])
    assert r30 > 0 and D(r["120"]) == (((D(r["70"]) - D(r["73"])) / r30) / 3 * 1000).quantize(D("0.1"), ROUND_HALF_UP)


def test_acorduri_date_personale(client, db, ong):
    user, *_ = ong
    org, c, *_ = staff(db, ong)
    db.commit()
    h, base = auth_headers(user), f"/organizations/{org.id}/l5"
    pid = str(c.person_id)
    bad = client.post(f"{base}/pd-consents", json={"person_id": pid, "received_date": "2026-05-01", "valid_until": "2026-04-01"}, headers=h)
    assert bad.status_code == 422
    a = client.post(f"{base}/pd-consents", json={"person_id": pid, "number": "1", "received_date": "2026-01-10", "valid_until": "2026-12-31",
                                                "id_document": "B 123 IDNP 2001234567890"}, headers=h).json()
    assert a["has_id_document"] is True and "id_document" not in a
    from app.l5.models import PdConsent
    assert "2001234567890" not in db.get(PdConsent, uuid.UUID(a["id"])).id_document_enc
    act = client.get(f"{base}/reports/pd-consents/active", params={"on": "2026-06-01"}, headers=h).json()["rows"]
    assert len(act) == 1 and act[0]["valid_until"] == "2026-12-31"
    exp = client.get(f"{base}/reports/pd-consents/expiring", params={"start": "2026-12-01", "end": "2026-12-31"}, headers=h).json()["rows"]
    assert len(exp) == 1
    dup = client.post(f"{base}/pd-consents", json={"person_id": pid, "received_date": "2026-01-10"}, headers=h)
    assert dup.status_code == 422
    pdf = client.get(f"{base}/pd-consents/{a['id']}/pdf", headers=h)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert client.post(f"{base}/pd-consents/{a['id']}/revoke", json={"revoked_date": "2026-07-01"}, headers=h).status_code == 200
    assert client.get(f"{base}/reports/pd-consents/active", params={"on": "2026-08-01"}, headers=h).json()["rows"] == []
    assert client.get(f"{base}/reports/pd-consents/active", params={"on": "2026-06-01"}, headers=h).json()["rows"] != []
    assert client.delete(f"{base}/pd-consents/{a['id']}", headers=h).status_code == 204


def test_analiza_calculelor_si_cheltuielilor(db, ong):
    user, *_ = ong
    org, c, *_ = staff(db, ong)
    service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    _calc_month(db, org, user)
    e = db.scalar(select(PayrollEntry))
    r = reports.accruals_analysis(db, org.id, Y, M)
    assert D(r["totals"]["Calculat"]) == e.gross + (e.sick_benefit or 0)
    assert D(r["totals"]["Reținut"]) == e.cnam_employee + e.income_tax
    assert any(x["kind"] == "Concediu de odihnă" and x["days"] == "5" for x in r["rows"])
    lc = reports.labor_cost_analysis(db, org.id, Y, M)
    assert D(lc["totals"]["total"]) == e.gross + e.cnas_employer


def test_analize_cu_boala_partea_cnas_nu_se_dubleaza(db, ong):
    from app.l5 import m1

    user, *_ = ong
    org, c, *_ = staff(db, ong)
    service.create_absence(db, org.id, None, kind="sick", contract_id=c.id, start=date(2026, 11, 2), end=date(2026, 11, 8),
                           contribution_years=D("10"))
    _calc_month(db, org, user)
    e = db.scalar(select(PayrollEntry))
    sick_emp = D(e.calc_details.get("absence_extra_gross") or 0)
    assert e.sick_benefit > 0 and sick_emp > 0  # partea angajatorului în brut, partea CNAS separat
    r = reports.accruals_analysis(db, org.id, Y, M)
    assert D(r["totals"]["Calculat"]) == e.gross + e.sick_benefit
    rows = {x["row"]: x["value"] for x in m1.build(db, org.id, Y, 4)["rows"]}
    assert D(rows["70"]) == ((e.gross - sick_emp) / 1000).quantize(D("0.1"), ROUND_HALF_UP)  # fondul fără boală și fără BASS


def _reserve_balance(db, org, user, amount, contrib):
    from app.l6.service import LineSpec, line_inputs, new_document
    from app.posting.engine import post_document

    doc = new_document(db, org.id, "REZ-1", date(2026, 10, 31), user.id)
    specs = [LineSpec("713", "538.1.1", D(amount), "Rezerva concedii"), LineSpec("713", "538.1.2", D(contrib), "Rezerva contribuții")]
    post_document(db, organization_id=org.id, document_id=doc.id, lines=line_inputs(db, org.id, specs, date(2026, 10, 31)), user_id=user.id,
                  rule_refs=["test"])


def _policy(db, org, **settings):
    from app.posting.models import AccountingPolicy
    from app.posting.rules import policy_in_force

    pol = policy_in_force(db, org.id, date(Y, M, 1))
    if pol is None:
        pol = AccountingPolicy(organization_id=org.id, valid_from=date(2026, 1, 1), settings={})
        db.add(pol)
    pol.settings = {**(pol.settings or {}), **settings}
    db.flush()


def test_plata_concediului_din_rezerva_538_ca_in_1c(db, ong):
    user, *_ = ong
    org, c, *_ = staff(db, ong)
    make_accounts(db, org, "538.1.1", "538.1.2")
    _reserve_balance(db, org, user, "1000", "100")
    _policy(db, org, vacation_from_reserve=True)
    ab = service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    _calc_month(db, org, user)
    e = db.scalar(select(PayrollEntry))
    lines = [(code(db, x.debit_account_id), code(db, x.credit_account_id), x.amount) for x in db.scalars(
        select(EntryLine).where(EntryLine.organization_id == org.id, EntryLine.entry_date == date(Y, M, 30)))]
    # rezerva (1 000) nu acoperă concediul (2 380,95): coeficientul = 1000 / 2380,95, deci exact soldul se trece pe 538.1.1
    assert ("538.1.1", "531", D("1000.00")) in lines and ("538.1.2", "533", D("100.00")) in lines
    salary = sum(a for d, k, a in lines if k == "531" and d != "538.1.1")
    assert salary == e.gross - D("1000.00")
    det = e.calc_details["vacation_reserve"]
    assert D(det["vacation"]) == ab.amount and D(det["from_reserve"]) == D("1000.00")
    # la recalcul folosirea din luna curentă nu micșorează soldul: aceleași sume
    _calc_month(db, org, user)
    again = [(code(db, x.debit_account_id), x.amount) for x in db.scalars(
        select(EntryLine).where(EntryLine.organization_id == org.id, EntryLine.entry_date == date(Y, M, 30)))]
    assert ("538.1.1", D("1000.00")) in again and sum(1 for d, _ in again if d == "538.1.1") == 1


def test_concediu_acoperit_integral_si_fara_setare(db, ong):
    user, *_ = ong
    org, c, *_ = staff(db, ong)
    make_accounts(db, org, "538.1.1", "538.1.2")
    _reserve_balance(db, org, user, "5000", "2000")
    service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    _calc_month(db, org, user)  # fără setare: concediul rămâne pe cheltuieli
    q = select(EntryLine).where(EntryLine.organization_id == org.id, EntryLine.entry_date == date(Y, M, 30))
    assert not [x for x in db.scalars(q) if code(db, x.debit_account_id).startswith("538")]
    _policy(db, org, vacation_from_reserve=True)
    _calc_month(db, org, user)
    e = db.scalar(select(PayrollEntry))
    det = e.calc_details["vacation_reserve"]
    assert det["from_reserve"] == det["vacation"] and det["coef_amount"] == "1.0000"
    cnas_part = (e.cnas_employer * D(det["vacation"]) / e.gross).quantize(D("0.01"))
    assert D(det["cnas_from_reserve"]) == cnas_part


def test_boala_media_zilnica_ca_in_1c_fara_sarbatori(db, ong):
    user, *_ = ong
    org, c, *_ = staff(db, ong)
    run_step(db, org.id, 2026, 8, "payroll", user.id)  # august: 27 și 31 sunt sărbători
    ab = service.create_absence(db, org.id, None, kind="sick", contract_id=c.id, start=date(2026, 11, 2), end=date(2026, 11, 8),
                                contribution_years=D(10))
    avg = (D("10000") / (31 - 2)).quantize(D("0.0001"))  # (venit / lucrate × normă) / (zile calendaristice − sărbători)
    assert ab.avg_daily == avg and ab.base_days == 29
    daily = (avg * 80 / 100).quantize(D("0.01"))  # Окр(media × % / 100, 2)
    assert ab.employer_amount == daily * 3 and ab.cnas_amount == daily * 4


def test_rezident_it_park_salariu_fara_impozite_si_impozit_unic(db, ong):
    from app.itpark import service as itpark
    from app.l6.service import LineSpec, line_inputs, new_document
    from app.posting.engine import post_document

    org, c, acc, *_ = staff(db, ong)
    with pytest.raises(PostingError, match="IT Park"):
        itpark.compute(db, org.id, Y, M)
    _policy(db, org, it_park_resident=True)
    r = calc_of(db, c)
    assert r.gross == D("10000.00") and r.net == D("10000.00") and r.cnas == r.cnam == r.income_tax == 0
    assert "it_park" in r.details
    with pytest.raises(PostingError, match="salariul mediu"):
        itpark.compute(db, org.id, Y, M)
    _policy(db, org, it_park_avg_salary=15000)
    have = set(db.scalars(select(Account.code).where(Account.organization_id == org.id)))
    make_accounts(db, org, *[c for c in ("611", "221", "731", "534") if c not in have])
    doc = new_document(db, org.id, "V-1", date(Y, M, 10), None)
    post_document(db, organization_id=org.id, document_id=doc.id, rule_refs=["test"], user_id=None,
                  lines=line_inputs(db, org.id, [LineSpec("221", "611", D("100000"), "Servicii IT")], date(Y, M, 10)))
    m = itpark.compute(db, org.id, Y, M)
    assert m.revenue == D("100000") and m.employees == 1 and m.tax == D("7000.00") and m.applied == "rate"
    _policy(db, org, it_park_avg_salary=30000)  # 30% × 30 000 × 1 = 9 000 > 7 000 → minimul
    m, doc_id = itpark.post(db, org.id, None, Y, M)
    assert m.tax == D("9000.00") and m.applied == "minimum"
    m, doc_id2 = itpark.post(db, org.id, None, Y, M)  # recalcularea înlocuiește documentul
    lines = db.scalars(select(EntryLine).where(EntryLine.organization_id == org.id, EntryLine.document_id.in_([doc_id, doc_id2]))).all()
    assert [(x.document_id, x.amount) for x in lines] == [(doc_id2, D("9000.00"))]


def test_calculator_brut_net_total_si_contract_pe_salariu_total(client, db, ong):
    from tests.conftest import auth_headers

    org, c, *_ = staff(db, ong)
    user = ong[0]
    base = f"/organizations/{org.id}/salary-calculator"
    h = auth_headers(user)
    g = client.get(base, params={"amount": "10000", "basis": "gross", "on_date": "2026-12-01", "personal": "false"}, headers=h).json()
    assert g["total"] == "12400.00" and g["cnam"] == "900.00" and g["income_tax"] == "1092.00" and g["net"] == "8008.00"
    t = client.get(base, params={"amount": "12400", "basis": "total", "on_date": "2026-12-01", "personal": "false"}, headers=h).json()
    assert t["gross"] == "10000.00"
    n = client.get(base, params={"amount": "8008", "basis": "net", "on_date": "2026-12-01", "personal": "false"}, headers=h).json()
    assert n["gross"] == "10000.00"
    # contractul cu „salariul total” 12400 (fondul social inclus) → brut 10000
    c.gross_amount, c.amount_basis = D("12400.00"), "total"
    db.flush()
    r = calc_of(db, c)
    assert r.gross == D("10000.00") and r.cnas == D("2400.00")


def test_suma_totala_la_contract_civil_si_rotunjire_in_lei(db, ong):
    org, c, *_ = staff(db, ong)
    _, _, _, g, bl, _ = ong
    ana = person(db, org, "Exemplu Ana")
    civ = contract(db, ana, kind=ContractType.civil, gross="1600", main=False, funding=[(g["sor"], bl["sal"], 100)])
    civ.amount_basis = "total"
    c.gross_amount, c.amount_basis = D("15600.00"), "total"
    db.flush()
    assert calc_of(db, civ).gross == D("1290.32")  # ca în 1C: 1600 / 1,24
    assert calc_of(db, c).gross == D("12580.64")
    _policy(db, org, total_gross_rounding="lei")
    assert calc_of(db, c).gross == D("12580.00")


def test_ordine_de_personal_t1_t5_t6_t8(client, db, ong):
    user, org, *_ = ong
    p = person(db, org, "Lungu Vera", "2001111111118")
    h = auth_headers(user)
    base, pr = f"/organizations/{org.id}/l5", f"/organizations/{org.id}/print/hr"
    hire = client.post(f"{base}/hr-orders", json={"kind": "hire", "order_date": "2025-03-10", "person_id": str(p.id), "number": "12", "gross_amount": "8500.50", "position": "Contabil"}, headers=h).json()
    t1 = client.get(f"{pr}/order/{hire['id']}", headers=h).json()
    assert t1["form"] == "T-1" and t1["number"] == "12" and t1["salary"] == {"amount": "8500.50", "lei": "8500", "bani": "50"} and t1["position"] == "Contabil"
    assert client.get(f"{pr}/contract/{hire['new_contract_id']}", headers=h).json()["number"] == "12"  # numărul ordinului de cadre
    tr = client.post(f"{base}/hr-orders", json={"kind": "transfer", "order_date": "2026-02-01", "person_id": str(p.id), "contract_id": hire["new_contract_id"], "position": "Contabil-șef", "gross_amount": "9000"}, headers=h).json()
    t5 = client.get(f"{pr}/order/{tr['id']}", headers=h).json()
    assert t5["form"] == "T-5" and t5["old"]["position"] == "Contabil" and t5["new"]["position"] == "Contabil-șef" and t5["salary"]["lei"] == "9000"
    ab = client.post(f"{base}/absences", json={"kind": "vacation", "contract_id": tr["new_contract_id"], "start_date": "2026-07-06", "end_date": "2026-07-19"}, headers=h).json()
    t6 = client.get(f"{pr}/leave/{ab['id']}", headers=h).json()
    assert t6["form"] == "T-6" and t6["main"]["days"] == 14 and t6["work_from"] == "2026-03-10" and t6["work_to"] == "2027-03-09"
    ds = client.post(f"{base}/hr-orders", json={"kind": "dismissal", "order_date": "2026-11-30", "person_id": str(p.id), "contract_id": tr["new_contract_id"], "unused_leave_days": "7", "reason": "art. 85 CM RM"}, headers=h).json()
    t8 = client.get(f"{pr}/order/{ds['id']}", headers=h).json()
    assert t8["form"] == "T-8" and t8["unused_leave_days"] == "7" and t8["reason"] == "art. 85 CM RM" and t8["dismissal_date"] == "2026-11-30"
    assert client.get(f"{pr}/order/{uuid.uuid4()}", headers=h).status_code == 404
    for kind, item in (("order", hire["id"]), ("order", tr["id"]), ("order", ds["id"]), ("leave", ab["id"])):
        assert client.get(f"/organizations/{org.id}/print/hr-docx/{kind}/{item}", headers=h).content[:2] == b"PK"


def test_calculul_salariului_mediu_tipar(client, db, ong):
    user, org, *_ = ong
    org_, c, *_ = staff(db, ong)
    ab = service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    db.commit()
    r = client.get(f"/organizations/{org.id}/print/hr/average/{ab.id}", headers=auth_headers(user)).json()
    assert r["days"] == 5 and r["avg_daily"] == "333.33" and r["amount"] == "1666.65" and r["source"] == "contract" and r["months"] == []
    import io

    from docx import Document

    w = client.get(f"/organizations/{org.id}/print/docx/average/{ab.id}", headers=auth_headers(user))
    assert w.status_code == 200, w.text
    doc = Document(io.BytesIO(w.content))
    text = " ".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for row in t.rows for c in row.cells])
    assert "Calcularea concediului de odihnă" in text and "1.666,65 lei" in text and "333,33" in text


def test_premiu_ajutor_material_ordine_si_numar_tabelar(client, db, ong):
    user, org, *_ = ong
    h = auth_headers(user)
    base, pr = f"/organizations/{org.id}", f"/organizations/{org.id}/print/hr"
    a = client.post(f"{base}/persons", json={"full_name": "Arama Dan", "idnp": "2002222222227"}, headers=h).json()
    b = client.post(f"{base}/persons", json={"full_name": "Botnari Eva", "idnp": "2003333333336", "tab_number": "00077"}, headers=h).json()
    c3 = client.post(f"{base}/persons", json={"full_name": "Ciobanu Ion", "idnp": "2004444444445"}, headers=h).json()
    assert a["tab_number"] == "00001" and b["tab_number"] == "00077" and c3["tab_number"] == "00078"
    dup = client.post(f"{base}/persons", json={"full_name": "X Y", "idnp": "2005555555554", "tab_number": "00077"}, headers=h)
    assert dup.status_code == 422 and "Botnari" in dup.text
    cids = []
    for p in (a, b):
        r = client.post(f"{base}/l5/hr-orders", json={"kind": "hire", "order_date": "2026-01-05", "person_id": p["id"], "gross_amount": "8000", "position": "Expert"}, headers=h)
        cids.append(r.json()["new_contract_id"])
    t1 = client.get(f"{pr}/contract/{cids[1]}", headers=h).json()
    assert t1["tab_number"] == "00077"
    ids = [client.post(f"{base}/l5/absences", json={"kind": "bonus", "contract_id": cid, "start_date": "2026-11-20", "end_date": "2026-11-20", "number": "5-p",
                                                    "amount": amt, "note": "rezultate bune în proiect"}, headers=h).json()["id"]
           for cid, amt in zip(cids, ("1000", "1500.50"))]
    t11 = client.get(f"{pr}/bonus/{ids[0]}", headers=h).json()
    assert t11["form"] == "T-11a" and [r["person"] for r in t11["rows"]] == ["Arama Dan", "Botnari Eva"] and t11["total"] == "2500.50"
    assert t11["rows"][1]["tab_number"] == "00077" and t11["motive"] == "rezultate bune în proiect"
    am = client.post(f"{base}/l5/absences", json={"kind": "material_aid", "contract_id": cids[0], "start_date": "2026-11-25", "end_date": "2026-11-25", "amount": "1500.50", "note": "cerere nr. 3"}, headers=h).json()
    r = client.get(f"{pr}/material-aid/{am['id']}", headers=h).json()
    assert r["amount_words"] == "o mie cinci sute de lei 50 bani" and r["reason"] == "cerere nr. 3" and r["tab_number"] == "00001"
    assert client.get(f"{pr}/bonus/{am['id']}", headers=h).status_code == 404
    import io

    from docx import Document

    wd = f"/organizations/{org.id}/print/hr-docx"
    for kind, item, title in (("bonus", ids[0], "privind stimulentele angajaților"), ("material-aid", am["id"], "privind plata ajutorului material"),
                              ("contract", cids[0], "privind angajarea salariatului la muncă")):
        r = client.get(f"{wd}/{kind}/{item}", headers=h)
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats"), r.text
        doc = Document(io.BytesIO(r.content))
        text = "\n".join(p.text for p in doc.paragraphs) + "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
        assert title in text and "Arama Dan" in text
    assert "00077" in "".join(c.text for t in Document(io.BytesIO(client.get(f"{wd}/bonus/{ids[0]}", headers=h).content)).tables for row in t.rows for c in row.cells)
    assert client.get(f"{wd}/nimic/{ids[0]}", headers=h).status_code == 404


def test_numar_mediu_bns_timp_partial_si_suspendare():
    """Numărul mediu ca în precizările BNS: norma parțială proporțional, zilele suspendate nu intră, o persoană = cel mult 1."""
    from app.l5.m3 import monthly_avg
    from app.payroll.models import Contract as C

    p1, p2 = uuid.uuid4(), uuid.uuid4()
    half = C(id=uuid.uuid4(), person_id=p1, start_date=date(2026, 1, 1), end_date=None, work_rate=D("0.5"))
    full = C(id=uuid.uuid4(), person_id=p2, start_date=date(2026, 1, 1), end_date=None, work_rate=D("1"))
    extra = C(id=uuid.uuid4(), person_id=p2, start_date=date(2026, 1, 1), end_date=None, work_rate=D("0.5"))
    susp = {full.id: {date(2026, 4, d) for d in range(1, 16)}}  # 15 zile fără plată în aprilie
    assert monthly_avg([half, full, extra], {}, 2026, 4) == D("1.5")
    got = monthly_avg([half, full], susp, 2026, 4)
    assert got == D("0.5") + D(15) / 30
    assert monthly_avg([half], {}, 2026, 4, fte=False) == 1


def test_concediul_media_din_ultimele_3_luni_si_sarbatoarea_nu_e_zi_de_concediu(db, ong):
    """HG 426/2004: media zilnică pentru concediul de odihnă — ultimele 3 luni calendaristice (zile fără sărbători);
    25.12 nu se plătește ca zi de concediu și nu se scade din zilele lucrate."""
    from app.l5.models import AbsenceMonth
    from app.payroll.models import PayrollPeriod

    org, c, *_ = staff(db, ong)
    for m, g in [(5, "30000"), (6, "30000"), (7, "30000"), (8, "9000"), (9, "9000"), (10, "9000")]:
        p = PayrollPeriod(organization_id=org.id, year=2026, month=m, is_closed=True)
        db.add(p)
        db.flush()
        db.add(PayrollEntry(period_id=p.id, contract_id=c.id, income_code="SAL", gross=D(g), net=D(g),
                            calc_details={"working_days": {"worked": 21, "month": 21}}))  # fmt: skip
    db.flush()
    ab = service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 11, 9), end=date(2026, 11, 13))
    # aug. (31 − 27 și 31 august) + sept. 30 + oct. 31 = 90 zile; mai–iulie nu intră
    assert ab.base_total == D("27000.00") and ab.base_days == 90 and ab.avg_daily == D("300.00") and ab.amount == D("1500.00")
    dec = service.create_absence(db, org.id, None, kind="vacation", contract_id=c.id, start=date(2026, 12, 17), end=date(2026, 12, 31))
    wd = {(x.year, x.month): x.working_days for x in db.scalars(select(AbsenceMonth).where(AbsenceMonth.absence_id == dec.id))}
    assert wd == {(2026, 12): 10} and dec.amount == (dec.avg_daily * 14).quantize(D("0.01"))


def test_lunile_aduse_din_1c_raman_cum_sunt_impozitul_lunii_nu_le_repara(db, ong):
    """Lunile importate din 1C (impozitul împărțit între contracte, greșeli vechi) se iau ca achitate: impozitul
    lunii curente e cel al lunii, nu „returnează” sau „reține” diferențe din urmă."""
    from tests.test_payroll import exempt as give_exemption
    from app.payroll.models import PayrollPeriod

    org, c, *_ = staff(db, ong, gross="8064")
    give_exemption(db, c)
    for m in range(1, 11):
        p = PayrollPeriod(organization_id=org.id, year=2026, month=m, is_closed=True)
        db.add(p)
        db.flush()
        # 1C a reținut mai mult în lunile 1–5 (o parte era a altui contract, împărțită proporțional la import)
        db.add(PayrollEntry(period_id=p.id, contract_id=c.id, income_code="SAL", gross=D("8064"), cnam_employee=D("725.76"),
                            personal_exemption=D("2475"), income_tax=D("675.47") if m <= 5 else D("583.59"),
                            net=D("6662.77"), calc_details={"source": "1C"}))  # fmt: skip
    db.flush()
    r = calc_of(db, c)  # noiembrie
    assert r.income_tax == D("583.59")  # (8064 − 725.76 − 2475) × 12%
