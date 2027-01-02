"""Raportul depus arată linia proiectului pe care a fost plătit angajatul: contractul cu exact brutul din raport
(salariul net + impozitul + CNAM de pe aceeași linie, la aceeași dată) trece pe linia proiectului; celălalt contract al
aceleiași persoane (alt proiect) rămâne cum e. Persoana poate fi de două ori în catalog. Date inventate."""

from datetime import date
from decimal import Decimal as D

from app.core import crypto
from app.core.enums import ContractType
from app.donor_reports.models import DonorReport, DonorReportRow
from app.donor_reports.staff_link import link_staff
from app.grants.models import BudgetLine, Grant
from app.payroll.models import Contract, ContractFunding, PayrollEntry, PayrollPeriod, Person
from tests.conftest import make_org, make_user


def test_contractul_platit_din_proiect_trece_pe_linia_lui(db):
    user = make_user(db, "rapang@exemplu.md")
    org = make_org(db, user, "AO Raport Angajați")
    old = Grant(organization_id=org.id, code="P-VECHI", title="Proiect vechi", currency="MDL", total_amount=D(1000),
                start_date=date(2025, 1, 1), end_date=date(2027, 12, 31))  # fmt: skip
    new = Grant(organization_id=org.id, code="G-NOU", title="Proiect nou", currency="EUR", total_amount=D(1000),
                start_date=date(2026, 3, 1), end_date=date(2027, 8, 31))  # fmt: skip
    db.add_all([old, new])
    db.flush()
    old_line = BudgetLine(grant_id=old.id, code="1", name="Resurse umane", planned_amount=D(0))
    line = BudgetLine(grant_id=new.id, code="1.1.1", name="Coordonator", planned_amount=D(0))
    db.add_all([old_line, line])
    a = Person(organization_id=org.id, full_name="TESTESCU ANA", idnp_enc=crypto.encrypt("2099000000013"))
    b = Person(organization_id=org.id, full_name="Testescu Ana", idnp_enc=crypto.encrypt(""))  # dublura din 1C
    db.add_all([a, b])
    db.flush()
    other = Contract(person_id=a.id, type=ContractType.cim, start_date=date(2026, 1, 1), gross_amount=D(4000))
    paid = Contract(person_id=b.id, type=ContractType.cim, start_date=date(2026, 3, 1), gross_amount=D(12580))
    db.add_all([other, paid])
    db.flush()
    for c in (other, paid):
        c.funding.append(ContractFunding(grant_id=old.id, budget_line_id=old_line.id, share_percent=D(100), valid_from=c.start_date))
    for m in (3, 4):
        p = PayrollPeriod(organization_id=org.id, year=2026, month=m, is_closed=True)
        db.add(p)
        db.flush()
        db.add_all([PayrollEntry(period_id=p.id, contract_id=other.id, income_code="SAL", gross=D(4000)),
                    PayrollEntry(period_id=p.id, contract_id=paid.id, income_code="SAL", gross=D(12580))])  # fmt: skip
    rep = DonorReport(organization_id=org.id, grant_id=new.id, number=1, period_start=date(2026, 3, 1), period_end=date(2026, 5, 31))
    db.add(rep)
    db.flush()
    rows = [DonorReportRow(report_id=rep.id, budget_line_id=line.id, pay_date=date(2026, 4, 6), payee=payee, description=text, amount_mdl=amt)
            for payee, text, amt in (("Testescu Ana", "Salariu coordonator, martie 2026", D("10470.07")),
                                     ("Min. Fin. - Trez. de Stat", "12% impozit pe venit luna 03.2026", D("977.73")),
                                     (None, "9% prima de asigurare obligatorie de asistență medicală", D("1132.20")),
                                     (None, "24% contribuții de asigurări sociale de stat", D("3019.20")))]  # fmt: skip
    db.add_all(rows)
    db.flush()
    out = link_staff(db, org.id, new, rows)
    assert [(x["line"], x["from"]) for x in out] == [("1.1.1", "2026-03-01")]
    assert [(f.grant_id, f.budget_line_id, f.cnas_budget_line_id, f.valid_from) for f in paid.funding] == [
        (new.id, line.id, line.id, date(2026, 3, 1))]  # finanțarea veche începea tot din martie: se înlocuiește
    assert [(f.grant_id, f.valid_to) for f in other.funding] == [(old.id, None)]  # celălalt contract rămâne
    assert link_staff(db, org.id, new, rows) == []  # repetat: nimic nou
