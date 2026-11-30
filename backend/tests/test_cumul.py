"""Cumul intern și cumul extern: scutirile o singură dată, baza cumulată, contractul civil separat."""

from datetime import date
from decimal import Decimal

from app.core.enums import ContractType
from app.payroll import calc
from app.payroll.models import Contract
from tests.conftest import auth_headers
from tests.test_payroll import Y, M, calc_of, contract, exempt, ong, person  # noqa: F401
from tests.test_payroll_api import api, base, contract_body, new_person  # noqa: F401


def _funding(ong):
    _, _, _, grants, lines, _ = ong
    return [(grants["sor"], lines["sal"], "100")]


def _set(db, c, kind, employer=None):
    c.cumul_kind = kind
    c.is_main_job = kind == "baza"
    c.external_employer = employer
    db.flush()


def test_cumul_intern_scutirea_o_singura_data(db, ong):
    # baza 2 000 lei/lună, cumul intern 8 000: împreună peste scutirea de 2 475 → scutirea se aplică o singură dată
    org = ong[1]
    p = person(db, org)
    main = contract(db, p, gross="2000", main=True, funding=_funding(ong))
    _set(db, main, "baza")
    exempt(db, main)
    intern = contract(db, p, gross="8000", main=False, funding=_funding(ong))
    _set(db, intern, "intern")
    m, i = calc_of(db, main), calc_of(db, intern)
    assert m.personal_exemption > 0 and i.personal_exemption == 0
    # baza cumulată = (brut − CNAM) al ambelor, minus scutirea o singură dată
    base_total = (m.gross - m.cnam) + (i.gross - i.cnam)
    expected = max(Decimal(0), base_total - Decimal("2475"))
    assert m.income_tax + i.income_tax == calc.money(expected * Decimal("0.12")) or abs(
        m.income_tax + i.income_tax - expected * Decimal("0.12")
    ) <= Decimal("0.02")
    assert i.details["internal"]["to_withhold"] == str(i.income_tax)


def test_cumul_intern_scutirea_consumata_de_baza(db, ong):
    # baza 10 000 depășește scutirea → cumulul intern plătește 12% pe toată baza proprie
    p = person(db, ong[1])
    main = contract(db, p, gross="10000", main=True, funding=_funding(ong))
    _set(db, main, "baza")
    exempt(db, main)
    intern = contract(db, p, gross="3000", main=False, funding=_funding(ong))
    _set(db, intern, "intern")
    i = calc_of(db, intern)
    assert i.income_tax == calc.money((i.gross - i.cnam) * Decimal("0.12"))


def test_cumul_extern_fara_scutiri_12_la_suta(db, ong):
    p = person(db, ong[1])
    ext = contract(db, p, gross="3000", main=False, funding=_funding(ong))
    _set(db, ext, "extern", "SRL Beta, IDNO 1002600000000")
    c = calc_of(db, ext)
    assert c.personal_exemption == 0 and c.dependents_exemption == 0
    assert c.income_tax == calc.money((c.gross - c.cnam) * Decimal("0.12"))
    assert c.details["cumul_extern"]["employer"].startswith("SRL Beta")


def test_contract_civil_ramane_separat(db, ong):
    p = person(db, ong[1])
    main = contract(db, p, gross="2000", main=True, funding=_funding(ong))
    _set(db, main, "baza")
    exempt(db, main)
    civil = contract(db, p, kind=ContractType.civil, gross="5000", main=False, funding=_funding(ong))
    c = calc_of(db, civil)
    assert c.personal_exemption == 0
    assert c.income_tax == calc.money((c.gross - c.cnam) * Decimal("0.12"))
    # baza nu e afectată de contractul civil
    assert calc_of(db, main).income_tax == calc.money(max(Decimal(0), (main.gross_amount - calc_of(db, main).cnam) - Decimal("2475")) * Decimal("0.12"))


def test_api_cumul_validari(api):
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    url = f"{base(org)}/contracts"
    # extern cu angajator; scutirile nu se acceptă la cumul
    r = client.post(url, json=contract_body(p["id"], grants, lines, is_main_job=False, cumul_kind="extern",
                                            external_employer="SRL Beta", exemptions=[]), headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["cumul_kind"] == "extern" and r.json()["external_employer"] == "SRL Beta"
    r = client.post(url, json=contract_body(p["id"], grants, lines, is_main_job=False, cumul_kind="intern"), headers=h)
    assert r.status_code == 422  # scutiri la cumul intern
    r = client.post(url, json=contract_body(p["id"], grants, lines, is_main_job=False, cumul_kind="intern",
                                            exemptions=[]), headers=h)
    assert r.status_code == 201 and r.json()["is_main_job"] is False
    r = client.post(url, json=contract_body(p["id"], grants, lines, is_main_job=False, cumul_kind="intern",
                                            external_employer="X", exemptions=[]), headers=h)
    assert r.status_code == 422  # angajatorul doar la extern
    r = client.post(url, json=contract_body(p["id"], grants, lines, cumul_kind="altceva"), headers=h)
    assert r.status_code == 422
    r = client.post(url, json=contract_body(p["id"], grants, lines, type="civil", is_main_job=False, cumul_kind="intern",
                                            exemptions=[]), headers=h)
    assert r.status_code == 422
    # fără cumul_kind: de bază → baza
    r = client.post(url, json=contract_body(p["id"], grants, lines), headers=h)
    assert r.status_code == 201 and r.json()["cumul_kind"] == "baza" and r.json()["is_main_job"] is True
