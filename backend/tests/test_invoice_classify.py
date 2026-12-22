"""Felul rândurilor facturii primite (MF / OMVSD / materiale / mărfuri / servicii) și rândurile pe cote de TVA."""

from decimal import Decimal as D

import pytest

from app.ai.classify import FIXED_ASSET, GOODS, LOW_VALUE, MATERIAL, SERVICE, classify
from app.ai.invoice_lines import build_plan

CASES = [
    # denumire, valoarea unitară, comerț, felul așteptat
    ("Laptop Lenovo ThinkPad E14 Gen 5, 16GB/512GB", "14500", False, FIXED_ASSET),
    ("Laptop ASUS VivoBook 15", "9800", False, LOW_VALUE),
    ("Imprimantă multifuncțională Canon i-SENSYS", "4300", False, LOW_VALUE),
    ("Autoturism Dacia Duster 1.5 dCi", "385000", False, FIXED_ASSET),
    ("Aparat de aer condiționat Gree 12000 BTU", "12500", False, FIXED_ASSET),
    ("Scaun ergonomic de birou", "1850", False, LOW_VALUE),
    ("Masă de birou 140×70 din PAL", "2600", False, LOW_VALUE),
    ("Bormașină Bosch GSB 13 RE", "1450", False, LOW_VALUE),
    ("Salopetă de lucru cu bretele", "420", False, LOW_VALUE),
    ("Hârtie A4 pentru imprimantă, 80 g/m², top 500 file", "89", False, MATERIAL),
    ("Cartuș toner HP 85A pentru imprimantă", "950", False, MATERIAL),
    ("Rechizite de birou (pixuri, dosare, capse)", "340", False, MATERIAL),
    ("Motorină Euro 5", "22.4", False, MATERIAL),
    ("Benzină A-95", "24.1", True, MATERIAL),
    ("Piese de schimb: filtru de ulei", "180", False, MATERIAL),
    ("Ciment Portland M400, sac 40 kg", "95", False, MATERIAL),
    ("Detergent pentru vase Fairy 1 l", "45", False, MATERIAL),
    ("Chiria oficiului pentru luna noiembrie 2026", "9000", False, SERVICE),
    ("Servicii de transport marfă Chișinău–Bălți", "1800", False, SERVICE),
    ("Reparația imprimantei (înlocuire cuptor)", "650", False, SERVICE),
    ("Energie electrică, noiembrie 2026", "1240", False, SERVICE),
    ("Abonament internet 100 Mbps", "250", False, SERVICE),
    ("Услуги по доставке груза", "700", False, SERVICE),
    ("Ремонт кондиционера", "900", False, SERVICE),
    ("Ноутбук HP 250 G9", "8700", False, LOW_VALUE),
    ("Mazăre verde conservată 400 g (bax 12 buc)", "120", True, GOODS),
    ("Ciocolată cu lapte 90 g", "17.5", True, GOODS),
    ("Apă minerală carbogazoasă 0,5 l", "6.2", True, GOODS),
    ("Lacăt metalic 50 mm", "160", False, MATERIAL),
]


@pytest.mark.parametrize("desc,price,trade,expected", CASES)
def test_felul_randului(desc, price, trade, expected):
    assert classify(desc, D(price), trade=trade, has_quantity=True).kind == expected


def test_pragul_din_politica_si_nomenclatorul():
    assert classify("Laptop Dell", D("9000"), threshold=D("6000")).kind == FIXED_ASSET  # prag propriu, mai mic
    assert classify("Produs X", D("10"), known_kind=GOODS).kind == GOODS  # nomenclatorul are întâietate
    # firma de comerț care revinde tehnică: citit ca marfă
    assert classify("Televizor Samsung 55\"", D("13000"), trade=True, ai_kind=GOODS).kind == GOODS


def _f(lines, total, vat=None, breakdown=None):
    return {"lines": lines, "total_amount": total, "vat_total": vat, "vat_breakdown": breakdown or []}


