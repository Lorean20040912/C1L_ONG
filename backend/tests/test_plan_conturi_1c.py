"""Planul de conturi și regulile de postare față de configurația 1C „Бухгалтерия для Молдовы + НКО” (v3.0.63.11).

`tests/data/plan_conturi_1c.json` = codurile și tipul (activ/pasiv/bifuncțional) din `ChartOfAccounts.Хозрасчетный`
(date predefinite ale configurației); aici verificăm că șabloanele de plan, regulile standard și cotele TVA nu se abat.
"""

import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, text

from app.features.models import CoaTemplate
from app.posting.models import PostingRule
from app.taxes.models import TaxRate

PLAN_1C: dict[str, str] = json.loads((Path(__file__).parent / "data" / "plan_conturi_1c.json").read_text())

# 331 (închiderea anului, fix_0001) e bifuncțional în aplicație: primește și pierderea, și profitul anului
TIP_DIFERIT_ADMIS = {"331", "336", "351"}  # conturile rezultatului: profit sau pierdere
# subconturi din modificările ulterioare ale planului general (lipsesc în configurația 1C v3.0.63.11)
NOI_OFICIALE = {"142.2", "142.3", "214.2"}


def _latest(db, code):
    return db.scalar(select(CoaTemplate).where(CoaTemplate.code == code).order_by(CoaTemplate.version.desc()))


def test_sabloanele_de_plan_au_conturi_si_tipuri_din_1c(db):
    for tpl_code in ("ngo", "general"):
        tpl = _latest(db, tpl_code)
        assert tpl.version >= 2, tpl_code
        codes = [a["code"] for a in tpl.accounts]
        assert len(codes) == len(set(codes)), f"{tpl_code}: coduri duplicate"
        for acc in tpl.accounts:
            if acc["code"] in NOI_OFICIALE:
                continue
            assert acc["code"] in PLAN_1C, f"{tpl_code}: contul {acc['code']} nu există în planul 1C"
            if acc["code"] not in TIP_DIFERIT_ADMIS:
                assert acc["kind"] == PLAN_1C[acc["code"]], f"{tpl_code}: {acc['code']} are tipul {acc['kind']}"


def test_fondurile_ong_sunt_subconturile_341_2_si_341_3(db):
    ngo = {a["code"]: a for a in _latest(db, "ngo").accounts}
    assert {"341.1", "341.2", "341.3", "341.4"} <= set(ngo)
    assert not {"3411", "3412"} & set(ngo)
    general = {a["code"] for a in _latest(db, "general").accounts}
    assert {"123", "124", "112", "113", "225", "226", "523", "533", "534.4"} <= general
    # 111, 114, 522, 532, 535 sunt acum în plan, dar cu denumirile oficiale (nu sensurile greșite din prima versiune)
    from app.catalogs.coa_119 import NOMENCLATOR

    official = dict(NOMENCLATOR)
    names = {a["code"]: a["name"] for a in _latest(db, "general").accounts}
    for code in ("111", "114", "522", "532", "535"):
        assert names[code] == official[code], code


def test_regulile_standard_folosesc_doar_conturi_din_planul_1c(db):
    rules = db.scalars(select(PostingRule).where(PostingRule.organization_id.is_(None))).all()
    assert rules
    for rule in rules:
        for code in (rule.debit_account, rule.credit_account):
            if code.startswith("{"):  # cont ales în politica contabilă
                continue
            assert code in PLAN_1C, f"{rule.document_type}/{rule.operation}: contul {code} nu există în planul 1C"
    used = {c for r in rules for c in (r.debit_account, r.credit_account)}
    assert {"341.2", "341.3"} <= used and not {"3411", "3412"} & used


def test_reguli_cheie_ong_dupa_1c(db):
    def pairs(doc_type, operation):
        rows = db.scalars(
            select(PostingRule).where(
                PostingRule.organization_id.is_(None), PostingRule.document_type == doc_type, PostingRule.operation == operation
            )
        ).all()
        return {(r.debit_account, r.credit_account) for r in rows}

    assert ("341.2", "124") in pairs("month_close.depreciation", "depreciation")
    assert {("537", "341.2"), ("425", "341.2")} <= pairs("invoice", "fixed_asset_fund")
    assert {("537", "341.3"), ("425", "341.3")} <= pairs("grant_close", "unused_to_own_funds")
    assert ("537", "535") in pairs("invoice", "deferred_income")


def test_cotele_tva_din_1c(db):
    rates = {r.code: r.value for r in db.scalars(select(TaxRate).where(TaxRate.code.like("VAT_%")))}
    assert rates == {"VAT_STANDARD": Decimal(20), "VAT_REDUCED": Decimal(8), "VAT_ZERO": Decimal(0)}


def test_conturile_organizatiilor_nu_pastreaza_codurile_vechi(db):
    assert db.scalar(text("SELECT count(*) FROM accounts WHERE code IN ('3411', '3412')")) == 0


# ───────────── planul oficial (Ordinul MF 119/2013) — fixd_0003 ─────────────


def test_planul_ong_are_conturile_si_denumirile_oficiale(db):
    ngo = {a["code"]: a for a in _latest(db, "ngo").accounts}
    assert ngo["336"]["name"] == "Excedent net (deficit net) al perioadei de gestiune" and "331" not in ngo
    assert [ngo[c]["name"] for c in ("341.1", "341.2", "341.3", "341.4")] == [
        "Aporturi inițiale", "Fond de active imobilizate", "Fond de autofinanțare", "Alte fonduri",
    ]  # fmt: skip
    assert ngo["617"]["name"] == "Alte venituri" and ngo["717"]["name"] == "Alte cheltuieli"
    assert ngo["731"]["name"].startswith("Cheltuieli privind impozitul")
    for code in ("221", "224", "225", "226", "234.4", "241", "242", "243", "425", "521", "531", "533", "534", "535", "537",
                 "544", "616", "618", "716", "718"):  # fmt: skip
        assert code in ngo and code in PLAN_1C, code


def test_redenumirea_nu_atinge_denumirile_alese_si_pastreaza_miscarile(db):
    import importlib.util

    path = Path(__file__).parent.parent / "alembic" / "versions" / "fixd_0003_plan_conturi_oficial.py"
    spec = importlib.util.spec_from_file_location("fixd_0003", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    out = migration._new_accounts("ngo", [
        {"code": "617", "name": "Denumire aleasă de utilizator", "kind": "passive"},
        {"code": "717", "name": "Cheltuieli ale organizației", "kind": "active"},
        {"code": "331", "name": migration.RESULT_OLD, "kind": "active_passive"},
    ])  # fmt: skip
    by = {a["code"]: a["name"] for a in out}
    assert by["617"] == "Denumire aleasă de utilizator" and by["717"] == "Alte cheltuieli" and "331" not in by and "336" in by
