"""Impozitul pe venit din salarii cumulativ anual (CIM de bază, cod SAL) și scutirile 2026."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.enums import ContractType
from app.month_close.service import run_step
from app.payroll import calc
from app.payroll.calc import YtdState, ytd_step
from app.payroll.models import Contract, ExemptionClaim, PayrollEntry
from app.taxes.models import TaxRate
from tests.test_payroll import calc_of, contract, exempt, ong, person  # noqa: F401  (fixture `ong`)

D = Decimal
RATE = TaxRate(code="INCOME_TAX", value=D(12), is_percent=True, valid_from=date(2018, 1, 1))


def step(state, gross, **kw):
    cnam = calc.money(D(gross) * D(9) / 100)
    args = dict(personal=D("2475"), spouse=D(0), dependents=D(0), tax_rate=RATE, ceiling=D(360000))
    args.update(kw)
    return ytd_step(state, gross=D(gross), cnam=cnam, **args)


def test_pas_cumulativ_cu_numerele_din_ipc21():
    """IPC21 ian–feb 2026: brut 7 192,00 → 7 155,93; impozitul lunii = cumulat − reținut."""
    jan = step(YtdState(), "7192.00")
    assert jan.base == D("6544.72") and jan.taxable == D("4069.72")  # 7 192 − 647,28 − 2 475
    assert jan.to_withhold == D("488.37") and jan.withheld_before == 0
    feb = step(jan.state, "7155.93")
    # baza cumulată 6 544,72 + 6 511,90 = 13 056,62; scutiri 4 950 → 8 106,62 × 12% = 972,79
    assert feb.base == D("13056.62") and feb.personal == D("4950")
    assert feb.cumulated_tax == D("972.79")
    assert feb.withheld_before == D("488.37") and feb.to_withhold == D("484.42")
    assert calc.money(D("7155.93") * 24 / 100) == D("1717.42")  # CAS angajator, IPC21 februarie
    assert calc.money(D("7451.00") * 24 / 100) == D("1788.24")
    assert calc.money(D("7192.00") * 24 / 100) == D("1726.08")


def test_impozitul_nu_e_negativ_decat_la_recalcul_explicit():
    jan = step(YtdState(), "10000")
    feb = step(jan.state, "0", personal=D("2475"))  # venit zero: cumulatul scade sub reținut
    assert feb.to_withhold >= 0
    low = step(YtdState(withheld=D("2000")), "1000")
    assert low.to_withhold == 0
    refund = step(YtdState(withheld=D("2000")), "1000", allow_refund=True)
    assert refund.to_withhold < 0


def test_plafonul_de_venit_pierde_scutirea_personala():
    over = step(YtdState(), "400000")  # baza 364 000 ≥ 360 000
    assert over.ceiling_exceeded and over.personal == 0
    assert over.taxable == D("364000.00") and over.to_withhold == D("43680.00")
    ok = step(YtdState(), "300000")
    assert not ok.ceiling_exceeded and ok.personal == D("2475")


def test_scutirea_cumulata_creste_cu_lunile(db, ong):
    _, org, _, g, bl, _ = ong
    c = contract(db, person(db, org), funding=[(g["sor"], bl["sal"], 100)], start=date(2026, 6, 1))
    exempt(db, c)
    r = calc_of(db, c)  # noiembrie: cererea activă din iunie → 6 luni
    assert r.personal_exemption == D("14850.00")


def test_cumulul_si_civilul_nu_intra_in_baza_cumulata(db, ong):
    _, org, _, g, bl, _ = ong
    p = person(db, org)
    main = contract(db, p, gross="10000", funding=[(g["sor"], bl["sal"], 100)])
    exempt(db, main)
    secondary = contract(db, p, gross="4000", main=False, funding=[(g["sor"], bl["sal"], 100)])
    civil = contract(db, p, ContractType.civil, gross="5000", main=False, funding=[(g["sor"], bl["sal"], 100)])
    base = calc_of(db, main)
    assert base.income_tax == D("795.00")  # neschimbat de celelalte două contracte
    db.expire_all()
    sec = calc.calculate_contract(db, db.get(Contract, secondary.id), 2026, 11)
    assert sec.personal_exemption == 0 and sec.income_tax == D("436.80")  # 12% × (4 000 − 360)
    civ = calc_of(db, civil)
    assert civ.personal_exemption == 0 and civ.income_tax == D("546.00")  # 12% × (5 000 − 450), fără scutire


def test_spouse_si_intretinuti_cu_dizabilitati_2026(db, ong):
    _, org, _, g, bl, _ = ong
    c = contract(db, person(db, org), funding=[(g["sor"], bl["sal"], 100)], start=date(2026, 11, 1))
    exempt(db, c)
    exempt(db, c, "spouse")
    exempt(db, c, "disabled_dependents", 1)
    r = calc_of(db, c)
    assert r.personal_exemption == D("2475.00")
    assert r.dependents_exemption == D("3630.00")  # 21 780 / 12 pentru soț + 21 780 / 12 pentru întreținut cu dizabilități
    assert D(r.details["cumulative"]["taxable"]) == D("10000") - D("900") - D("2475") - D("3630")


def test_scutirea_majorata_2026_si_valorile_2025_pastrate(db):
    def rate(code, on):
        return calc.rate_in_force(db, code, ContractType.cim, on).value

    assert rate("MAJOR_PERSONAL_EXEMPTION_YEAR", date(2026, 3, 1)) == D(34620)
    # valorile SFS: 2025 = 2026 (34 620 / 21 780), 2024 = 31 500 / 19 800 / 27 000
    assert rate("MAJOR_PERSONAL_EXEMPTION_YEAR", date(2025, 12, 31)) == D(34620)
    assert rate("MAJOR_PERSONAL_EXEMPTION_YEAR", date(2024, 6, 1)) == D(31500)
    assert rate("PERSONAL_EXEMPTION_YEAR", date(2024, 6, 1)) == D(27000)
    assert rate("DISABLED_DEPENDENT_EXEMPTION_YEAR", date(2026, 1, 1)) == D(21780)
    assert rate("DISABLED_DEPENDENT_EXEMPTION_YEAR", date(2025, 6, 1)) == D(21780)
    assert rate("DISABLED_DEPENDENT_EXEMPTION_YEAR", date(2024, 6, 1)) == D(19800)
    assert rate("SPOUSE_EXEMPTION_YEAR", date(2026, 1, 1)) == D(21780)
    assert rate("EXEMPTION_INCOME_CEILING", date(2026, 1, 1)) == D(360000)
    assert rate("DEPENDENT_INCOME_CEILING", date(2026, 1, 1)) == D(12400)
    assert rate("PERSONAL_EXEMPTION_YEAR", date(2026, 1, 1)) == D(29700)


def test_scutirea_soțului_refuzata_daca_are_scutire_proprie(db, ong):
    _, org, _, g, bl, _ = ong
    c = contract(db, person(db, org), funding=[(g["sor"], bl["sal"], 100)], start=date(2026, 11, 1))
    exempt(db, c)
    db.add(ExemptionClaim(person_id=c.person_id, contract_id=c.id, kind="spouse", valid_from=date(2026, 1, 1),
                          spouse_has_exemption=True))  # fmt: skip
    db.flush()
    r = calc_of(db, c)
    assert r.dependents_exemption == 0 and r.details["exemption_warnings"]


def test_recalcularea_unei_luni_reface_lunile_urmatoare(db, ong):
    user, org, _, g, bl, _ = ong
    c = contract(db, person(db, org), gross="10000", funding=[(g["sor"], bl["sal"], 100)], start=date(2026, 9, 1))
    exempt(db, c)
    for m in (9, 10):
        run_step(db, org.id, 2026, m, "payroll", user.id)

    def tax(m):
        db.expire_all()
        return db.scalar(
            select(PayrollEntry.income_tax).join_from(PayrollEntry, Contract).where(PayrollEntry.contract_id == c.id)
            .where(PayrollEntry.period_id == calc_period(db, org, m))
        )  # fmt: skip

    def calc_period(db, org, m):
        from app.payroll.service import get_period

        return get_period(db, org.id, 2026, m).id

    assert tax(9) == D("795.00") and tax(10) == D("795.00")
    db.expire_all()
    c = db.get(Contract, c.id)
    c.gross_amount = D("12000")
    db.flush()
    r = run_step(db, org.id, 2026, 9, "payroll", user.id)  # septembrie recalculat → octombrie se refă
    assert not r.warnings
    assert tax(9) == D("1013.40")  # 12% × (12 000 − 1 080 − 2 475)
    # octombrie: cumulat 2 luni din contractul nou (12 000) — impozit cumulat − reținut în septembrie
    assert tax(10) == D("1013.40")  # cumulat 2 026,80 − 1 013,40 reținut în septembrie


def test_scutirile_2027_dupa_legea_247(db, ong):
    def rate(code, on):
        return calc.rate_in_force(db, code, ContractType.cim, on).value

    assert rate("PERSONAL_EXEMPTION_YEAR", date(2026, 12, 31)) == D(29700)
    assert rate("PERSONAL_EXEMPTION_YEAR", date(2027, 1, 1)) == D(40020)
    assert rate("MAJOR_PERSONAL_EXEMPTION_YEAR", date(2027, 1, 1)) == D(46680)
    assert rate("DEPENDENT_EXEMPTION_YEAR", date(2027, 1, 1)) == D(11040)
    assert rate("DEPENDENT_EXEMPTION_YEAR", date(2026, 12, 31)) == D(9900)
    _, org, _, g, bl, _ = ong
    c = contract(db, person(db, org), funding=[(g["sor"], bl["sal"], 100)], start=date(2027, 1, 1))
    exempt(db, c)
    db.expire_all()
    r = calc.calculate_contract(db, db.get(Contract, c.id), 2027, 1)
    assert r.personal_exemption == D("3335.00")  # 40 020 / 12