def test_sume_cu_si_fara_tva_si_rotunjirea():
    fields = _f([
        {"description": "Hârtie A4", "quantity": 10, "unit_price": 80, "vat_rate": 20, "net_amount": 800, "gross_amount": 960},
        {"description": "Pâine albă", "quantity": 10, "unit_price": 10, "vat_rate": 8, "net_amount": 100, "gross_amount": 108},
    ], 1068, vat=168)  # fmt: skip
    plan = build_plan(fields, D("1068"), payer=True, threshold=D("12000"), trade=False)
    assert [ln.amount for ln in plan.lines] == [D("960"), D("108")] and not plan.warnings
    # o singură sumă pe rând (fără să știm dacă e cu TVA): se alege varianta care dă totalul
    amb = _f([{"description": "Hârtie", "vat_rate": 20, "amount": 1000}], 1200)
    assert build_plan(amb, D("1200"), payer=True, threshold=D("12000"), trade=False).lines[0].amount == D("1200")
    amb2 = _f([{"description": "Hârtie", "vat_rate": 20, "amount": 1200}], 1200)
    assert build_plan(amb2, D("1200"), payer=True, threshold=D("12000"), trade=False).lines[0].amount == D("1200")


def test_un_rand_pe_cota_tva():
    """7 000 cu TVA 8% și 5 000 cu TVA 20% (fără TVA): două rânduri de mărfuri, sumele cu TVA."""
    lines = [
        {"description": "Pâine", "quantity": 100, "unit_price": 40, "vat_rate": 8, "net_amount": 4000, "gross_amount": 4320},
        {"description": "Lapte 2,5%", "quantity": 150, "unit_price": 20, "vat_rate": 8, "net_amount": 3000, "gross_amount": 3240},
        {"description": "Cafea boabe 1 kg", "quantity": 10, "unit_price": 300, "vat_rate": 20, "net_amount": 3000, "gross_amount": 3600},
        {"description": "Ciocolată 90 g", "quantity": 100, "unit_price": 20, "vat_rate": 20, "net_amount": 2000, "gross_amount": 2400},
    ]  # fmt: skip
    plan = build_plan(_f(lines, 13560, vat=1560), D("13560"), payer=True, threshold=D("12000"), trade=True, group_by_vat=True)
    assert [(ln.vat_rate, ln.amount, ln.kind) for ln in plan.lines] == [(D(8), D("7560"), GOODS), (D(20), D("6000"), GOODS)]
    assert all(ln.amount * ln.vat_rate / (100 + ln.vat_rate) in (D("560"), D("1000")) for ln in plan.lines)
    assert not plan.warnings
    # fără rânduri citite, doar tabelul pe cote
    only = _f([], 13560, vat=1560, breakdown=[{"rate": 8, "base": 7000, "vat": 560}, {"rate": 20, "base": 5000, "vat": 1000}])
    plan2 = build_plan(only, D("13560"), payer=True, threshold=D("12000"), trade=True)
    assert [(ln.vat_rate, ln.amount) for ln in plan2.lines] == [(D(8), D("7560")), (D(20), D("6000"))]


def test_neplatitorul_de_tva_compara_pragul_cu_tva():
    """La neplătitor TVA intră în cost: 10 500 + 20% = 12 600 ≥ 12 000 → mijloc fix; la plătitor 10 500 < prag → OMVSD."""
    line = [{"description": "Laptop Lenovo", "quantity": 1, "unit_price": 10500, "vat_rate": 20, "net_amount": 10500, "gross_amount": 12600}]
    assert build_plan(_f(line, 12600), D("12600"), payer=False, threshold=D("12000"), trade=False).lines[0].kind == FIXED_ASSET
    assert build_plan(_f(line, 12600), D("12600"), payer=True, threshold=D("12000"), trade=False).lines[0].kind == LOW_VALUE


def test_avertisment_cand_tva_sau_totalul_nu_se_potrivesc():
    lines = [{"description": "Hârtie", "quantity": 1, "vat_rate": 20, "net_amount": 100, "gross_amount": 120}]
    plan = build_plan(_f(lines, 500, vat=80), D("500"), payer=True, threshold=D("12000"), trade=False)
    assert any("diferă de totalul" in w for w in plan.warnings) and any("TVA din rânduri" in w for w in plan.warnings)
